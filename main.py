import copy, importlib, os, sys, pathlib, threading, math, time
from PySide6.QtCore import Signal, QLockFile, Qt, QTimer, QSize, QUrl, QSignalBlocker, QLocale
from PySide6.QtGui import QColor, QDesktopServices, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QFrame,
    QVBoxLayout,
    QGridLayout,
    QHBoxLayout,
    QListWidgetItem,
    QSizePolicy,
    QProgressBar,
    QPlainTextEdit,
    QLabel,
    QFileDialog,
    QMessageBox,
    QInputDialog,
    QLineEdit,
    QMenu,
)
import bootstrap, core, design, desktop, embeddings, glass_widgets, knowledge, rendering, storage, ui, updater
from html import escape
import agent_plan, branches, generation, memory, model_center, model_client, skills, task_engine, task_history, tools as toolreg, writeguard
from mcp import McpConfig, McpManager
from panels import labels, MemoryPanel, SearchPanel, SettingsPanel, SkillPanel, McpPanel, DesktopPanel, ModelCatalogPanel, TaskPanel, PrivacyPanel, approval_dialog
from glass_widgets import (
    GlassButton as QPushButton, GlassBackdrop, GlassCheckBox, GlassComboBox, MetricRing, SidebarSplitter, SmoothListWidget, line_icon, shadow,
)
from design import COLLAPSE, COMPACT, METRICS, MOTION, SIDEBAR, SHORT, SPACE, THEME, motion_enabled
from ui import COMPACT_STYLE, STYLE
from i18n import BUTTONS, EXTRA, LANGUAGES, SEND_HINT, SETUP, WORDS
from services import Services
from version import __version__
from rendering import Conversation, transcript
from workers import BootstrapWorker, ToolWorker, UpdateWorker, Worker

STORE = pathlib.Path.home() / ".localagent-desktop" / "chat.json"


class _ChatWorker(Worker):
    """Chat worker that can ask the UI to approve a structured plan.

    workers.Worker has no approval channel and is owned elsewhere;
    the plan gate lives here: prepare() runs on this thread, emits
    plan_needs and blocks on the gate until the UI decides (or the
    turn is cancelled / the task deadline expires).
    """

    plan_needs = Signal(object)


class _PlanGate:
    """One plan-approval decision shared by worker and UI threads.

    ``consumed`` is set by the worker when it stops waiting; a
    dialog answer that arrives after that (deadline, stop, close)
    is stale and must never approve a later plan.
    """

    def __init__(self, text):
        self.text = text
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.approved = False
        self.timed_out = False
        self.consumed = False


class Composer(QPlainTextEdit):
    sendRequested = Signal()
    compositionChanged = Signal()

    def __init__(self):
        super().__init__()
        self.composing = False
        self._hint = ""
        self._confirm_seen = False
        self._commit_guard = QTimer(self)
        self._commit_guard.setSingleShot(True)
        self.textChanged.connect(self._sync_placeholder)

    def setHint(self, text):
        self._hint = text
        self._sync_placeholder()

    def setDraft(self, text):
        # Replacing the document discards preedit without necessarily
        # delivering a final inputMethodEvent to this widget.
        if self.composing:
            QApplication.inputMethod().reset()
            self.composing = False
        self._confirm_seen = False
        self._commit_guard.stop()
        self.setPlainText(text)

    def _sync_placeholder(self):
        hint = self._hint if self.document().isEmpty() and not self.composing else ""
        if self.placeholderText() != hint:
            self.setPlaceholderText(hint)
            # Repaint the entire old hint on the translucent viewport, even
            # when the editor invalidates only the first character's bounds.
            self.viewport().update()

    def inputMethodEvent(self, event):
        was_composing = self.composing
        self.composing = bool(event.preeditString())
        if (
            (was_composing or event.commitString())
            and not self.composing
            and not self._confirm_seen
        ):
            # Some IMEs deliver the commit before forwarding the same Return.
            # Guard this dispatch only, without delaying a later send.
            self._commit_guard.start(0)
        self._confirm_seen = False
        super().inputMethodEvent(event)
        if was_composing != self.composing:
            self._sync_placeholder()
            self.compositionChanged.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            if self.composing:
                self._confirm_seen = True
                return
            if self._commit_guard.isActive():
                self._commit_guard.stop()
                return
            modifiers = event.modifiers() & ~Qt.KeypadModifier
            if modifiers == Qt.ShiftModifier:
                self.insertPlainText("\n")
                return
            if modifiers in (Qt.NoModifier, Qt.ControlModifier):
                if not event.isAutoRepeat():
                    self.sendRequested.emit()
                return
        super().keyPressEvent(event)


class Window(QMainWindow):
    save_failed = Signal(str)
    save_finished = Signal()
    # Above this estimated size, history saves run on a writer thread
    # instead of freezing the UI serialising + fsyncing the full file.
    SAVE_ASYNC_CHARS = 512 * 1024

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("LocalAgent Desktop")
        screen = self.screen().availableGeometry()
        self.setMinimumSize(800, 600)
        if QApplication.platformName() == "offscreen":
            self.resize(1180, 800)
        else:
            self.resize(min(1180, screen.width()), min(800, screen.height()))
        self.setStyleSheet(STYLE)
        # Palette currently on screen; apply_theme() skips no-op switches.
        self._theme_name = design.THEME_NAME
        self.worker = None
        self._controls_locked = False
        # lock() replaces this with the real widget list; unlock()
        # must also work on paths that never locked (async-save and
        # tools-done expiry/cancel finishes).
        self.controls = []
        self.stream_timer = QTimer(self)
        self.stream_timer.setSingleShot(True)
        self.stream_timer.setInterval(MOTION["stream"])
        self.stream_timer.timeout.connect(self.flush_stream)
        self.bootstrap_worker = None
        self.update_worker = None
        self.installed_models = []
        self._save_condition = threading.Condition()
        self._save_pending = None
        self._save_writing = False
        self._save_thread = None
        # Last async write outcome.  Queued is not saved: flush_save,
        # deferred close and the turn-end success/memory commit must
        # all see a failed write instead of reporting false success.
        self._save_error = ""
        # Whether the most recent save() call only queued an async
        # write (True) or landed synchronously (False).  send() and
        # tools_done() must not present a queued write as saved.
        self._last_save_queued = False
        # Tool-loop continuation deferred until its history write
        # lands: None, or the partial flag for the failure finish.
        self._deferred_tools = None
        self._paused_tools = False
        # (message, draft, chat_id, attached) for a send whose async
        # write has not landed yet; rolled back on failure while the
        # turn has produced nothing else.
        self._unsaved_send = None
        self._pending_memory = []  # queue: slow saves must not drop turns
        self._last_metrics = ""
        self.update_manual = False
        self.pending_release = None
        self._update_downloading = False
        self._bootstrap_locked = False
        self._bootstrap_busy = False
        self._retry_text = ""
        self._last_export = None
        self._compare_workers = set()
        self._regen_snapshot = None
        self.readonly = False
        self.directory = STORE.parent
        self.update_state = updater.UpdateState(self.directory)
        self.memory = memory.MemoryStore(self.directory)
        design.set_low_performance(self.memory.low_performance)
        self.stream_timer.setInterval(
            design.low_performance_effects(self.memory.low_performance)
            ["stream_ms"])
        self.mcp_config = McpConfig(self.directory)
        self.mcp_manager = McpManager(self.mcp_config)
        self.computer = desktop.Desktop(None, self.directory)
        self.emergency = QTimer(self)
        self.emergency.timeout.connect(self.check_emergency)
        self.attachments = set()
        self.turn_context = ""
        self.turn_specs = []
        self.tool_worker = None
        self.tool_rounds = 0
        self.task_engine = None
        self.task_history = task_history.TaskHistory(self.directory)
        self.task_started_at = None
        self.task_recorded = True
        self.agent_plan = None
        # Plan events are recorded directly on the task engine;
        # this stays empty (kept for older readers of the field).
        self._plan_events = []
        self._plan_warning = ""
        # Planning split: _legacy_plan is the old numbered checklist
        # (plan on, agent off); _structured_plan is the approved
        # agent plan loop (plan on, agent on).  Neither is set when
        # planning is off.
        self._legacy_plan = False
        self._structured_plan = False
        self._plan_prompt = ""
        self._plan_gate = None
        self._plan_outcome = ""  # "", "rejected" or "timeout"
        self._plan_invalid = False
        self._plan_partial = False
        self.pending_answer = ""
        self.pending_calls = []
        self.skills = skills.Registry(self.directory)
        # Loaded at startup (and shared with SearchPanel) so a
        # knowledge.json migration failure is surfaced with the
        # rest instead of only when the panel first opens.
        self.knowledge = knowledge.KnowledgeIndex(
            self.directory, self.memory.vectors, self.memory.semantic)
        self.states = []
        self.planning = False
        self.history_recovery = ""
        try:
            self.chats, self.history_recovery = core.load_recovering(
                STORE, self.states)
        except (ValueError, OSError, RecursionError):
            self.chats = [[]]
            self.readonly = True
        if not self.states:
            self.states = [core.conversation() for _ in self.chats]
        self.drafts = [""] * len(self.chats)
        self.index = 0
        self.messages = self.chats[0]
        root = GlassBackdrop(tint=round(self.memory.glass_opacity * .5))
        root.setObjectName("workspace")
        self.setCentralWidget(root)
        body = QHBoxLayout(root)
        body.setContentsMargins(*([SPACE["lg"]] * 4))
        body.setSpacing(SPACE["lg"])
        self.splitter = SidebarSplitter(Qt.Horizontal)
        body.addWidget(self.splitter)
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        # Let the first resize decide whether the sidebar fits.
        self.sidebar.hide()
        self.sidebar.setMinimumWidth(SIDEBAR[0])
        self.sidebar.setMaximumWidth(SIDEBAR[2])
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(SPACE["md"], SPACE["md"], SPACE["md"], SPACE["sm"])
        side.setSpacing(2)
        self.splitter.addWidget(self.sidebar)
        self._sidebar_hidden = False
        brand = QLabel("LocalAgent")
        brand.setObjectName("brand")
        branding = QHBoxLayout()
        self.brandMark = QLabel()
        branding.addWidget(self.brandMark)
        branding.addWidget(brand, 1)
        side.addLayout(branding)
        side.addSpacing(5)
        self.lang = GlassComboBox()
        self.lang.addItems(LANGUAGES)
        saved_language = self.memory.language
        if saved_language not in LANGUAGES:
            locale = QLocale.system().name().lower()
            saved_language = ("中文" if locale.startswith("zh")
                              else "日本語" if locale.startswith("ja") else "English")
        self.lang.setCurrentText(saved_language)
        side.addWidget(self.lang)
        self.new = QPushButton()
        self.new.setObjectName("newChat")
        side.addWidget(self.new)
        self.new.clicked.connect(self.create)
        self.memoryButton = QPushButton()
        self.memoryButton.clicked.connect(lambda: self.panel(MemoryPanel))
        self.filesButton = QPushButton()
        self.filesButton.clicked.connect(lambda: self.panel(SearchPanel))
        self.mcpButton = QPushButton()
        self.mcpButton.clicked.connect(lambda: self.panel(McpPanel))
        self.memoryButton.setObjectName("nav")
        self.filesButton.setObjectName("nav")
        side.addWidget(self.memoryButton)
        side.addWidget(self.filesButton)
        self.desktopButton = QPushButton()
        self.desktopButton.clicked.connect(lambda: self.panel(DesktopPanel))
        self.tasksButton = QPushButton()
        self.tasksButton.clicked.connect(lambda: self.panel(TaskPanel))
        self.privacyButton = QPushButton()
        self.privacyButton.clicked.connect(lambda: self.panel(PrivacyPanel))
        # Two-by-two grid: four in one row clipped Desktop/Privacy
        # (and the longer Japanese labels) at sidebar width / 150%
        # DPI in round-4 real-device testing.  The history list
        # above stretches, so the extra row keeps 800x600 reachable.
        for button in (self.mcpButton, self.desktopButton, self.tasksButton,
                       self.privacyButton):
            button.setObjectName("compactBtn")
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        controls = QGridLayout()
        controls.setSpacing(4)
        controls.addWidget(self.mcpButton, 0, 0)
        controls.addWidget(self.desktopButton, 0, 1)
        controls.addWidget(self.tasksButton, 1, 0)
        controls.addWidget(self.privacyButton, 1, 1)
        side.addLayout(controls)
        skill_row = QHBoxLayout()
        self.skill = GlassComboBox()
        self.skill.setMinimumWidth(80)
        self.skill.currentTextChanged.connect(lambda value: self.skill.setToolTip("<qt>" + escape(value) + "</qt>"))
        self.skill.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.addSkill = QPushButton("+")
        self.addSkill.setFixedWidth(38)
        self.addSkill.clicked.connect(lambda: self.panel(SkillPanel))
        skill_row.addWidget(self.skill, 1)
        skill_row.addWidget(self.addSkill)
        side.addLayout(skill_row)
        self.planToggle = GlassCheckBox()
        side.addWidget(self.planToggle)
        self.historyLabel = QLabel()
        self.historyLabel.setObjectName("sectionTitle")
        # Library view switch shares the label row (no extra height).
        self.history_view = "all"
        self.historyView = GlassComboBox()
        self.historyView.setFixedHeight(28)
        self.historyView.setMinimumWidth(0)
        self.historyView.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.historyView.currentIndexChanged.connect(self._history_view_changed)
        history_head = QHBoxLayout()
        history_head.addWidget(self.historyLabel, 1)
        history_head.addWidget(self.historyView, 1)
        side.addLayout(history_head)
        self.historyFilter = QLineEdit()
        self.historyFilter.setObjectName("historyFilter")
        self.historyFilter.setFixedHeight(28)
        self.historyFilter.setClearButtonEnabled(True)
        # Full-text search over every message: debounce typing, but
        # clearing restores the full list at once.
        self._history_filter_timer = QTimer(self)
        self._history_filter_timer.setSingleShot(True)
        self._history_filter_timer.setInterval(core.SEARCH_DEBOUNCE_MS)
        self._history_filter_timer.timeout.connect(
            lambda: self.filter_history(self.historyFilter.text()))
        self.historyFilter.textChanged.connect(
            lambda text: self.filter_history(text)
            if core.debounce_immediate(text)
            else self._history_filter_timer.start())
        side.addWidget(self.historyFilter)
        self.history = SmoothListWidget()
        self.history.setMinimumHeight(24)
        self.history.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.history.setUniformItemSizes(True)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setTextElideMode(Qt.ElideRight)
        side.addWidget(self.history, 1)
        self.history.currentRowChanged.connect(self.select_row)
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self.history_menu)
        self.remove = QPushButton()
        self.remove.setProperty("danger", True)
        side.addWidget(self.remove)
        side.addSpacing(4)
        self.remove.clicked.connect(self.clear)
        self.content = QWidget()
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(12, 0, 0, 0)
        layout.setSpacing(SPACE["md"])
        self.splitter.addWidget(self.content)
        self.splitter.setSizes([SIDEBAR[1], 880])
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(1, False)
        self.splitter.splitterMoved.connect(lambda *_: self.resizePrompt())
        self.services = Services(self)
        self.connected = None
        self.started = False
        self.closing = False
        self.setup_timer = QTimer(self)
        self.setup_timer.setSingleShot(True)
        self.setup_timer.timeout.connect(self.maybe_bootstrap)
        self.services.sampled.connect(self.metrics)
        self.services.online.connect(self.connection)
        self.services.progress.connect(self.progress)
        self.services.finished.connect(self.downloaded)
        self.connectionLabel = QLabel()
        self.connectionLabel.setAlignment(Qt.AlignCenter)
        side.addWidget(self.connectionLabel)
        # Pair the footer actions into two rows instead of four: the
        # stacked buttons pushed the window minimum height to 662px, so
        # an 800x600 window could not actually shrink to 600px tall.
        self.install = QPushButton()
        self.install.clicked.connect(self.guide)
        self.check = QPushButton()
        self.check.clicked.connect(self.services.probe)
        setup_row = QHBoxLayout()
        setup_row.setSpacing(6)
        for button in (self.install, self.check):
            button.setObjectName("compactBtn")
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            setup_row.addWidget(button, 1)
        side.addLayout(setup_row)
        self.settingsButton = QPushButton()
        self.settingsButton.setObjectName("nav")
        self.settingsButton.clicked.connect(lambda: self.panel(SettingsPanel))
        self.updateButton = QPushButton()
        self.updateButton.setObjectName("compactBtn")
        self.updateButton.clicked.connect(lambda: self.check_updates(manual=True))
        footer_row = QHBoxLayout()
        footer_row.setSpacing(6)
        for button in (self.settingsButton, self.updateButton):
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        # Both need stretch: with Ignored size policies a stretchless
        # button is squeezed to zero width and becomes unreachable.
        # The update label carries the version, so it needs the wider
        # share or "Updates · vX.Y.Z" clips in the sidebar footer.
        footer_row.addWidget(self.settingsButton, 9)
        footer_row.addWidget(self.updateButton, 11)
        side.addLayout(footer_row)
        self.stats = core.hardware(False)
        self.suggest = core.recommend(self.stats)
        self.hasLocalModels = None
        bar = QHBoxLayout()
        bar.setSpacing(SPACE["sm"])
        layout.addLayout(bar)
        self.toggleSidebar = QPushButton()
        self.toggleSidebar.setFixedWidth(40)
        self.toggleSidebar.clicked.connect(self.toggle_sidebar)
        bar.addWidget(self.toggleSidebar)
        self.model = GlassComboBox()
        self.model.setEditable(True)
        self.model.setMinimumWidth(60)
        self.model.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.model.addItem(self.memory.model or self.suggest)
        bar.addWidget(self.model, 1)
        self.buttons = []
        for fn in (self.refresh, self.pull, self.delete):
            self.add_button(bar, fn)
        self.buttons[2].setProperty("danger", True)
        self.catalogButton = QPushButton()
        self.catalogButton.setIconSize(QSize(18, 18))
        self.catalogButton.setObjectName("compactBtn")
        self.catalogButton.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.catalogButton.setMinimumWidth(50)
        self.catalogButton.clicked.connect(self.open_catalog)
        bar.insertWidget(4, self.catalogButton)
        row = QHBoxLayout()
        row.setSpacing(SPACE["sm"])
        layout.addLayout(row)
        self.cards = []
        self.rings = []
        for unit, color in zip(("CPU", "RAM", "GPU", "VRAM"),
                               METRICS):
            panel = QFrame()
            panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            panel.setMinimumWidth(0)
            panel.setObjectName("usage")
            meter = QHBoxLayout(panel)
            meter.setContentsMargins(10, 7, 8, 7)
            meter.setSpacing(8)
            ring = MetricRing(color)
            self.rings.append(ring)
            meter.addWidget(ring)
            reading = QVBoxLayout()
            reading.setSpacing(1)
            name = QLabel(unit)
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            name.setMinimumWidth(0)
            name.setObjectName("unit")
            reading.addWidget(name)
            card = QLabel()
            card.setObjectName("metric")
            card.setAccessibleName(unit)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            card.setMinimumWidth(0)
            card.setWordWrap(True)
            reading.addWidget(card)
            meter.addLayout(reading, 1)
            row.addWidget(panel, 2 if unit != "VRAM" else 4)
            self.cards.append(card)
        self.info = QPushButton()
        self.info.setObjectName("suggest")
        self.info.clicked.connect(lambda: self.model.setCurrentText(self.suggest))
        row.addWidget(self.info, 3)
        self.transfer = QProgressBar()
        self.cancel = QPushButton()
        self.retry = QPushButton()
        self.cancel.clicked.connect(self.cancelDownload)
        self.retry.clicked.connect(self.retryDownload)
        row = QHBoxLayout()
        row.setSpacing(SPACE["sm"])
        layout.addLayout(row)
        for widget in (self.transfer, self.cancel, self.retry):
            row.addWidget(widget)
            widget.hide()
        self.chat = Conversation()
        self.chat.setReadOnly(True)
        layout.addWidget(self.chat, 1)
        self.planProgress = QPushButton()
        self.planProgress.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.planProgress.setMinimumWidth(0)
        self.planProgress.setCheckable(True)
        self.planProgress.setChecked(True)
        self.checklist = SmoothListWidget()
        self.planBar = QProgressBar()
        self.planBar.setObjectName("planBar")
        self.planBar.setTextVisible(False)
        self.planBar.setFixedHeight(4)
        self.checklist.setObjectName("steps")
        self.checklist.setWordWrap(True)
        self.checklist.itemChanged.connect(self.check_step)
        self.planProgress.toggled.connect(self.show_plan)
        layout.addWidget(self.planProgress)
        layout.addWidget(self.planBar)
        layout.addWidget(self.checklist)
        composer = QFrame()
        self.composer = composer
        composer.setObjectName("composer")
        shadow(composer)
        compose = QVBoxLayout(composer)
        compose.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["md"])
        compose.setSpacing(SPACE["xs"])
        layout.addWidget(composer)
        self.prompt = Composer()
        self.prompt.setObjectName("draft")
        compose.addWidget(self.prompt)
        self.prompt.sendRequested.connect(self.send)
        self.prompt.compositionChanged.connect(self.updateSendState)
        self.prompt.textChanged.connect(self.resizePrompt)
        self.prompt.textChanged.connect(self.updateSendState)
        bar = QHBoxLayout()
        bar.setSpacing(SPACE["sm"])
        compose.addLayout(bar)
        bar.addSpacing(2)
        self.agent = GlassCheckBox()
        self.agent.setMinimumWidth(0)
        self.agent.setMaximumWidth(150)
        bar.addWidget(self.agent)
        self.webToggle = GlassCheckBox()
        self.webToggle.setMinimumWidth(0)
        bar.addWidget(self.webToggle)
        self.mcpToggle = GlassCheckBox()
        self.agent.toggled.connect(self._agent_toggled)
        self.webToggle.toggled.connect(self._tool_dependency)
        self.mcpToggle.toggled.connect(self._tool_dependency)
        self.planToggle.toggled.connect(self.update_tool_switches)
        self.update_tool_switches()
        self.mcpToggle.setMinimumWidth(0)
        bar.addWidget(self.mcpToggle)
        bar.addStretch()
        for fn in (self.file, self.calc, self.send):
            self.add_button(bar, fn)
        self.buttons[-1].setObjectName("primary")
        self.sendButton = self.buttons[-1]
        self.retryChat = QPushButton()
        self.retryChat.clicked.connect(self.send)
        self.retryChat.hide()
        bar.addWidget(self.retryChat)
        self.pause = QPushButton()
        self.pause.clicked.connect(self.toggle_pause)
        self.pause.hide()
        bar.addWidget(self.pause)
        self.stop = QPushButton()
        self.stop.setProperty("danger", True)
        self.stop.clicked.connect(self.stopGeneration)
        self.stop.hide()
        bar.addWidget(self.stop)
        self.shortcuts = []
        for key, action in [
            ("Ctrl+N", self.new.click),
            ("Ctrl+B", self.toggleSidebar.click),
            ("Ctrl+L", self.prompt.setFocus),
            ("Ctrl+R", self.buttons[0].click),
            ("Ctrl+O", self.buttons[3].click),
        ]:
            shortcut = QShortcut(key, self)
            shortcut.activated.connect(action)
            self.shortcuts.append(shortcut)
        self.model.currentTextChanged.connect(self.updateSendState)
        self.status = QLabel()
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setMinimumWidth(0)
        self.status.setObjectName("status")
        self.status.setTextFormat(Qt.PlainText)
        footer = QHBoxLayout()
        self.activity = QLabel()
        self.activity.setObjectName("notice")
        self.activity.hide()
        self.pulse = QTimer(self)
        self.pulse.setInterval(MOTION["loading"])
        self.pulse.timeout.connect(self.advance_activity)
        footer.addWidget(self.activity)
        footer.addWidget(self.status, 1)
        # Branch controls share the footer row: no extra height, so
        # the 800x600 minimum stays reachable. Hidden until relevant.
        self.branchPrev = QPushButton("‹")
        self.branchPrev.setObjectName("copy")
        self.branchPrev.clicked.connect(lambda: self.switch_branch(-1))
        self.branchCount = QLabel()
        self.branchCount.setObjectName("notice")
        self.branchNext = QPushButton("›")
        self.branchNext.setObjectName("copy")
        self.branchNext.clicked.connect(lambda: self.switch_branch(1))
        self.editButton = QPushButton()
        self.editButton.setObjectName("copy")
        self.editButton.clicked.connect(lambda: self.edit_message())
        self.regenButton = QPushButton()
        self.regenButton.setObjectName("copy")
        self.regenButton.clicked.connect(lambda: self.regenerate_message())
        for widget in (self.branchPrev, self.branchCount, self.branchNext,
                       self.editButton, self.regenButton):
            widget.hide()
            footer.addWidget(widget)
        self.chat.setContextMenuPolicy(Qt.CustomContextMenu)
        self.chat.customContextMenuRequested.connect(self.chat_menu)
        self.copyButton = QPushButton()
        self.copyButton.setObjectName("copy")
        self.copyButton.clicked.connect(self.copy_chat)
        self.chat.copyAvailable.connect(self.update_copy)
        footer.addWidget(self.copyButton)
        layout.addLayout(footer)
        self.setAcceptDrops(True)
        self._apply_icons()
        self.lang.currentTextChanged.connect(self.translate)
        self.translate(self.lang.currentText())
        self.save_failed.connect(self._save_failed)
        self.save_finished.connect(self._save_finished)

    def update_tool_switches(self):
        # Web/MCP stay clickable: turning one on enables its tool
        # dependency automatically instead of leaving a dead, greyed-out
        # switch with no explanation. Only a running task locks them.
        available = not self._controls_locked
        self.agent.setEnabled(available)
        self.webToggle.setEnabled(available)
        self.mcpToggle.setEnabled(available)

    def _tool_dependency(self, checked):
        # Web/MCP imply the agent switch, never cancel planning:
        # plan + agent is the structured plan loop, and its tools
        # may well be the web/MCP ones just enabled.
        if checked and not self.agent.isChecked():
            self.agent.setChecked(True)
        self.update_tool_switches()

    def _agent_toggled(self, checked):
        if not checked:
            self.webToggle.setChecked(False)
            self.mcpToggle.setChecked(False)
        self.update_tool_switches()

    def update_copy(self, selected=False):
        if hasattr(self, "words"):
            self.copyButton.setText(self.words["copy_selection" if selected else "copy_reply"])
            self.copyButton.setAccessibleName(self.copyButton.text())
            self.copyButton.setVisible(selected or bool(self.last_reply()))

    def last_reply(self):
        return next((m["content"] for m in reversed(self.messages)
                     if m["role"] == "assistant" and m["content"]), "")

    def copy_chat(self):
        cursor = self.chat.textCursor()
        text = cursor.selection().toPlainText() if cursor.hasSelection() else self.last_reply()
        if text:
            QApplication.clipboard().setText(text)

    def advance_activity(self):
        self.activity.setText("●" if self.activity.text() == "◦" else "◦")

    def apply_glass_opacity(self, percent):
        """Live-preview the glass setting; panels take the full tint, the
        main window a gentler wash so native acrylic stays visible."""
        backdrop = self.centralWidget()
        if isinstance(backdrop, GlassBackdrop):
            backdrop.set_tint(round(percent * .5))

    def apply_low_performance(self, enabled):
        """Degrade/restore the running window; caller persisted first."""
        design.set_low_performance(enabled)
        effects = design.low_performance_effects(enabled)
        self.stream_timer.setInterval(effects["stream_ms"])
        if enabled:
            self.pulse.stop()
            self.activity.hide()
            self.composer.setGraphicsEffect(None)
        elif motion_enabled():
            shadow(self.composer)
        for widget in QApplication.allWidgets():
            if isinstance(widget, GlassBackdrop) \
                    and widget.window().isVisible():
                widget.activate(int(widget.window().winId()))
            widget.update()

    def _apply_icons(self):
        """(Re)build every icon pixmap from the current palette.

        Icons are rasterised once, so a live theme switch must redraw
        them; colours are passed explicitly because line_icon's default
        was bound to the import-time text colour. Called at the end of
        __init__ (once all buttons exist) and from apply_theme().
        """
        text = THEME["text"]
        self.brandMark.setPixmap(line_icon(
            "M3 10v4 M7.5 6v12 M12 2v20 M16.5 7v10 M21 9v6", THEME["accent"], 32
        ).pixmap(QSize(32, 32), self.devicePixelRatioF()))
        self.memoryButton.setIcon(line_icon("M5 4h14v16H5z M9 4v16 M13 9h3 M13 13h3", text))
        self.filesButton.setIcon(line_icon("M3 6V4h7l2 3h9v12H3z M4 10h16", text))
        self.history_icon = line_icon(
            "M5 4h14q2 0 2 2v10q0 2-2 2H9l-5 3v-3q-2 0-2-2V6q0-2 3-2z", THEME["busy"])
        trash = line_icon(
            "M3 6h18 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7", THEME["danger"])
        self.remove.setIcon(trash)
        self.settingsButton.setIcon(line_icon(
            "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6 M12 3v3 M12 18v3 M3 12h3 M18 12h3 "
            "M5.6 5.6l2.1 2.1 M16.3 16.3l2.1 2.1 M18.4 5.6l-2.1 2.1 M7.7 16.3l-2.1 2.1",
            text))
        self.toggleSidebar.setIcon(line_icon("M3 4h18v16H3z M9 4v16", text))
        self.buttons[0].setIcon(line_icon("M20 10a8 8 0 1 0-1 7 M20 4v6h-6", text))
        self.buttons[1].setIcon(line_icon("M12 3v12 M7 10l5 5 5-5 M4 16v4h16v-4", text))
        self.buttons[2].setIcon(trash)
        self.catalogButton.setIcon(
            line_icon("M4 5h16 M4 12h16 M4 19h10 M18 16l3 3-3 3", text))
        self.buttons[3].setIcon(line_icon(
            "M20 12l-8 8a6 6 0 0 1-9-8L13 2a4 4 0 0 1 6 6L9 18a2 2 0 0 1-3-3l9-9", text))
        self.buttons[4].setIcon(line_icon(
            "M4 2h16v20H4z M8 7h8 M8 12h1 M12 12h1 M16 12h.1 M8 17h1 M12 17h1 M16 17h.1",
            text))
        self.buttons[5].setIcon(line_icon("M12 20V4 M5 11l7-7 7 7", THEME["ink"]))
        self.copyButton.setIcon(line_icon("M8 8h12v13H8z M4 16V3h12", text))

    def apply_theme(self, choice):
        """Switch dark/light/auto on the running window, no restart.

        design.set_theme() rewrites the shared palette in place, which
        covers everything painted from THEME at draw time. What remains
        is frozen at construction and rebuilt here: the stylesheet text
        (ui.STYLE, rebuilt by reloading ui against the new palette —
        ui holds only constants), icon pixmaps, metric-ring colours,
        the chat document stylesheet and its cached HTML (role colours
        and the Pygments style), painted backdrop caches, and the
        native-glass dark flag. Returns the resolved theme name.
        """
        global STYLE
        name = design.set_theme(choice)
        if name == self._theme_name:
            return name
        self._theme_name = name
        # THEME_NAME was imported by value into these modules; rebind so
        # native glass and syntax highlighting follow the switch.
        glass_widgets.THEME_NAME = name
        rendering.THEME_NAME = name
        importlib.reload(ui)
        STYLE = ui.STYLE
        self.setStyleSheet(STYLE)
        self._apply_icons()
        for ring, color in zip(self.rings, METRICS):
            ring.color = QColor(color)
        # Cached sections embed the old role colours and code style.
        rendering.highlighter.cache_clear()
        rendering._section.cache_clear()
        # rendering owns the document stylesheet formula but exposes no
        # rebuild hook; a fresh Conversation carries the new one.
        probe = Conversation()
        self.chat.document().setDefaultStyleSheet(
            probe.document().defaultStyleSheet())
        probe.deleteLater()
        # Preserve any in-flight stream text past the rendered prefix:
        # settings stays reachable while a reply is generating, and a
        # full re-render would otherwise wipe it from view.
        transient = ""
        if self.chat.document().characterCount() - 1 > self.chat._end:
            cursor = QTextCursor(self.chat.document())
            cursor.setPosition(self.chat._end)
            cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
            transient = cursor.selectedText().replace("\u2029", "\n")
        self.chat._rendered = []
        self.render(preserve_scroll=True, refresh_history=True)
        if transient.strip():
            self.chat.append_stream(transient.lstrip("\n"))
        for widget in QApplication.allWidgets():
            if isinstance(widget, GlassBackdrop):
                # Painted-mode cache holds the old window colour/lights.
                widget._background = None
                if widget.window().isVisible():
                    # Re-apply native acrylic/mica with the new dark flag;
                    # hidden panels re-activate on show with it already set.
                    widget.activate(int(widget.window().winId()))
            widget.update()
        return name

    def panel(self, panel_type):
        dialog = panel_type(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def fill_skills(self, selected=None):
        self.skill.clear()
        self.skill.addItem(self.words["skill"])
        for key in skills.BUILTINS:
            self.skill.addItem(self.words[key], key)
        for name in self.skills.file.data:
            self.skill.addItem(name, name)
        if selected:
            self.skill.setCurrentIndex(self.skill.findData(selected))


    def _visible_agent_plan(self):
        tracker = self.agent_plan
        if tracker is not None and self.states \
                and tracker.chat_id == self.states[self.index]["id"]:
            return tracker
        return None

    def update_progress(self):
        tracker = self._visible_agent_plan()
        if tracker is not None:
            total, done = tracker.total, tracker.done
        else:
            steps = self.states[self.index]["plan"]
            total = len(steps)
            done = sum(step["done"] for step in steps)
        expanded = self.planProgress.isChecked()
        arrow = "▾" if expanded else "▸"
        self.planProgress.setText(f"{arrow}  {self.words['plan']}   {done} / {total}")
        self.planProgress.setAccessibleName(
            f"{self.words['plan']} {done} / {total}")
        self.planProgress.setVisible(bool(total))
        self.planBar.setVisible(bool(total))
        self.planBar.setRange(0, max(1, total))
        self.planBar.setValue(done)
        self.planBar.setAccessibleName(self.planProgress.text())
        self.checklist.setVisible(bool(total) and expanded)

    def show_plan(self):
        self.update_progress()
        tracker = self._visible_agent_plan()
        with QSignalBlocker(self.checklist):
            self.checklist.clear()
            if tracker is not None:
                # Live agent plan: titles stay in memory, progress is
                # driven only by real tool results (see tools_done).
                for step in tracker.steps:
                    prefix = "▶ " if step["state"] == "active" else ""
                    suffix = " · " + step["tool"] if step["tool"] else ""
                    item = QListWidgetItem(
                        prefix + step["title"] + suffix, self.checklist)
                    self.style_step(item, step["state"] == "done")
                return
            for step in self.states[self.index]["plan"]:
                item = QListWidgetItem(step["text"], self.checklist)
                self.style_step(item, step["done"])

    def check_step(self, item):
        if self._visible_agent_plan() is not None:
            # Agent progress is not user-editable; revert the toggle.
            self.show_plan()
            return
        step = self.states[self.index]["plan"][self.checklist.row(item)]
        old = step["done"]
        step["done"] = item.checkState() == Qt.Checked
        if not self.save(sync=True):
            # Synchronous: a queued async write returning True would
            # leave the checkbox toggled even if the write later fails.
            step["done"] = old
        # Keep the list intact during itemChanged and preserve its scroll position.
        with QSignalBlocker(self.checklist):
            self.style_step(item, step["done"])
        self.update_progress()

    @staticmethod
    def style_step(item, done):
        item.setCheckState(Qt.Checked if done else Qt.Unchecked)
        font = item.font()
        font.setStrikeOut(done)
        item.setFont(font)

    def showEvent(self, event):
        super().showEvent(event)
        self.centralWidget().activate(int(self.winId()))
        if self.started and "--smoke" not in sys.argv:
            # Sampling pauses while hidden; refresh immediately on return.
            self.services.sample()
            self.services.probe()
        if not self.started:
            self.started = True
            self.closing = False
            # Start typing-ready: focus the composer, not whichever
            # sidebar field Qt picks first (history search).
            self.activateWindow()
            self.prompt.setFocus(Qt.OtherFocusReason)
            if "--smoke" not in sys.argv:
                self.services.start()
                QTimer.singleShot(3000, self.maybe_auto_update)
            if sys.platform == "win32" and "--smoke" not in sys.argv and not os.environ.get(
                "LOCALAGENT_NO_BOOTSTRAP"
            ):
                self.setup_timer.start(800)

    def setup_marker(self):
        return STORE.parent / "setup.json"

    def maybe_bootstrap(self, force=False):
        if self.closing or self.bootstrap_worker is not None or self.worker or self.tool_worker:
            return
        if self.services.pull is not None:
            return
        if not force:
            if QApplication.activeModalWidget() is not None:
                self.setup_timer.start(800)
                return
            recovery = []
            marker = bootstrap.load_marker(self.setup_marker(), recovery)
            if recovery:
                self.setStatus(self.words["setup_recovered"] + " · "
                               + recovery[0], "warning")
            if marker.get("setup_done"):
                self.refresh()
                return
            if marker.get("setup_declined"):
                return
        worker = BootstrapWorker()
        self.bootstrap_worker = worker
        worker.needs.connect(self.bootstrap_needs)
        worker.progress.connect(self.bootstrap_progress)
        worker.finished.connect(self.bootstrap_finished)
        self.updateSendState()
        worker.start()

    def bootstrap_needs(self, _reason):
        self.hasLocalModels = False
        self.updateSetupButton()
        worker = self.bootstrap_worker
        if worker is None or worker.cancel_event.is_set():
            return
        path = "\n" + str(worker.executable) if worker.executable else ""
        model = worker.model or bootstrap.default_model()
        prompt = self.setup["prompt"].format(
            model=model, size=bootstrap.model_size_label(model))
        approved = self.confirm(prompt + path)
        if self.bootstrap_worker is not worker or worker.cancel_event.is_set():
            return
        if not approved:
            worker.approve(False)
            return
        self.cancel.setText(self.t["cancel"])
        self._bootstrap_locked = True
        self.lock()
        self.install.setEnabled(False)
        self.check.setEnabled(False)
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.transfer.setRange(0, 0)
        self.transfer.show()
        worker.approve(True)

    def bootstrap_progress(self, stage, percent, detail):
        key = {
            "check": "checking",
            "download_installer": "downloading_installer",
            "verify": "verifying_signature",
            "install": "installing",
            "start": "starting_engine",
            "pull": "downloading_model",
            "done": "done",
        }.get(stage, "checking")
        text = self.setup[key]
        if stage == "pull" and not detail:
            worker = self.bootstrap_worker
            text += " " + (worker.model if worker is not None
                           and worker.model else bootstrap.default_model())
        if detail:
            text += " · " + detail
        self.setStatus(text, "busy")
        self.transfer.setRange(0, 100 if percent >= 0 else 0)
        if percent >= 0:
            self.transfer.setFormat("%p%")
            self.transfer.setValue(percent)

    def save_setup_marker(self, **values):
        try:
            bootstrap.save_marker(self.setup_marker(), **values)
        except (OSError, ValueError, RecursionError):
            self.setStatus(self.t["save_failed"] + " · setup.json", "warning")

    def bootstrap_finished(self):
        ok, error, model = self.bootstrap_worker.outcome
        models = self.bootstrap_worker.models
        self.bootstrap_worker.deleteLater()
        self.bootstrap_worker = None
        # Never clear update_worker here: dropping the only reference
        # to a running QThread destroys it mid-run (abnormal exit).
        busy = self._bootstrap_busy
        self._bootstrap_busy = False
        locked = self._bootstrap_locked
        if locked:
            self.cancel.setText(self.extra["cancel_download"])
            self._bootstrap_locked = False
            self.cancel.setEnabled(True)
            self.cancel.hide()
            self.transfer.hide()
            self.install.setEnabled(True)
            self.check.setEnabled(True)
            self.unlock()
        self.updateSendState()
        if self.closing:
            self.closing = False
            self.close()
            return
        if busy or self.worker is not None or self.services.pull is not None:
            return
        if ok:
            self.save_setup_marker(setup_done=True, setup_declined=False)
            if models:
                self.installed_models = list(models)
            self.hasLocalModels = True
            self.updateSetupButton()
            self.updatePlaceholder()
            if models:
                self.model.clear()
                self.model.addItems(models)
            if model:
                if self.model.findText(model) < 0:
                    self.model.addItem(model)
                self.model.setCurrentText(model)
            if locked:
                self.setStatus(self.setup["done"], "success")
                self.services.probe()
                self.refresh()
        elif error in ("declined", "cancelled"):
            # Only an explicit "no" suppresses the automatic prompt;
            # cancelling a download is not a decline.
            self.save_setup_marker(setup_done=False,
                                   setup_declined=error == "declined")
            if error == "cancelled":
                self.setStatus(self.setup["cancelled"], "warning")
        else:
            # A failure is not a user decline: keep the guide
            # eligible next launch instead of suppressing it forever.
            self.save_setup_marker(setup_done=False, setup_declined=False)
            self.setStatus(self.setup["failed"] + " · " + error, "error")
            self.services.probe()
        self.updateSetupButton()

    def setStatus(self, text, level="normal"):
        # Keep the endpoint compact. Give progress and errors room to wrap.
        if level == "busy" and motion_enabled():
            if not self.pulse.isActive():
                self.advance_activity()
                self.activity.show()
                self.pulse.start()
        else:
            self.pulse.stop()
            self.activity.hide()
        self.status.setAccessibleName(text)
        if self.status.property("level") == level:
            self.status.setText(text)
            return
        self.status.setWordWrap(level != "normal")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setText(text)
        self.status.setProperty("level", level)
        style = self.status.style()
        style.unpolish(self.status)
        style.polish(self.status)

    def canSend(self, text):
        return (
            bool(text)
            and not self.prompt.composing
            and self.worker is None
            and self.tool_worker is None
            and self._deferred_tools is None
            and self.services.pull is None
            and self.bootstrap_worker is None
            and (bool(self.model.currentText().strip()) or bool(memory.explicit(text)))
        )

    def updateSendState(self):
        text = self.prompt.toPlainText().strip()
        if not text and not (self.prompt.document().isUndoAvailable()
                             or self.prompt.document().isRedoAvailable()):
            # Undo can restore a deleted file excerpt. Keep its untrusted origin.
            self.attachments.discard(self.states[self.index]["id"])
        if self._retry_text and text != self._retry_text:
            self._retry_text = ""
            self.retryChat.hide()
        ready = self.canSend(text)
        self.sendButton.setEnabled(ready)
        self.retryChat.setEnabled(ready)

    def resizePrompt(self):
        doc = self.prompt.document()
        visual = math.ceil(doc.size().height() / max(1, self.prompt.fontMetrics().lineSpacing()))
        lines = max(2, min(6, max(doc.lineCount(), visual)))
        height = lines * self.prompt.fontMetrics().lineSpacing() + 24
        self.prompt.setFixedHeight(min(height, max(64, self.height() // 4)))

    def toggle_sidebar(self):
        if self.sidebar.isVisible() and self.splitter.sizes()[0] > 0:
            self._sidebar_hidden = True
            self.sidebar.hide()
        else:
            self._sidebar_hidden = False
            self.sidebar.show()
            if self.splitter.sizes()[0] == 0:
                self.splitter.setSizes([220, max(400, self.width() - 240)])
        self.updateContentLayout()

    def updateContentLayout(self):
        # Leave room for the longer low-memory warning and for a manually
        # reopened sidebar below the automatic collapse point.
        visible = not self.sidebar.isHidden()
        compact = self.width() < COMPACT
        short = self.height() < SHORT
        self.content.layout().setSpacing(SPACE["sm"] if short else SPACE["md"])
        self.content.layout().setContentsMargins(SPACE["sm"] if visible else 0, 0, 0, 0)
        self.checklist.setFixedHeight(min(112, max(64, self.height() // 8)))
        if compact != self.rings[0].isHidden():
            self.content.setStyleSheet(COMPACT_STYLE if compact else "")
            for ring in self.rings:
                ring.setVisible(not compact)
        labels = getattr(self, "button_labels", None)
        if labels:
            for button, label in zip(self.buttons, labels):
                button.setText("" if compact else label)
                button.setToolTip(label)
                button.setAccessibleName(label)
        self.resizePrompt()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() < COLLAPSE:
            self.sidebar.hide()
        elif not self._sidebar_hidden:
            self.sidebar.show()
        self.updateContentLayout()

    def updatePlaceholder(self):
        state = model_center.onboarding_state(
            self.connected, self.hasLocalModels)
        if state == "checking":
            # Connected but model list not verified yet reads as
            # checking, never as ready to chat.
            text = (self.words["guide_checking_models"]
                    if self.connected else self.extra["connecting"])
        elif state == "offline":
            text = self.extra["not_connected"]
        elif state == "no_model":
            text = self.extra["no_model"]
        else:
            text = self.extra["start_new_chat"] + "\n" + self.words["guide_first_chat"]
        self.chat.empty_title = self.t["new_chat"] if state == "ready" else "Ollama"
        self.chat.setPlaceholderText(text + "\n" + SEND_HINT[self.lang.currentText()])
        self.chat.setAccessibleDescription(text if not self.messages else "")

    def cancelDownload(self):
        self.cancel.setEnabled(False)
        self.setStatus(self.extra["cancelling"], "warning")
        if self._bootstrap_locked:
            self.bootstrap_worker.cancel()
        else:
            self.services.cancel()

    def maybe_auto_update(self):
        if not self.closing and self.update_state.due():
            self.check_updates(manual=False)

    def _update_button_idle(self):
        # Half-width footer button: short label so "· vX.Y.Z" is not
        # clipped; full wording in tooltip/accessible name.
        self.updateButton.setText(
            self.words["update_short"] + " · v" + __version__)
        full = self.words["update_check"] + "  ·  v" + __version__
        self.updateButton.setToolTip(full)
        self.updateButton.setAccessibleName(full)

    def check_updates(self, manual=True):
        if self._update_downloading and self.update_worker is not None:
            self.update_worker.cancel()
            return
        if self.update_worker is not None or self.closing:
            return
        self.update_manual = manual
        self.updateButton.setEnabled(False)
        self.updateButton.setText(self.words["update_checking_short"])
        self.updateButton.setToolTip(self.words["update_checking"])
        self.updateButton.setAccessibleName(self.words["update_checking"])
        worker = UpdateWorker()
        worker.done.connect(self.update_checked)
        worker.finished.connect(self.update_finished)
        self.update_worker = worker
        worker.start()

    def update_finished(self):
        self._update_downloading = False
        worker, self.update_worker = self.update_worker, None
        if worker is not None:
            worker.deleteLater()
        self.updateButton.setEnabled(True)
        self._update_button_idle()
        if self.closing:
            # closeEvent deferred to this thread; retry now that it
            # has finished (other workers/save may still defer again).
            self.close()

    def update_checked(self, release, error):
        manual = self.update_manual
        self.update_state.record()
        if self.closing:
            return
        if error or release is None:
            if manual:
                self.setStatus(self.words["update_failed"] + " · " + error, "warning")
            return
        if not updater.is_newer(release.version):
            if manual:
                self.setStatus(
                    self.words["update_latest"] + "  ·  v" + __version__, "success")
            return
        if not manual and self.update_state.skipped(release.version):
            return
        self.prompt_update(release)

    def prompt_update(self, release):
        box = QMessageBox(self)
        box.setWindowTitle(self.words["update_available"])
        box.setTextFormat(Qt.PlainText)
        notes = release.notes.strip()
        box.setText(
            f"LocalAgent Desktop v{release.version}"
            f"  (v{__version__} → v{release.version})"
            + ("\n\n" + notes[:1200] if notes else ""))
        install = None
        if release.asset_url and release.sha256:
            install = box.addButton(
                self.words["update_install"], QMessageBox.AcceptRole)
        page = box.addButton(self.words["update_page"], QMessageBox.ActionRole)
        skip = box.addButton(self.words["update_skip"], QMessageBox.DestructiveRole)
        later = box.addButton(self.words["update_later"], QMessageBox.RejectRole)
        box.setDefaultButton(install or later)
        try:
            box.exec()
            clicked = box.clickedButton()
        finally:
            box.deleteLater()
        if clicked is skip:
            self.update_state.record(skipped=release.version)
        elif clicked is page:
            QDesktopServices.openUrl(QUrl(release.page_url))
        elif install is not None and clicked is install:
            self.download_update(release)

    def download_update(self, release):
        if self.update_worker is not None or self.closing:
            return
        target = pathlib.Path(sys.executable)
        frozen = getattr(sys, "frozen", False)
        if not (sys.platform == "win32" and frozen
                and target.name.lower() == "localagent.exe"
                and os.access(target.parent.parent, os.W_OK)):
            self.setStatus(self.words["update_manual"], "warning")
            QDesktopServices.openUrl(QUrl(release.page_url))
            return
        self.pending_release = release
        self._update_downloading = True
        self.updateButton.setEnabled(True)
        self.updateButton.setText(self.words["update_downloading"])
        self.setStatus(self.words["update_downloading"], "busy")
        worker = UpdateWorker(release, target.parent)
        worker.progress.connect(self.update_progress_percent)
        worker.done.connect(self.update_downloaded)
        worker.finished.connect(self.update_finished)
        self.update_worker = worker
        worker.start()

    def update_progress_percent(self, percent):
        self.updateButton.setText(f"{percent}%")
        self.setStatus(
            f'{self.words["update_downloading"]} {percent}%', "busy")

    def update_downloaded(self, prepared, error):
        self._update_downloading = False
        if self.closing:
            updater.discard_prepared(prepared)
            return
        if error or prepared is None:
            if error != "cancelled":
                self.setStatus(
                    self.words["update_failed"] + " · " + error, "error")
            return
        if not self.confirm(self.words["update_restart"]):
            updater.discard_prepared(prepared)
            return
        if not self.flush_save():
            updater.discard_prepared(prepared)
            self.setStatus(self.t[16] + " · " + self._save_error, "error")
            return
        try:
            updater.install_and_restart(
                prepared, pathlib.Path(sys.executable))
        except (OSError, ValueError) as exc:
            updater.discard_prepared(prepared)
            self.setStatus(
                self.words["update_failed"] + " · " + str(exc), "error")
            return
        self.close()
        QApplication.quit()

    def guide(self):
        # Connected but no model: the catalog is the honest next step.
        # Offline: retry integrated setup on Windows; elsewhere the
        # user installs manually from ollama.com/download.
        if self.connected and self.hasLocalModels is False:
            self.open_catalog()
        elif sys.platform == "win32":
            self.maybe_bootstrap(force=True)
        elif self.confirm(self.extra["install_prompt"]):
            QDesktopServices.openUrl(QUrl("https://ollama.com/download"))

    def updateSetupButton(self):
        state = model_center.onboarding_state(
            self.connected, self.hasLocalModels)
        self.install.setVisible(state in ("offline", "no_model"))
        if hasattr(self, "words"):
            label = (self.words["guide_get_model"]
                     if state == "no_model" else self.extra["install_ollama"])
            self.install.setText(label)
            self.install.setToolTip(label)
            self.install.setAccessibleName(label)

    def connection(self, online):
        self.connected = online
        self.connectionLabel.setText(
            "●  Ollama  ·  " + self.extra["checking" if online is None
                                   else "connected" if online else "offline"]
        )
        self.connectionLabel.setObjectName("connected" if online else "offline")
        style = self.connectionLabel.style()
        style.unpolish(self.connectionLabel)
        style.polish(self.connectionLabel)
        self.updateSetupButton()
        self.check.setVisible(online is False)
        if hasattr(self, "extra"):
            self.updatePlaceholder()
            # Idle only: never overwrite a busy/error status, and
            # never claim ready before models are verified.
            if self.worker is None and self.services.pull is None \
                    and self.bootstrap_worker is None:
                state = model_center.onboarding_state(
                    self.connected, self.hasLocalModels)
                if state == "offline":
                    self.setStatus(self.extra["not_connected"], "warning")
                elif state == "no_model":
                    self.setStatus(self.extra["no_model"], "warning")

    def metrics(self, h):
        self.stats = h
        self.suggest = core.recommend(h)
        low = h["available"] < 2 and (h["free_vram"] or 0) < 2
        self.info.setText(
            self.extra["low_memory"].replace(". ", ".\n").replace("，", "，\n")
            if low else self.t["suggested_model"] + "\n" + self.suggest + "  ↗"
        )
        self.info.setEnabled(
            not low and not self.worker and not self.tool_worker and not self._bootstrap_locked
            and self.services.pull is None
        )
        gpu = h["gpu_percent"]
        free = h["free_vram"]
        vram = 100 * (1 - free / h["vram"]) if free is not None and h["vram"] else None
        for ring, percent in zip(self.rings, (h["cpu_percent"], h["ram_percent"], gpu, vram)):
            ring.set_percent(percent)
        values = [
            f"{h['cpu_percent']:.0f}%",
            f"{h['ram_percent']:.0f}%",
            "—" if gpu is None else f"{gpu}%",
            (
                "—"
                if free is None
                else f"{max(0,h['vram']-free):.1f}/{h['vram']:g} GiB"
            ),
        ]
        for card, value, tip in zip(
            self.cards,
            values,
            [h["cpu"], f"{h['available']} / {h['ram']} GiB", h["gpu"], h["gpu"]],
        ):
            card.setText(value)
            card.setToolTip(tip)
            card.setAccessibleDescription(tip or "")

    def progress(self, status, percent):
        self.setStatus(f"{getattr(self, 'lastModel', '')} · {status}", "busy")
        self.transfer.setRange(0, 100 if percent >= 0 else 0)
        if percent >= 0:
            self.transfer.setFormat(self.extra["current_layer"] + "  %p%")
            self.transfer.setValue(percent)

    def retryDownload(self):
        self.confirmPull(self.lastModel)

    def downloaded(self, error, cancelled):
        if error == "local_model":
            error = self.words["local_model"]
        self.cancel.setEnabled(True)
        self.cancel.hide()
        self.transfer.hide()
        self.retry.setVisible(bool(error or cancelled))
        self.setStatus(
            error or self.extra["download_cancelled" if cancelled else "download_complete"],
            "error" if error else "warning" if cancelled else "success",
        )
        self.unlock()
        if not error and not cancelled:
            # A re-pull may have replaced the build behind the same tag.
            core.forget_capabilities(self.lastModel)
            if core._model_key(self.lastModel) not in {
                    core._model_key(n) for n in self.installed_models}:
                self.installed_models.append(self.lastModel)
            if self.model.findText(self.lastModel) < 0:
                self.model.addItem(self.lastModel)
        if not error and not cancelled and not core.known_non_chat(self.lastModel):
            self.hasLocalModels = True
            self.updateSetupButton()
            self.updatePlaceholder()
            self.model.setCurrentText(self.lastModel)
        if not self.closing:
            self.services.probe()

    def add_button(self, bar, fn):
        b = QPushButton()
        b.setIconSize(QSize(18, 18))
        b.setObjectName("compactBtn")
        b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        b.setMinimumWidth(50)
        b.clicked.connect(fn)
        bar.addWidget(b)
        self.buttons.append(b)

    def translate(self, l):
        try:
            self.memory.set_language(l)
        except (OSError, ValueError):
            pass
        self.t = dict(WORDS[l])
        t = self.t
        self.button_labels = [BUTTONS[l][key] for key in
                              ("refresh", "pull_model", "delete_model",
                               "read_file", "calculate", "send")]
        for b, label in zip(self.buttons, self.button_labels):
            b.setText(label)
            b.setToolTip(label)
        self.updateContentLayout()
        self.words = labels(l)
        self.memoryButton.setText(self.words["memory"] + (
            " · " + self.memory.vectors.mode if self.memory.semantic else ""))
        self.memoryButton.setToolTip(self.words["memory"])
        self.filesButton.setText(self.words["files"])
        self.filesButton.setToolTip(self.words["files"])
        self.settingsButton.setText(self.words["settings"])
        self.settingsButton.setToolTip(self.words["settings"])
        self.catalogButton.setText(self.words["catalog"])
        self.catalogButton.setToolTip(self.words["catalog"])
        self.mcpButton.setText("MCP")
        self.mcpButton.setToolTip(self.words["mcp"])
        self.desktopButton.setText(("● " if self.computer.enabled else "") + self.words["desktop"])
        self.desktopButton.setToolTip(self.words["desktop"])
        self.tasksButton.setText(self.words["tasks"])
        self.tasksButton.setToolTip(self.words["task_history"])
        self.tasksButton.setAccessibleName(self.words["task_history"])
        self.privacyButton.setText(self.words["privacy_short"])
        self.privacyButton.setToolTip(self.words["privacy"])
        self.privacyButton.setAccessibleName(self.words["privacy"])
        self.pause.setText(self.words["task_resume"]
                           if self.task_engine is not None
                           and self.task_engine.state == "PAUSED"
                           else self.words["task_pause"])
        for toggle, short, description in (
            (self.agent, self.words["tools_short"], t["allow_tools"]),
            (self.webToggle, self.words["web_short"], self.words["web"]),
            (self.mcpToggle, "MCP", self.words["mcp_on"]),
        ):
            toggle.setText(short)
            toggle.setToolTip(description)
            toggle.setAccessibleName(description)
            toggle.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.skill.setAccessibleName(self.words["skill"])
        self.checklist.setAccessibleName(self.words["plan"])
        self.addSkill.setToolTip(self.words["add_skill"])
        self.addSkill.setAccessibleName(self.words["add_skill"])
        self.fill_skills(self.skill.currentData())
        self.planToggle.setText(self.words["plan"])
        self.show_plan()
        self.new.setText("+  " + t["new_chat"])
        self.new.setToolTip(t["new_chat"])
        self.remove.setText(t["delete_chat"])
        self.remove.setToolTip(t["delete_chat"])
        self.extra = dict(EXTRA[l])
        self.setup = dict(SETUP[l])
        self.install.setText(self.extra["install_ollama"])
        self.install.setToolTip(self.extra["install_ollama"])
        self.install.setAccessibleName(self.extra["install_ollama"])
        self.check.setText(self.extra["check_again"])
        self.check.setToolTip(self.extra["check_again"])
        self.check.setAccessibleName(self.extra["check_again"])
        if self.update_worker is None:
            self._update_button_idle()
        self.settingsButton.setAccessibleName(self.words["settings"])
        self.cancel.setText(self.extra["cancel_download"])
        self.stop.setText(self.extra["stop"])
        self.stop.setShortcut("Escape")
        self.retryChat.setText(self.extra["retry"])
        self.editButton.setText(self.words["edit_message"])
        self.editButton.setToolTip(self.words["edit_message_hint"])
        self.editButton.setAccessibleName(self.words["edit_message_hint"])
        self.regenButton.setText(self.words["regenerate"])
        self.regenButton.setToolTip(self.words["regenerate_hint"])
        self.regenButton.setAccessibleName(self.words["regenerate_hint"])
        self.branchPrev.setToolTip(self.words["branch_prev"])
        self.branchPrev.setAccessibleName(self.words["branch_prev"])
        self.branchNext.setToolTip(self.words["branch_next"])
        self.branchNext.setAccessibleName(self.words["branch_next"])
        self.update_branch_controls()
        self.toggleSidebar.setToolTip(self.extra["toggle_sidebar"])
        self.toggleSidebar.setAccessibleName(self.extra["toggle_sidebar"])
        self.historyLabel.setText(t["history"])
        with QSignalBlocker(self.historyView):
            self.historyView.clear()
            for view in core.CHAT_VIEWS:
                self.historyView.addItem(self.words["view_" + view], view)
            self.historyView.setCurrentIndex(
                max(0, self.historyView.findData(self.history_view)))
        self.historyView.setAccessibleName(self.words["view_" + self.history_view])
        self.historyFilter.setPlaceholderText(self.words["history_filter"])
        self.historyFilter.setAccessibleName(self.words["history_filter"])
        self.history.setAccessibleName(t["history"])
        self.prompt.setAccessibleName(t["message_hint"])
        self.model.setAccessibleName(self.extra["models"])
        self.lang.setAccessibleName("Language")
        self.chat.setAccessibleName(t["history"])
        self.status.setAccessibleName(t["ready"])
        self.transfer.setAccessibleName(self.extra["current_layer"])
        self.sendButton.setToolTip(SEND_HINT[l])
        self.prompt.setToolTip(SEND_HINT[l])
        self.retry.setText(self.extra["retry_download"])
        self.info.setToolTip(self.extra["use_suggestion"])
        # Accessible names for controls whose visible text carries
        # decoration ("+ ", "● ", dynamic counts) or is only a short
        # form; screen readers should hear the plain action.
        for widget, name in (
            (self.new, t["new_chat"]),
            (self.remove, t["delete_chat"]),
            (self.memoryButton, self.words["memory"]),
            (self.filesButton, self.words["files"]),
            (self.catalogButton, self.words["catalog"]),
            (self.mcpButton, self.words["mcp"]),
            (self.desktopButton, self.words["desktop"]),
            (self.planToggle, self.words["plan"]),
            (self.cancel, self.extra["cancel_download"]),
            (self.retry, self.extra["retry_download"]),
            (self.retryChat, self.extra["retry"]),
            (self.stop, self.extra["stop"]),
            (self.pause, self.pause.text()),
            (self.info, self.extra["use_suggestion"]),
            (self.model.lineEdit(), self.extra["models"]),
        ):
            widget.setAccessibleName(name)
        self.metrics(self.stats)
        self.connection(self.connected)
        self.model.lineEdit().setPlaceholderText(t["choose_model"])
        self.prompt.setHint(t["message_hint"])
        self.updatePlaceholder()
        self.setStatus(
            (t["history_unavailable"] + " · "
             + self.words["history_unsaved"]) if self.readonly
            else (self.words["history_recovered"] + " · "
                  + self.history_recovery) if self.history_recovery
            else "Ollama   ·   127.0.0.1:11434",
            "warning" if self.readonly or self.history_recovery
            else "normal",
        )
        # Every profile JsonFile, not just memory/skills: mcp.json
        # (holds server secrets), knowledge, tasks, update state
        # and the desktop log can each fail to load or to migrate
        # off legacy plaintext, and none of that may stay silent.
        problem = (self.memory.file.error or self.memory.settings.error
                   or self.skills.file.error
                   or self.mcp_config.error
                   or self.knowledge.file.error
                   or self.task_history.file.error
                   or self.update_state.file.error
                   or self.computer.log.error
                   or "; ".join(storage.migration_errors()))
        if problem and not self.readonly:
            self.setStatus(self.words["failed"] + " · " + problem, "warning")
        self.remove.setEnabled(not self.readonly)
        self.resizePrompt()
        self.updateSendState()
        self.render(refresh_history=True)

    def render(self, preserve_scroll=False, refresh_history=False):
        bar = self.chat.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 32
        position = bar.value()
        with QSignalBlocker(self.history):
            # Only the active chat's title can change during a response.
            rebuild = refresh_history or self.history.count() != len(self.chats)
            # Display order: pinned first, stable otherwise. Rows carry
            # the real chat index in UserRole; chats/states never move.
            order = sorted(range(len(self.chats)),
                           key=lambda i: (not (i < len(self.states)
                                               and self.states[i].get("pinned")), i))
            if rebuild:
                self.history.clear()
            rows = order if rebuild else (self.index,)
            for i in rows:
                chat = self.chats[i]
                state = self.states[i] if i < len(self.states) else {}
                title = core.chat_title(chat, state, self.t["new_chat"])
                marks = ("📌 " if state.get("pinned") else "") + \
                        ("★ " if state.get("favorite") else "")
                title = marks + title
                if rebuild:
                    item = QListWidgetItem(self.history_icon, title, self.history)
                    item.setData(Qt.UserRole, i)
                else:
                    item = next((self.history.item(r)
                                 for r in range(self.history.count())
                                 if self.history.item(r).data(Qt.UserRole) == i), None)
                    if item is None:
                        continue
                    item.setText(title)
                item.setToolTip("<qt>" + escape(title) + "</qt>")
            self.history.setCurrentRow(order.index(self.index)
                                       if self.index in order else -1)
        self.filter_history(self.historyFilter.text())
        roles = {role: self.t["role_" + role]
                 for role in ("user", "assistant", "tool")}
        self.chat.sync(self.messages, roles)
        self.update_branch_controls()
        self.chat.setAccessibleDescription("" if self.messages else self.chat.placeholderText())
        self.update_copy(self.chat.textCursor().hasSelection())
        if preserve_scroll and not follow:
            bar.setValue(min(position, bar.maximum()))
        else:
            bar.setValue(bar.maximum())

    def _history_view_changed(self, _index):
        view = self.historyView.currentData()
        if view in core.CHAT_VIEWS:
            self.history_view = view
            self.filter_history(self.historyFilter.text())

    def filter_history(self, text):
        for row in range(self.history.count()):
            item = self.history.item(row)
            i = item.data(Qt.UserRole)
            state = self.states[i] if i is not None and i < len(self.states) else {}
            item.setHidden(i is None or not core.chat_matches(
                self.chats[i], state, text, self.history_view))

    def select_row(self, row):
        item = self.history.item(row) if row >= 0 else None
        if item is not None and item.data(Qt.UserRole) is not None:
            self.select(item.data(Qt.UserRole))

    def history_menu(self, pos):
        item = self.history.itemAt(pos)
        if item is None:
            return
        row = item.data(Qt.UserRole)
        state = self.states[row]
        menu = QMenu(self)
        actions = {}
        if not self.readonly:
            for key, flag in (("chat_pin", "pinned"), ("chat_favorite", "favorite"),
                              ("chat_archive", "archived")):
                label = self.words["chat_un" + key[5:]] if state.get(flag) \
                    else self.words[key]
                actions[menu.addAction(label)] = flag
            menu.addSeparator()
        export = menu.addAction(self.words["chat_export"])
        restore = menu.addAction(self.words["export_restore"]) \
            if self._last_export and self._last_export[1] else None
        chosen = menu.exec(self.history.mapToGlobal(pos))
        if chosen in actions:
            flag = actions[chosen]
            state[flag] = not state.get(flag)
            if self.save(sync=True):
                self.render(refresh_history=True)
            else:
                state[flag] = not state[flag]
        elif chosen is export:
            self.export_chat(row)
        elif restore is not None and chosen is restore:
            self.restore_export()

    def export_chat(self, row):
        title = core.chat_title(self.chats[row], self.states[row], self.t["new_chat"])
        path, selected = QFileDialog.getSaveFileName(
            self, self.words["chat_export"], core.export_filename(title, "md"),
            "Markdown (*.md);;Text (*.txt);;JSON (*.json)")
        if not path:
            return
        fmt = ("json" if path.lower().endswith(".json")
               else "txt" if path.lower().endswith(".txt")
               else "md" if path.lower().endswith(".md")
               else "json" if "JSON" in selected
               else "txt" if "Text" in selected else "md")
        if not path.lower().endswith("." + fmt):
            path += "." + fmt
        content = core.export_chat(self.chats[row], fmt, title)
        try:
            # Preview before anything changes: diff/summary of what
            # replacing the chosen file would do. The write itself
            # backs the old file up beside it and publishes
            # atomically, so a failure leaves it byte-identical.
            expected = writeguard.snapshot(path)
            old, size = writeguard.read_existing(path)
            info = writeguard.preview(old, content, old_size=size)
            if not info["exists"]:
                summary = self.words["export_new_file"].format(
                    bytes=info["new_bytes"], lines=info["added"])
            elif info["identical"]:
                summary = self.words["export_identical"]
            elif info["binary"]:
                summary = self.words["export_binary"]
            elif old is None:
                summary = self.words["export_too_large"].format(
                    old=info["old_bytes"])
            else:
                summary = self.words["export_overwrite"].format(
                    old=info["old_bytes"], new=info["new_bytes"],
                    added=info["added"], removed=info["removed"])
            text = path + "\n" + summary
            if info["diff"]:
                text += "\n\n" + info["diff"]
            if info["truncated"]:
                text += "\n" + self.words["export_diff_truncated"]
            if not approval_dialog(
                    self, text, title=self.words["export_preview"]):
                return
            result = writeguard.write_text(path, content, expected=expected)
        except (OSError, ValueError) as error:
            self.setStatus(self.words["failed"] + " · " + str(error), "warning")
            return
        self._last_export = (result["path"], result["backup"])
        if result["backup"]:
            self.setStatus(self.words["export_done_backup"].format(
                name=pathlib.Path(result["backup"]).name), "success")
        else:
            self.setStatus(result["path"], "normal")

    def restore_export(self):
        if not self._last_export or not self._last_export[1]:
            return
        path, backup = self._last_export
        try:
            expected = writeguard.snapshot(path)
            expected_backup = writeguard.snapshot(backup)
        except (OSError, ValueError) as error:
            self.setStatus(self.words["failed"] + " · " + str(error), "warning")
            return
        if not self.confirm(self.words["export_restore_confirm"].format(
                backup=backup, path=path)):
            return
        try:
            result = writeguard.restore(
                path, backup, expected=expected,
                expected_backup=expected_backup)
        except (OSError, ValueError) as error:
            self.setStatus(self.words["failed"] + " · " + str(error), "warning")
            return
        # Restore backed the replaced file up too: restoring again
        # toggles back, so keep pointing at the newest backup.
        self._last_export = (result["path"], result["backup"])
        self.setStatus(self.words["export_restored"], "success")

    # -- conversation branches: edit / regenerate / switch ----------
    def update_branch_controls(self):
        if not hasattr(self, "branchPrev"):
            return
        busy = self.worker is not None or self.tool_worker is not None
        usable = not busy and not self.readonly
        points = branches.points_info(self.states[self.index]) \
            if self.states else []
        latest = points[-1] if points else None
        for widget in (self.branchPrev, self.branchCount, self.branchNext):
            widget.setVisible(latest is not None)
        if latest is not None:
            self.branchCount.setText(
                f"{latest['active'] + 1}/{latest['count']}")
            label = self.words["branch_of"].format(
                active=latest["active"] + 1, count=latest["count"],
                at=latest["at"] + 1)
            self.branchCount.setToolTip(label)
            self.branchCount.setAccessibleName(label)
        self.branchPrev.setEnabled(usable)
        self.branchNext.setEnabled(usable)
        self.editButton.setVisible(
            any(m.get("role") == "user" for m in self.messages))
        self.editButton.setEnabled(usable)
        self.regenButton.setVisible(any(
            m.get("role") == "assistant" for m in self.messages))
        self.regenButton.setEnabled(usable)

    def chat_menu(self, pos):
        index = self.chat.message_at(
            self.chat.cursorForPosition(pos).position())
        menu = QMenu(self)
        copy = menu.addAction(self.words[
            "copy_selection" if self.chat.textCursor().hasSelection()
            else "copy_reply"])
        busy = self.worker is not None or self.tool_worker is not None \
            or self.readonly
        edit = regen = prev = next_ = None
        if index is not None and 0 <= index < len(self.messages) and not busy:
            role = self.messages[index].get("role")
            if role == "user":
                edit = menu.addAction(self.words["edit_message"])
            elif role == "assistant":
                regen = menu.addAction(self.words["regenerate"])
            points = [info for info in branches.points_info(
                self.states[self.index]) if info["at"] == index]
            if points:
                prev = menu.addAction(self.words["branch_prev"])
                next_ = menu.addAction(self.words["branch_next"])
        chosen = menu.exec(self.chat.mapToGlobal(pos))
        if chosen is copy:
            self.copy_chat()
        elif edit is not None and chosen is edit:
            self.edit_message(index)
        elif regen is not None and chosen is regen:
            self.regenerate_message(index)
        elif prev is not None and chosen is prev:
            self.switch_branch(-1, points[-1]["path"])
        elif next_ is not None and chosen is next_:
            self.switch_branch(1, points[-1]["path"])

    def _branch_apply(self, mutate):
        """Run a branch mutation, persist it, roll back on failure."""
        messages = copy.deepcopy(self.messages)
        state = copy.deepcopy(self.states[self.index])
        try:
            mutate(self.messages, self.states[self.index])
        except branches.BranchError as error:
            self.setStatus(self.words["branch_failed"] + " · "
                           + str(error), "warning")
            return False
        if not self.save(sync=True):
            self.messages[:] = messages
            self.states[self.index].clear()
            self.states[self.index].update(state)
            self.render()
            return False
        self.render()
        return True

    def _turn_blocked(self):
        if self.readonly or self.worker is not None \
                or self.tool_worker is not None \
                or self.services.pull is not None \
                or self.bootstrap_worker is not None:
            return True
        if not self.model.currentText().strip():
            self.setStatus(self.t["choose_model"], "warning")
            return True
        if core.cloud_model(self.model.currentText()):
            self.setStatus(self.words["local_only"], "warning")
            return True
        if core.known_non_chat(self.model.currentText()):
            self.setStatus(self.words["local_model"], "warning")
            return True
        try:
            self.memory.set_model(self.model.currentText().strip())
        except (OSError, ValueError):
            pass
        return False

    def _maybe_route(self, text, attached):
        """Opt-in routing suggestion for one outgoing turn.

        Suggestion only: ask first, switch only on confirmation.
        Candidates are verified installed local models; the manual
        selection stands whenever the user declines. Called with the
        actual turn text from send/edit/regenerate alike."""
        if not self.memory.routing_suggestions or attached or not text:
            return
        suggestion = model_center.suggest_route(
            text, self.model.currentText().strip(),
            self.installed_models, core.MODEL_CATALOG,
            core.catalog_budget(self.stats))
        if suggestion:
            reason = self.words.get(
                "route_reason_" + suggestion["reason"],
                self.words["route_task_" + suggestion["task"]])
            if self.confirm(self.words["route_suggest"].format(
                    model=suggestion["model"], reason=reason)):
                self.model.setCurrentText(suggestion["model"])
                try:
                    self.memory.set_model(suggestion["model"])
                except (OSError, ValueError):
                    pass

    def edit_message(self, index=None):
        if index is None:
            index = next((i for i in range(len(self.messages) - 1, -1, -1)
                          if self.messages[i].get("role") == "user"), None)
        if index is None or self._turn_blocked():
            return
        text, ok = QInputDialog.getMultiLineText(
            self, self.words["edit_prompt"], self.words["edit_prompt"],
            self.messages[index]["content"])
        if not ok or not text.strip():
            return
        self._maybe_route(text.strip(),
                          bool(self.messages[index].get("attachment")))
        if self._branch_apply(
                lambda chat, state: branches.edit_user(
                    chat, state, index, text)):
            self._begin_turn(text.strip())

    def regenerate_message(self, index=None):
        if index is None:
            index = next((i for i in range(len(self.messages) - 1, -1, -1)
                          if self.messages[i].get("role") == "assistant"),
                         None)
        if index is None or self._turn_blocked():
            return
        source = next((m for m in reversed(self.messages[:index])
                       if m.get("role") == "user"), None)
        query = source["content"] if source else ""
        if not query:
            return
        self._maybe_route(query, bool(source.get("attachment")))
        # Snapshot for failure restore: a failed regeneration must
        # put back the exact pre-branch conversation, never pop the
        # shared user question into an unpersisted draft.
        snapshot = (copy.deepcopy(self.messages),
                    copy.deepcopy(self.states[self.index]))
        if self._branch_apply(
                lambda chat, state: branches.regenerate(chat, state, index)):
            self._regen_snapshot = snapshot
            self._begin_turn(query)

    def switch_branch(self, delta, path=None):
        if self.worker is not None or self.tool_worker is not None \
                or self.readonly:
            return
        if path is None:
            points = branches.points_info(self.states[self.index])
            if not points:
                return
            path = points[-1]["path"]
        self._branch_apply(
            lambda chat, state: branches.switch(chat, state, path,
                                                delta=delta))

    def _begin_turn(self, query):
        self.planning = self.planToggle.isChecked() \
            or skills.wants_plan(query)
        agent_on = self.agent.isChecked()
        # Two different features shared one flag: plan without the
        # agent is the legacy numbered checklist; plan with the
        # agent is the structured plan -> approval -> tools ->
        # verify loop.  A text-triggered plan ("计划…") with the
        # agent on also takes the structured path; the approval
        # gate is what protects a user who only wanted a checklist.
        legacy_plan = self.planning and not agent_on
        structured_plan = self.planning and agent_on
        self.tool_rounds = 0
        # Any engine left over from an abnormal turn end is recorded
        # as partial instead of leaking into the new turn's budget.
        # Finished before the new turn's flags replace the old ones,
        # so its partial judgement uses the old turn's semantics.
        self._finish_task(ok=False, partial=True)
        self._legacy_plan = legacy_plan
        self._structured_plan = structured_plan
        self._deferred_tools = None
        self._paused_tools = False
        # Every chat turn gets one deadline engine from the start,
        # so model precheck, planning, generation, tools and the
        # async-save continuation share a single budget instead of
        # each stage minting its own.  Plain chat is not recorded
        # as a task unless tools actually appear (see done()).
        self.task_engine = task_engine.TaskEngine()
        self.task_started_at = time.time()
        self.task_recorded = not agent_on
        self.agent_plan = None
        self._plan_events = []
        self._plan_warning = ""
        self._plan_prompt = ""
        self._plan_gate = None
        self._plan_outcome = ""
        self._plan_invalid = False
        self._plan_partial = False
        self.task_engine.transition(
            "PLANNING" if self._structured_plan else "RUNNING")
        self.show_plan()
        self.request(agent_on)

    def select(self, i):
        if i < 0:
            return
        self._retry_text = ""
        self.retryChat.hide()
        self.drafts[self.index] = self.prompt.toPlainText()
        self.index = i
        self.messages = self.chats[i]
        self.prompt.setDraft(self.drafts[i])
        self.show_plan()
        self.render()

    def create(self):
        # A fresh chat is neither favorite nor archived; leave those
        # views so the new row is visible instead of silently hidden.
        if self.history_view != "all":
            self.historyView.setCurrentIndex(
                max(0, self.historyView.findData("all")))
        self.chats.append([])
        self.states.append(core.conversation())
        self.drafts.append("")
        self.select(len(self.chats) - 1)
        if not self.save() and not self.readonly:
            self.setStatus(self.t["save_failed"], "error")
        self.prompt.setFocus()

    def _history_chars(self, chats, states):
        total = 0
        for chat in chats:
            for message in chat:
                total += len(message.get("content", "")) + 80
                if message.get("tool_calls"):
                    total += len(str(message["tool_calls"]))
                if total > self.SAVE_ASYNC_CHARS:
                    return total
        for state in states or []:
            total += sum(len(step.get("text", "")) + 40
                         for step in state.get("plan", []))
            if state.get("branches"):
                total += len(str(state["branches"]))
                if total > self.SAVE_ASYNC_CHARS:
                    return total
        return total

    def save(self, chats=None, states=None, sync=False):
        """Persist history; large histories save off the UI thread.

        Small histories keep the old synchronous contract (callers
        roll back on failure).  A large history is snapshotted and
        queued to a coalescing writer thread: the UI never blocks
        serialising/fsyncing megabytes, a new chat can still send
        when the file is at the 32 MiB cap (the writer reports the
        oversize error asynchronously), and every later save rewrites
        the full state so a transient failure self-heals.  sync=True
        (chat deletion, explicit remember) waits for any queued write
        and commits before returning.
        """
        self._last_save_queued = False
        if self.readonly:
            self.setStatus(self.t["history_unavailable"], "warning")
            return False
        chats = self.chats if chats is None else chats
        states = self.states if states is None else states
        if not sync and self._history_chars(chats, states) > self.SAVE_ASYNC_CHARS:
            snapshot = (STORE, copy.deepcopy(chats), copy.deepcopy(states))
            with self._save_condition:
                self._save_pending = snapshot
                if self._save_thread is None or not self._save_thread.is_alive():
                    self._save_thread = threading.Thread(
                        target=self._save_loop, daemon=True,
                        name="localagent-history-save")
                    try:
                        self._save_thread.start()
                    except RuntimeError:
                        # Thread creation failed: write inline rather
                        # than leaving a queued snapshot nobody drains.
                        self._save_thread = None
                        self._save_pending = None
                        try:
                            core.save(snapshot[0], snapshot[1], snapshot[2])
                        except Exception as e:
                            self._save_error = str(e)
                            self.setStatus(self.t["save_failed"] + " · " + str(e), "error")
                            return False
                        self._save_error = ""
                        self._land_pending_memory()
                        return True
                # A writer thread owns the snapshot now: queued, not
                # yet saved.  Callers check _last_save_queued.
                self._last_save_queued = True
            return True
        with self._save_condition:
            # A synchronous commit supersedes any queued snapshot and
            # must not be overwritten by an in-flight older write.
            self._save_pending = None
            while self._save_writing:
                self._save_condition.wait()
        try:
            core.save(STORE, chats, states)
        except Exception as e:
            with self._save_condition:
                self._save_error = str(e)
            self.setStatus(self.t["save_failed"] + " · " + str(e), "error")
            return False
        with self._save_condition:
            self._save_error = ""
        # A synchronous commit also lands any turn whose memory commit
        # was waiting on an earlier queued write it superseded.
        self._land_pending_memory()
        return True

    def _save_loop(self):
        while True:
            with self._save_condition:
                if self._save_pending is None:
                    self._save_thread = None
                    return
                snapshot, self._save_pending = self._save_pending, None
                self._save_writing = True
            error = ""
            try:
                core.save(snapshot[0], snapshot[1], snapshot[2])
            except Exception as e:
                # Any failure (TypeError/MemoryError included) must
                # clear _save_writing below; an escaping exception
                # would wedge flush/close forever.
                error = str(e) or type(e).__name__
            with self._save_condition:
                self._save_writing = False
                # Record before notifying: flush_save waiters and the
                # deferred-close handler must see this outcome, and a
                # newer queued write overwrites it with its own.
                self._save_error = error
                self._save_condition.notify_all()
            if error:
                self.save_failed.emit(error)
            self.save_finished.emit()

    def _save_busy(self):
        with self._save_condition:
            return self._save_pending is not None or self._save_writing

    def flush_save(self, timeout=None):
        """Wait for queued history writes; True only if they landed."""
        with self._save_condition:
            idle = self._save_condition.wait_for(
                lambda: self._save_pending is None and not self._save_writing,
                timeout)
            return idle and not self._save_error

    def _queued_save_failed(self):
        """True when the last save() queued async and already failed.

        The writer can finish before the caller regains the UI
        thread; with nothing else queued, _save_error is that
        write's outcome even though save_finished has not run yet.
        """
        return (self._last_save_queued and bool(self._save_error)
                and not self._save_busy())

    def _save_failed(self, error):
        self.setStatus(self.t["save_failed"] + " · " + error, "error")

    def _land_pending_memory(self):
        pending, self._pending_memory = self._pending_memory, []
        if not pending:
            return
        warnings = []
        for messages, source, turn_warnings in pending:
            warnings.extend(turn_warnings)
            try:
                self.memory.complete(messages, source)
            except (OSError, ValueError) as exc:
                warnings.append(self.words["failed"] + " · " + str(exc))
        if self.worker is None and not self.closing:
            status = " · ".join(warnings) or self.t["ready"]
            if self._last_metrics:
                status += " · " + self._last_metrics
            self.setStatus(status, "warning" if warnings else "success")

    def _rollback_unsaved_send(self):
        """Undo a send whose async history write failed.

        Only while the turn produced nothing else: the user message
        is still last, no worker is running and the draft box is
        empty.  Otherwise the history stays (a later full-state
        save self-heals) and the error status is the honest signal.
        """
        pending, self._unsaved_send = self._unsaved_send, None
        if pending is None:
            return
        message, draft, chat_id, attached = pending
        if (self.worker is not None or self.tool_worker is not None
                or not self.messages or self.messages[-1] is not message
                or self.prompt.toPlainText().strip()):
            return
        self.messages.pop()
        self.prompt.setPlainText(draft)
        if attached:
            self.attachments.add(chat_id)
        self.render()

    def _save_finished(self):
        if self._save_busy():
            return  # a newer write is queued; its outcome decides
        deferred, self._deferred_tools = self._deferred_tools, None
        if self._save_error:
            # History did not land: drop the deferred memory commit,
            # cancel any deferred close and stay open so the user can
            # fix the cause and retry instead of losing the chat.
            self._pending_memory = []
            self.closing = False
            self._rollback_unsaved_send()
            self._save_failed(self._save_error)
            if deferred is not None:
                # The tool loop must not run further rounds on an
                # unrecorded result: finish like a synchronous
                # save failure in tools_done.
                self._finish_task(ok=False, partial=deferred)
                self.finish_turn()
                self.stop.hide()
                self.stop.setEnabled(True)
                self.fail(self.status.text())
                self.unlock()
            return
        self._unsaved_send = None
        self._land_pending_memory()
        if self.closing:
            if deferred is not None:
                # Tools already executed and their results just
                # landed; closing must still settle the task into
                # history instead of dropping the deferred round.
                self._finish_task(partial=deferred, cancelled=True)
                self.finish_turn()
            self.close()
            return
        if deferred is not None:
            if self.computer.stop.is_set():
                self._paused_tools = False
                self._finish_task(partial=True, cancelled=True)
                self.finish_turn()
                self.stop.hide()
                self.stop.setEnabled(True)
                self.fail("cancelled")
                self.unlock()
                return
            engine = self.task_engine
            if engine is not None and engine.expired():
                # The save outlived the task budget: timeout is a
                # failure/partial, never a user cancellation, and
                # no further generation round may start.
                self._paused_tools = False
                self._finish_task(ok=False, partial=deferred)
                self.finish_turn()
                self.pause.hide()
                self.stop.hide()
                self.stop.setEnabled(True)
                self.fail("timeout")
                self.unlock()
                return
            if engine is not None and engine.state == "PAUSED":
                # Pause freezes the deadline; hold the continuation
                # until Resume instead of cancelling the task.
                self._paused_tools = True
                self.pause.setText(self.words["task_resume"])
                self.pause.show()
                self.stop.show()
                self.stop.setEnabled(True)
                self.setStatus(self.words["task_paused"], "warning")
                return
            self._paused_tools = False
            self.request(True)

    def confirm(self, text, title=None, timeout_ms=None, paused=None,
                timed_out=None, expired=None):
        box = QMessageBox(self)
        # Without a title Qt falls back to the executable name
        # ("python" from source) and the box shrinks to its text.
        box.setWindowTitle(title or "LocalAgent Desktop")
        box.setMinimumSize(380, 160)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        yes = box.addButton(self.t["confirm"], QMessageBox.AcceptRole)
        no = box.addButton(self.t["cancel"], QMessageBox.RejectRole)
        box.setDefaultButton(no)
        timer = None
        if timeout_ms is not None:
            # Approval dialogs auto-reject at the task deadline; an
            # abandoned box must not answer a later approval.
            # Pausing freezes the deadline, so only unpaused time
            # counts toward the timeout.
            timer = QTimer(box)

            def expire():
                # Record *why* the box closed before rejecting: a
                # timer reject is a deadline timeout, not the user
                # answering no, and the worker cannot tell them
                # apart from the decision event alone.
                if timed_out is not None:
                    timed_out.append(True)
                box.reject()

            if paused is None:
                timer.setSingleShot(True)
                timer.timeout.connect(expire)
                timer.start(max(0, int(timeout_ms)))
            else:
                remaining = [max(0, int(timeout_ms))]

                def tick():
                    # Hard cap runs through pause (see panels).
                    if expired is not None and expired():
                        timer.stop()
                        expire()
                        return
                    if not paused():
                        remaining[0] -= 100
                        if remaining[0] <= 0:
                            timer.stop()
                            expire()
                timer.timeout.connect(tick)
                timer.start(100)
        try:
            box.exec()
            return box.clickedButton() == yes
        finally:
            if timer is not None:
                timer.stop()
            box.deleteLater()

    def clear(self):
        item = self.history.currentItem()
        title = item.text() if item else ""
        if self.confirm(self.t["delete_chat_confirm"] + ("\n" + title if title else "")):
            remaining = self.chats[: self.index] + self.chats[self.index + 1 :]
            # Commit the deletion before discarding any in-memory drafts.
            updated = remaining or [[]]
            states = self.states[:self.index] + self.states[self.index + 1:]
            states = states or [core.conversation()]
            if not self.save(updated, states, sync=True):
                return
            source = self.states[self.index]["id"]
            try:
                self.memory.delete_source(source)
            except (OSError, ValueError, RecursionError) as exc:
                # The profile uses separate files. Restore history for a retry if possible.
                restored = self.save(sync=True)
                self.setStatus(self.words["failed"] + " · memory.json · " + str(exc)
                               + ("" if restored else " · " + self.status.text()), "error")
                if restored:
                    return
            self.attachments.discard(source)
            self._retry_text = ""
            self.retryChat.hide()
            self.chats = updated
            self.states = states
            self.drafts.pop(self.index)
            if not remaining:
                self.drafts = [""]
            self.index = min(self.index, len(self.chats) - 1)
            self.messages = self.chats[self.index]
            self.prompt.setDraft(self.drafts[self.index])
            self.show_plan()
            self.render()

    def start(self, k, d, prepare=None):
        self.error = False
        self._thinking_seen = False
        self.answer_chunks = []
        provider = (self.task_engine.remaining
                    if k == "chat" and self.task_engine is not None
                    else None)
        self.worker = _ChatWorker(k, d, prepare, provider) if k == "chat" \
            else Worker(k, d, prepare)
        self.worker.chunk.connect(self.chunk)
        self.worker.plan_ready.connect(self._plan_ready)
        if isinstance(self.worker, _ChatWorker):
            self.worker.plan_needs.connect(self._approve_plan)
        self.worker.failed.connect(self.fail)
        self.worker.result.connect(self.result)
        self.worker.finished.connect(self.done)
        self.stop.setVisible(k == "chat")
        self.lock()
        self.worker.start()

    def lock(self):
        self._controls_locked = True
        if self.bootstrap_worker is not None and not self._bootstrap_locked:
            # A manual model operation supersedes an in-flight setup probe.
            # Its stale results must not overwrite the new model selection.
            self._bootstrap_busy = True
            self.bootstrap_worker.cancel()
        self.retry.hide()
        self.controls = self.buttons + [self.catalogButton,
            self.info,
            self.new,
            self.remove,
            self.history,
            self.lang,
            self.model,
            self.agent,
            self.memoryButton,
            self.filesButton,
            self.mcpButton,
            self.desktopButton,
            self.tasksButton,
            self.privacyButton,
            self.historyView,
            self.install,
            self.updateButton,
            self.webToggle,
            self.mcpToggle,
            self.skill,
            self.addSkill,
            self.planToggle,
            self.checklist,
            self.retryChat,
            self.branchPrev,
            self.branchNext,
            self.editButton,
            self.regenButton,
        ]
        for b in self.controls:
            b.setEnabled(False)
        self.setStatus(self.t["working"], "busy")

    def unlock(self):
        self._controls_locked = False
        for b in self.controls:
            b.setEnabled(True)
        self.remove.setEnabled(not self.readonly)
        self.update_branch_controls()
        self.update_tool_switches()
        self.metrics(self.stats)
        self.updateSendState()

    def fail(self, s):
        self.error = True
        if s == "local_model":
            s = self.words["local_model"]
        self.setStatus(
            self.t["start_ollama_retry"] if s == "offline" else self.extra["generation_stopped"] if s == "cancelled" else self.words["task_timeout"] if s == "timeout" else s,
            "warning" if s in ("cancelled", "timeout") else "error",
        )

    def check_emergency(self):
        if self.computer.platform and self.computer.platform.escape():
            self.stopGeneration()

    def toggle_pause(self):
        engine = self.task_engine
        if engine is None or (self.tool_worker is None
                              and not self._paused_tools):
            return
        if engine.state == "PAUSED":
            if not engine.resume():
                # Hard cap passed while paused: timeout, not resume.
                self._paused_tools = False
                self._deferred_tools = None
                self._finish_task(ok=False, partial=True)
                self.finish_turn()
                self.pause.hide()
                self.stop.hide()
                self.fail("timeout")
                self.unlock()
                return
            self.pause.setText(self.words["task_pause"])
            if self._paused_tools and self.tool_worker is None:
                self._paused_tools = False
                if self._deferred_tools is None and not self._save_busy():
                    self.pause.hide()
                    self.request(True)
                # Else the async-save completion resumes the loop.
        elif engine.pause():
            self.pause.setText(self.words["task_resume"])
            if self._paused_tools:
                self.setStatus(self.words["task_paused"], "warning")

    def _finish_task(self, ok=True, partial=False, cancelled=False):
        """Close the task engine once and persist its redacted record.

        Idempotent: every turn-end path (final answer, cancel, error,
        next send) may call it; only the first records. A history
        write failure never masks the turn outcome — it is kept on
        self.task_history.error and shown in the Tasks panel.
        """
        engine = self.task_engine
        if engine is None:
            return
        if self.task_recorded:
            # Plain-chat deadline engine: close it without writing
            # a task-history record, and never leak it into the
            # next turn's budget.
            self.task_engine = None
            self.task_started_at = None
            self._paused_tools = False
            self.pause.hide()
            return
        # A partial verdict normally needs a successful tool behind
        # it (otherwise the honest state is FAILED/CANCELLED), but a
        # structured-plan turn can be partial with zero tool calls:
        # an invalid plan, or an approved plan the model never
        # executed, still produced a final answer.  That must not
        # be upgraded to COMPLETED by stripping the partial flag.
        partial = partial and (engine.successes > 0
                               or self._plan_partial)
        self.task_recorded = True
        try:
            if cancelled and engine.state not in task_engine.TERMINAL:
                if engine.state == "PAUSED":
                    engine.resume()
                engine.finish(partial=partial, cancelled=True)
            else:
                engine.finish(ok=ok, partial=partial)
        except task_engine.TaskError:
            engine.note("state", engine.state)
            # Record whatever state we reached; never leak the
            # engine/pause button by returning early.
        try:
            self.task_history.append(
                engine.record(),
                started=self.task_started_at, ended=time.time())
        except (OSError, ValueError):
            # Kept on task_history.append_error for the Tasks panel;
            # also surface now so the loss is not silent.
            self.setStatus(self.words["failed"] + " · "
                           + self.task_history.error, "warning")
        self.task_engine = None
        self.task_started_at = None
        self._paused_tools = False
        self.pause.hide()
        self.pause.setText(self.words["task_pause"])

    def stopGeneration(self):
        self.computer.stop.set()
        if (self.tool_worker or self._plan_gate is not None
                or self.emergency.isActive()) and hasattr(QApplication.activeModalWidget(), "reject"):
            QApplication.activeModalWidget().reject()
        if self._plan_gate is not None:
            # Wake the worker blocked on plan approval even if the
            # dialog itself could not be rejected; its answer is
            # stale once the worker stops waiting (gate.consumed).
            self._plan_gate.event.set()
        if self.tool_worker is not None:
            self.tool_worker.cancel()
        if self.worker and self.worker.kind == "chat":
            self.stop.setEnabled(False)
            self.worker.cancel()
        elif self._paused_tools and self._deferred_tools is None:
            # Paused between tool rounds with nothing running:
            # Stop is a user cancellation, settled immediately.
            self._paused_tools = False
            self._finish_task(partial=True, cancelled=True)
            self.finish_turn()
            self.pause.hide()
            self.stop.hide()
            self.stop.setEnabled(True)
            self.fail("cancelled")
            self.unlock()

    def result(self, names):
        self.installed_models = list(names)
        names = sorted(names, key=lambda name: core.known_non_chat(name))
        chat = [name for name in names if not core.known_non_chat(name)]
        self.hasLocalModels = bool(chat)
        self.updateSetupButton()
        self.updatePlaceholder()
        if not chat:
            self.setStatus(self.extra["no_model"], "warning")
        selected = self.model.currentText().strip()
        self.model.clear()
        self.model.addItems(names)
        if selected in chat:
            self.model.setCurrentIndex(names.index(selected))
        elif chat:
            self.model.setCurrentIndex(names.index(chat[0]))
        else:
            # Only embedding models (or none): never present one as
            # the chat model; fall back to the suggestion to pull.
            self.model.setCurrentText(self.suggest)

    def _plan_ready(self):
        tracker = self._visible_agent_plan()
        if tracker is None:
            return
        self.planProgress.setChecked(True)
        self.show_plan()
        done, total, title = tracker.progress()
        self.setStatus(
            f"{self.words['plan']} {done}/{total} · {title}", "busy")

    def chunk(self):
        if self.sender() == self.worker and not self.stream_timer.isActive():
            self.stream_timer.start()

    def _metrics_text(self, worker):
        return generation.format_metrics(
            worker.metrics.snapshot(time.monotonic()), self.words)

    def flush_stream(self):
        if self.worker is None:
            return
        # Drain thinking without rendering it: reasoning text must
        # never appear as (or inside) the assistant message.
        if self.worker.take_thinking():
            self._thinking_seen = True
        if text := self.worker.take_chunks():
            self.answer_chunks.append(text)
            self.chat.append_stream(text)
        if self.worker.kind == "chat":
            # Live, measured-only metrics beside the busy status.
            stage = (self.words["thinking"]
                     if getattr(self, "_thinking_seen", False)
                     and not self.answer_chunks else self.t["working"])
            metrics = self._metrics_text(self.worker)
            if metrics:
                self.setStatus(stage + " · " + metrics, "busy")

    def _verify_plan(self, warnings):
        """VERIFYING gate before a structured turn's final answer.

        The answer existing settles no-tool steps only; planned tool
        steps that never ran (including a model that called no tool
        at all) or an invalid plan make the turn partial, never
        COMPLETED.  Runs before the answer is appended so the
        timeline order is verify, then the terminal state.
        """
        engine = self.task_engine
        if not self._structured_plan or engine is None \
                or self.task_recorded:
            return
        tracker = self.agent_plan
        if tracker is not None:
            tracker.finish_synthesis()
            self.show_plan()
        try:
            if engine.state == "PAUSED":
                engine.resume()
            if engine.state == "WAITING_APPROVAL":
                engine.transition("RUNNING")
            if engine.state in ("PLANNING", "RUNNING"):
                engine.transition("VERIFYING")
        except task_engine.TaskError:
            pass
        if tracker is not None:
            engine.note("plan", "verify" + tracker.event_detail())
            complete = tracker.verify()[3]
        else:
            # No tracker on a structured turn means the plan was
            # invalid/unavailable/no-tools and execution degraded.
            engine.note("plan", "verify0of0")
            complete = False
        self._plan_partial = self._plan_invalid or not complete
        if self._plan_partial and not self._plan_invalid:
            warnings.append(self.words["plan_partial"])

    def done(self):
        worker = self.worker
        worker.deleteLater()
        warnings = []
        if worker.kind == "chat":
            # Keep this turn's measured metrics for the final status.
            self._last_metrics = self._metrics_text(worker)
        if (worker.kind == "chat" and isinstance(worker.data, dict)
                and worker.data.get("tools_unsupported")):
            warnings.append(self.words["tools_unsupported"])
        if worker.kind == "chat" and self._plan_warning \
                and not worker.calls:
            # Held across tool rounds: consuming it on a round that
            # returns into ToolWorker would drop the warning unseen.
            warnings.append(self._plan_warning)
            self._plan_warning = ""
        if worker.kind == "delete" and not self.error:
            core.forget_capabilities(worker.data)
            self.installed_models = [
                n for n in self.installed_models
                if core._model_key(n) != core._model_key(worker.data)]
            for i in reversed(range(self.model.count())):
                if core.model_tag(self.model.itemText(i)) == core.model_tag(worker.data):
                    self.model.removeItem(i)
            remaining = [self.model.itemText(i) for i in range(self.model.count())]
            chat = [n for n in remaining if not core.known_non_chat(n)]
            self.hasLocalModels = bool(chat)
            if chat:
                self.model.setCurrentIndex(remaining.index(chat[0]))
            elif remaining:
                # Only embedding models left: suggest a chat model
                # instead of presenting an embedding model as chat.
                self.model.setCurrentText(self.suggest)
                self.updatePlaceholder()
                self.updateSetupButton()
            else:
                self.model.setCurrentIndex(-1)
                self.model.clearEditText()
                self.updatePlaceholder()
                self.updateSetupButton()
        if worker.kind == "chat":
            self.stream_timer.stop()
            self.answer_chunks.append(worker.take_chunks())
            answer = "".join(self.answer_chunks)
            self.answer_chunks.clear()
            try:
                if worker.cancel_event.is_set() and not self.error:
                    self.fail("cancelled")
                if not self.error:
                    if worker.calls:
                        if "tools" not in worker.data or len(worker.calls) > 4:
                            raise ValueError("Unexpected tool calls")
                        if self.tool_rounds >= 4:
                            raise ValueError(self.words["tool_rounds"])
                        calls = [toolreg.parse_call(call) for call in worker.calls]
                        self._regen_snapshot = None
                        self.pending_answer = answer
                        self.pending_calls = [toolreg.history_call(n, args) for n, args in calls]
                        if self.task_engine is None:
                            self.task_engine = task_engine.TaskEngine()
                            self.task_started_at = time.time()
                            self.task_engine.transition("RUNNING")
                        # Tools make this a recorded task even if the
                        # turn began as plain chat.
                        self.task_recorded = False
                        if self.task_engine.state == "PLANNING":
                            # Plan invalid/unavailable degraded to
                            # direct execution; admit() needs RUNNING.
                            self.task_engine.transition("RUNNING")
                        self.tool_worker = ToolWorker(calls, worker.data["tools"], self.tool_rounds,
                                                      self.mcp_manager, self.computer,
                                                      engine=self.task_engine)
                        self.worker = None
                        self.tool_worker.needs.connect(self.approve_tool)
                        self.tool_worker.progress.connect(self._tool_progress)
                        self.tool_worker.finished.connect(self.tools_done)
                        self.setStatus(f"{self.t["role_tool"]} · {self.tool_rounds + 1}/4", "busy")
                        self.pause.setText(self.words["task_pause"])
                        self.pause.show()
                        self.stop.show()
                        self.tool_worker.start()
                        return
                    if not answer.strip():
                        raise ValueError("Empty response")
                    self._regen_snapshot = None
                    self._verify_plan(warnings)
                    self.messages.append(dict(role="assistant", content=answer))
                    if self._legacy_plan:
                        steps = skills.parse_plan(answer)
                        if steps:
                            self.states[self.index]["plan"] = steps
                            self.planProgress.setChecked(True)
                            self.show_plan()
                        else:
                            warnings.append(self.words["no_steps"])
            except (KeyError, TypeError, ValueError) as e:
                self.fail(str(e))
            if self.error:
                if self._regen_snapshot is not None \
                        and not answer.strip():
                    # Failed regeneration: restore the exact
                    # pre-branch conversation (question + old answer
                    # + branch tree) instead of popping the shared
                    # user question into an unpersisted draft.
                    messages, state = self._regen_snapshot
                    self._regen_snapshot = None
                    self.messages[:] = messages
                    self.states[self.index].clear()
                    self.states[self.index].update(state)
                elif answer.strip():
                    self.messages.append(
                        dict(
                            role="assistant",
                            content=answer.rstrip() + "\n\n" + self.extra["generation_interrupted"],
                        )
                    )
                elif (
                    self.messages
                    and self.messages[-1].get("role") == "tool"
                ):
                    self.messages.append(
                        dict(role="assistant", content=self.extra["generation_interrupted"])
                    )
                elif (
                    not self.closing
                    and not self.prompt.composing
                    and self.messages
                    and self.messages[-1].get("role") == "user"
                    and not self.prompt.toPlainText().strip()
                ):
                    # Put the question back in the draft so retrying
                    # does not duplicate it in the context.
                    restored = self.messages.pop()
                    self.prompt.setPlainText(restored["content"])
                    if restored.get("attachment"):
                        self.attachments.add(self.states[self.index]["id"])
                    self._retry_text = self.prompt.toPlainText().strip()
            self.render(preserve_scroll=True)
        if worker.kind == "chat":
            self.finish_turn()
            # A tool-using turn ends here (final answer, cancel or
            # error after tool rounds): close + record the task.
            # A rejected plan is a user cancellation (CANCELLED,
            # zero tools); an approval timeout is a failure.  A
            # verified-incomplete plan stays partial even with no
            # tool call behind it (see _finish_task).
            self._finish_task(
                ok=not self.error and not self._plan_outcome,
                partial=self._plan_partial or bool(
                    self.error and self.task_engine is not None
                    and self.task_engine.calls_made),
                cancelled=worker.cancel_event.is_set()
                or self._plan_outcome == "rejected")
            if self._plan_outcome:
                self.setStatus(
                    self.words["plan_rejected"
                               if self._plan_outcome == "rejected"
                               else "plan_timeout"], "warning")
            if self.mcp_manager.errors:
                warnings.append("MCP · " + ", ".join(self.mcp_manager.errors) + " · " + self.words["failed"])
            if getattr(self.mcp_manager, "warnings", None):
                warnings.append("MCP · " + "; ".join(
                    f"{name}: {text}" for name, text
                    in self.mcp_manager.warnings.items()))
        self.retryChat.setVisible(bool(self._retry_text))
        self.worker = None
        self.pause.hide()
        self.stop.hide()
        self.stop.setEnabled(True)
        self.unlock()
        saved = self.save() if worker.kind == "chat" else True
        if not self.error and saved and worker.kind == "chat" and self._save_busy():
            # Queued is not saved.  Defer the memory commit and the
            # success status until the writer lands; _save_finished
            # drops both if the write fails.
            self._pending_memory.append((
                copy.deepcopy(self.messages),
                self.states[self.index]["id"], warnings))
            self.setStatus(self.t["working"], "busy")
        elif not self.error and saved:
            if worker.kind == "chat":
                try:
                    self.memory.complete(self.messages, self.states[self.index]["id"])
                except (OSError, ValueError) as exc:
                    warnings.append(self.words["failed"] + " · " + str(exc))
            status = " · ".join(warnings) or self.t["ready"]
            if worker.kind == "chat" and self._last_metrics:
                status += " · " + self._last_metrics
            if worker.kind in ("refresh", "delete") \
                    and self.hasLocalModels is False and not warnings:
                # Verified: connected, but nothing to chat with yet.
                status = self.extra["no_model"]
                warnings.append(status)
            self.setStatus(status, "warning" if warnings else "success")
        if self.closing:
            self.closing = False
            self.close()

    def refresh(self):
        self.start("refresh", None)

    def pull(self):
        self.confirmPull(self.model.currentText().strip())

    def open_catalog(self):
        # The combo box holds the suggested/last-used name even when
        # nothing is installed; only verified installs may be marked
        # installed in the catalog.
        installed = list(self.installed_models)
        panel = ModelCatalogPanel(self, installed, self.stats)
        if panel.exec() and panel.chosen:
            if core._model_key(panel.chosen) in {
                core._model_key(name) for name in installed
            }:
                self.model.setCurrentText(panel.chosen)
            else:
                self.confirmPull(panel.chosen)

    def confirmPull(self, m):
        if core.cloud_model(m):
            self.setStatus(self.words["local_only"], "warning")
            return
        if m and self.confirm(self.t["download_model_confirm"] + "\n" + m):
            if not core.known_non_chat(m):
                self.model.setCurrentText(m)
            self.lastModel = m
            self.lock()
            self.setStatus(f"{m} · {self.t["working"]}", "busy")
            self.cancel.setEnabled(True)
            self.cancel.show()
            self.transfer.setRange(0, 0)
            self.transfer.show()
            self.services.download(m)

    def delete(self):
        m = self.model.currentText().strip()
        if m and self.confirm(self.t["delete_model_confirm"] + "\n" + m):
            self.start("delete", m)

    def finish_turn(self):
        self.emergency.stop()
        self.mcp_manager.close()
        self.turn_context = ""
        self.turn_specs = []
        self.memoryButton.setText(self.words["memory"] + (
            " · " + self.memory.vectors.mode if self.memory.semantic else ""))

    def approve_tool(self, text, preview):
        worker = self.tool_worker
        if worker is None or worker.cancel_event.is_set() or self.sender() != worker:
            return
        # Bind this dialog to the exact ask() that requested it.  If
        # the deadline passed while it was open, the worker consumed
        # the sequence and moved on; a late click must not approve
        # (or wake) a later, different tool call.
        seq = worker._pending_seq
        if seq is None:
            return
        try:
            tracker = self._visible_agent_plan()
            plan = ""
            if tracker is not None:
                done, total, title = tracker.progress()
                plan = f"  ·  {self.words['plan']} {done}/{total} · {title}"
            self.setStatus(f"{self.words['approve_tool']}  ·  {self.tool_rounds + 1}/4{plan}", "busy")
            prompt = self.words["approve_tool"] + "\n" + text
            timeout_ms = max(0, int(worker.engine.remaining() * 1000))
            paused = lambda: worker.engine.state == "PAUSED"
            timed_out = []
            if preview or len(prompt) > 480:
                result = approval_dialog(self, prompt, preview,
                                         timeout_ms=timeout_ms,
                                         paused=paused,
                                         timed_out=timed_out,
                                         expired=worker.engine.expired)
            else:
                result = self.confirm(
                    prompt, title=self.words["approve_tool"],
                    timeout_ms=timeout_ms, paused=paused,
                    timed_out=timed_out,
                    expired=worker.engine.expired)
            if worker._pending_seq == seq:
                worker.approved = result
                # Set before decision.set() in the finally below:
                # ask() reads the flag as soon as it wakes, and a
                # dialog-timer reject must classify as timeout,
                # never as the user refusing.
                worker.approval_timed_out = bool(timed_out)
        finally:
            if worker._pending_seq == seq:
                if not worker.cancel_event.is_set():
                    self.setStatus(f"{self.t["role_tool"]}  ·  {self.tool_rounds + 1}/4  ·  {self.t["working"]}", "busy")
                worker.decision.set()

    def _tool_progress(self, name, phase):
        """Live plan progress from real execution boundaries."""
        tracker = self._visible_agent_plan()
        if tracker is None:
            return
        if phase == "begin":
            tracker.begin(name)
        elif phase in ("ok", "fail"):
            tracker.complete(name, phase == "ok")
            if self.task_engine is not None:
                self.task_engine.note("plan_step", tracker.event_detail())
        self.show_plan()

    def tools_done(self):
        worker, self.tool_worker = self.tool_worker, None
        worker.deleteLater()
        tracker = self._visible_agent_plan()
        if tracker is not None:
            # Steps still active never finished (cancel/denial before
            # execution): back to pending, never shown as running.
            tracker.abandon()
            self.show_plan()
        for result in worker.results:
            result.pop("_status", None)
        self.pause.hide()
        self.stop.hide()
        failed = bool(worker.error) and not worker.cancel_event.is_set()
        # A worker error also leaves results shorter than calls;
        # that is a failure, not the user pressing Stop.
        user_cancelled = (self.closing or worker.cancel_event.is_set()
                          or (len(worker.results) != len(worker.calls)
                              and not failed))
        expired = (self.task_engine is not None
                   and self.task_engine.expired())
        paused = (self.task_engine is not None
                  and self.task_engine.state == "PAUSED"
                  and not expired)
        # Pause alone is not a stop: the continuation is held for
        # Resume (deadline frozen).  Expiry is a timeout failure,
        # distinct from the user pressing Stop.
        stopped = user_cancelled or expired or failed
        if stopped:
            if (failed or expired) and not user_cancelled:
                self._finish_task(ok=False, partial=bool(worker.results))
            else:
                self._finish_task(partial=bool(worker.results),
                                  cancelled=True)
        if worker.results:
            # Preserve what actually executed, even when cancelled
            # part-way: side effects already happened, so erasing the
            # record would falsify history.  Tool calls are truncated
            # to the executed prefix so call/result pairing stays
            # valid for the next request.
            self.messages.append(dict(
                role="assistant", content=self.pending_answer,
                tool_calls=self.pending_calls[:len(worker.results)]))
            self.messages.extend(worker.results)
            if stopped:
                self.messages.append(
                    dict(role="assistant", content=self.extra["generation_interrupted"]))
        elif stopped and self.pending_answer.strip():
            self.messages.append(dict(
                role="assistant",
                content=self.pending_answer.rstrip() + "\n\n" + self.extra["generation_interrupted"]))
        if not stopped:
            self.tool_rounds += 1
        self.pending_answer, self.pending_calls = "", []
        self.render(preserve_scroll=True)
        saved = self.save()
        if saved and self._queued_save_failed():
            saved = False  # async write already failed; not saved
        if stopped or (not saved and not self.readonly):
            if not stopped:
                self._finish_task(ok=False, partial=bool(worker.results))
            self._paused_tools = False
            self.finish_turn()
            self.stop.setEnabled(True)
            self.fail(worker.error if worker.error and not worker.cancel_event.is_set()
                      else "timeout" if expired and not user_cancelled
                      and (saved or self.readonly)
                      else "cancelled" if stopped and (saved or self.readonly)
                      else self.status.text())
            self.unlock()
            if self.closing:
                self.close()
            return
        if self._last_save_queued and self._save_busy():
            # Queued is not saved: defer the next tool round until
            # the record of this one lands.  _save_finished resumes
            # the loop, or finishes the turn honestly on failure.
            # Controls stay locked; Stop cancels the continuation.
            self._deferred_tools = bool(worker.results)
            self._paused_tools = paused
            if paused:
                self.pause.setText(self.words["task_resume"])
                self.pause.show()
            self.stop.show()
            self.stop.setEnabled(True)
            self.setStatus(self.words["saving_history"], "busy")
            return
        if paused:
            self._paused_tools = True
            self.pause.setText(self.words["task_resume"])
            self.pause.show()
            self.stop.show()
            self.stop.setEnabled(True)
            self.setStatus(self.words["task_paused"], "warning")
            return
        self.request(True)

    def request(self, tools):
        last_user = next(m for m in reversed(self.messages)
                         if m["role"] == "user")
        query = last_user["content"]
        query_untrusted = bool(last_user.get("attachment"))
        # Only the legacy checklist gets the numbered-steps prompt;
        # a structured plan is injected separately once approved.
        prefix = self.skills.prefix(self.skill.currentData(),
                                    self._legacy_plan)
        payload = dict(model=self.model.currentText().strip(), stream=True)
        approved_servers = []
        web_on = self.webToggle.isChecked()
        first = self.tool_rounds == 0
        if first:
            self.mcp_manager.errors = {}
            self.computer.begin()
            if tools and self.computer.enabled and sys.platform == "win32":
                from win_desktop import Windows
                try:
                    self.computer.platform = Windows(int(self.winId()))
                except (KeyError, AttributeError, OSError):
                    self.computer.platform = None
                    self._finish_task(ok=False, partial=True)
                    self.fail(self.words["desktop"] + " · " + self.words["failed"])
                    return
                self.emergency.start(50)
            if tools and self.mcpToggle.isChecked():
                reviewed, commands = self.mcp_manager.review()
                engine0 = self.task_engine
                if reviewed and (engine0 is None or not engine0.expired()) \
                        and approval_dialog(
                            self,
                            self.words["start_servers"] + "\n" + commands,
                            timeout_ms=(None if engine0 is None else
                                        max(0, int(engine0.remaining()
                                                   * 1000))),
                            expired=(engine0.expired
                                     if engine0 is not None else None)):
                    # A late approval past the deadline starts nothing.
                    if engine0 is None or not engine0.expired():
                        approved_servers = reviewed

        engine = self.task_engine
        cancel_event = threading.Event()

        def check_deadline():
            # User cancel wins classification; expiry is a timeout.
            if cancel_event.is_set():
                raise core.StreamCancelled
            if engine is not None and engine.expired():
                raise TimeoutError("Ollama response timed out")

        def prepare(cancel):
            nonlocal cancel_event
            cancel_event = cancel
            # Only the worker performs network I/O. Controls remain locked until completion.
            # Capability gate first, before memory/MCP side effects: a
            # model whose /api/show capabilities lack "completion"
            # (embedding-only, insert-only) cannot chat, whatever its
            # name suggests.  Unknown capabilities (older Ollama) pass.
            # The precheck shares the turn budget: it is capped by
            # the remaining deadline, not a fresh 5s+5s of its own.
            check_deadline()
            budget = (min(5.0, engine.remaining())
                      if engine is not None else 5.0)
            caps = model_client.select_client().capabilities(
                payload["model"], timeout=budget)
            check_deadline()
            if caps is not None and "completion" not in caps:
                raise core.LocalModelError(
                    "Choose an installed local chat model.")
            if first:
                self.turn_context = self.memory.context(
                    query,
                    lambda: cancel.is_set()
                    or (engine is not None and engine.expired()),
                    deadline_provider=(engine.remaining
                                       if engine is not None else None))
                check_deadline()
                if tools:
                    specs = self.mcp_manager.refresh(
                        approved_servers, cancel,
                        deadline_provider=(engine.remaining
                                           if engine is not None else None))
                    self.turn_specs = toolreg.specs(web_on, specs, self.computer.enabled)
                    check_deadline()
            check_deadline()
            if tools:
                if caps is not None and "tools" not in caps:
                    # e.g. qwen2.5vl vision models: Ollama 400s on tools.
                    # Answer as plain chat and warn, never fail the turn.
                    payload["tools_unsupported"] = True
                    if first and self._structured_plan:
                        # Planning was requested but this model can
                        # offer no tools to plan with: record it as
                        # plan_invalid/no_tools instead of silently
                        # dropping the plan loop.
                        self._note_plan_invalid("no_tools")
                else:
                    payload["tools"] = self.turn_specs
                    if first and self._structured_plan:
                        # Structured plan + user approval happen
                        # before the execution request is built, so
                        # the approved plan can be injected into it.
                        # Plan off / legacy: no structured plan, no
                        # plan_invalid timeline event.
                        self._make_agent_plan(payload["model"], query,
                                              cancel, query_untrusted)
                        if self._plan_invalid:
                            # A failed structured plan must not fall
                            # through to unplanned tool approvals
                            # (round-4: not_json degrade still asked
                            # to approve tools).  Answer as plain
                            # chat this turn; warning already shown.
                            payload.pop("tools", None)
            check_deadline()
            effective = "\n\n".join(
                part for part in (prefix, self._plan_prompt) if part)
            payload["messages"] = core.trim_messages(
                toolreg.chat_messages(self.messages, effective,
                                      self.turn_context))

        if self.computer.stop.is_set():
            self._finish_task(partial=True, cancelled=True)
            self.finish_turn()
            self.fail("cancelled")
            return
        if not self.closing:
            self.chat.append_stream(self.t["role_assistant"] + "\n")
            self.start("chat", payload, prepare)
            stage = self.words["plan"] if self.planning else self.t["role_assistant"]
            if core.trim_overflow(self.messages):
                stage += "  ·  " + self.words["trim_overflow"]
            self.setStatus(stage + "  ·  " + self.t["working"], "busy")

    def _note_plan_invalid(self, reason):
        """Record a degraded plan directly on the engine timeline."""
        self._plan_invalid = True
        self._plan_warning = self.words["plan_invalid"]
        if self.task_engine is not None:
            self.task_engine.note("plan_invalid", reason)

    def _approve_plan(self, gate):
        """UI side of the plan gate: show the plan, decide, wake.

        Runs on the UI thread (queued signal from the worker).  The
        dialog auto-rejects at the task deadline, pause-aware, like
        tool approval; a decision that lands after the worker
        stopped waiting is stale and discarded.
        """
        if gate is not self._plan_gate or gate.consumed:
            return
        worker = self.worker
        engine = self.task_engine
        if worker is None or worker.cancel_event.is_set() \
                or self.closing:
            gate.event.set()
            return
        if engine is not None and engine.state == "PLANNING":
            try:
                engine.transition("WAITING_APPROVAL")
            except task_engine.TaskError:
                pass
        self.planProgress.setChecked(True)
        self.show_plan()
        self.setStatus(self.words["plan"] + "  ·  "
                       + self.t["working"], "busy")
        timed_out = []
        result = False
        try:
            result = approval_dialog(
                self, gate.text, title=self.words["plan"],
                timeout_ms=(max(0, int(engine.remaining() * 1000))
                            if engine is not None else None),
                paused=(lambda: engine.state == "PAUSED")
                if engine is not None else None,
                timed_out=timed_out,
                expired=engine.expired if engine is not None else None)
        finally:
            with gate.lock:
                if not gate.consumed:
                    gate.approved = bool(result)
                    gate.timed_out = bool(timed_out)
            gate.event.set()

    def _await_plan_approval(self, tracker, cancel):
        """Worker side of the plan gate: block until UI decides.

        Polls instead of waiting forever so cancel, window close
        and the task deadline (engine.remaining, pause-aware via
        engine.expired) all wake the worker.  Rejection/timeout
        raise StreamCancelled with _plan_outcome set, so done()
        records CANCELLED/FAILED and no tool ever runs.
        """
        engine = self.task_engine
        lines = [self.words["approve_plan"], ""]
        for number, step in enumerate(tracker.steps, 1):
            suffix = " · " + step["tool"] if step["tool"] else ""
            lines.append(f"{number}. {step['title']}{suffix}")
        gate = _PlanGate("\n".join(lines))
        self._plan_gate = gate
        worker = self.worker
        if worker is None or not hasattr(worker, "plan_needs"):
            # No UI channel to ask on: fail closed, never execute
            # an unapproved plan.
            self._plan_gate = None
            self._plan_outcome = "rejected"
            if engine is not None:
                engine.note("approval", "plan_denied")
            raise core.StreamCancelled
        if engine is not None and engine.expired():
            self._plan_gate = None
            self._plan_outcome = "timeout"
            engine.note("approval", "plan_timeout")
            raise core.StreamCancelled
        worker.plan_needs.emit(gate)
        while not gate.event.wait(0.05):
            if cancel.is_set() or self.closing:
                break
            if engine is not None and engine.expired():
                with gate.lock:
                    if not gate.consumed:
                        gate.timed_out = True
                break
        with gate.lock:
            gate.consumed = True
            approved = gate.approved and gate.event.is_set()
            timed_out = gate.timed_out
        if self._plan_gate is gate:
            self._plan_gate = None
        if cancel.is_set() or self.closing:
            raise core.StreamCancelled
        if timed_out or (engine is not None and engine.expired()):
            # An approval landing after the deadline is stale, like
            # tool approval: it must never start execution.
            self._plan_outcome = "timeout"
            if engine is not None:
                engine.note("approval", "plan_timeout")
            raise core.StreamCancelled
        if not approved:
            self._plan_outcome = "rejected"
            if engine is not None:
                engine.note("approval", "plan_denied")
            raise core.StreamCancelled
        if engine is not None:
            engine.note("approval", "plan_approved")
            if engine.state in ("PLANNING", "WAITING_APPROVAL"):
                try:
                    engine.transition("RUNNING")
                except task_engine.TaskError:
                    pass

    def _make_agent_plan(self, model, query, cancel, untrusted=False):
        """Structured plan + approval before any tool execution.

        Runs on the worker thread against the user's selected local
        model only.  An invalid/unavailable plan degrades to direct
        execution (reason recorded on the engine timeline, warning
        shown, turn ends partial); a valid plan blocks on user
        approval and, once approved, is injected into the execution
        request as framed untrusted checklist text.
        """
        allowed = toolreg.registry(self.turn_specs, self.mcp_manager)
        if not allowed:
            self._note_plan_invalid("no_tools")
            return
        # Attachment/knowledge text keeps its untrusted-data framing
        # in the planning call too, exactly as in the real request;
        # it must not arrive as a first-party instruction.
        plan_query = toolreg.data_block("file draft", query[:2000]) \
            if untrusted else query[:2000]
        engine = self.task_engine
        remaining = engine.remaining() if engine is not None else None
        if remaining is not None and remaining <= 0:
            self._plan_outcome = "timeout"
            engine.note("approval", "plan_timeout")
            raise core.StreamCancelled
        try:
            text = model_client.select_client().chat_once(
                model,
                [{"role": "system",
                  "content": agent_plan.plan_prompt(allowed)},
                 {"role": "user", "content": plan_query}],
                timeout=(2, 20),
                options={"temperature": 0, "num_predict": 320},
                # Total budget incl. local-model verification and
                # a trickling body, capped by the task remainder.
                deadline=(20 if remaining is None
                          else max(0.1, min(20, remaining))))
            if cancel.is_set():
                raise core.StreamCancelled
            if engine is not None and engine.expired():
                self._plan_outcome = "timeout"
                engine.note("approval", "plan_timeout")
                raise core.StreamCancelled
            try:
                steps = agent_plan.parse_plan(text, allowed)
            except agent_plan.PlanError:
                # Small local models often wrap the plan in prose
                # first try (2 of 3 round-4 plans failed).  One
                # repair retry with the failure named, same budget.
                if cancel.is_set():
                    raise core.StreamCancelled
                remaining = (engine.remaining()
                             if engine is not None else None)
                if remaining is not None and remaining <= 0:
                    self._plan_outcome = "timeout"
                    engine.note("approval", "plan_timeout")
                    raise core.StreamCancelled
                text = model_client.select_client().chat_once(
                    model,
                    [{"role": "system",
                      "content": agent_plan.plan_prompt(allowed)},
                     {"role": "user", "content": plan_query},
                     {"role": "assistant", "content": text[:2000]},
                     {"role": "user", "content":
                      "That was not valid plan JSON. Reply with ONLY "
                      "the JSON object, no prose, no code fence."}],
                    timeout=(2, 20),
                    options={"temperature": 0, "num_predict": 320},
                    deadline=(20 if remaining is None
                              else max(0.1, min(20, remaining))))
                if cancel.is_set():
                    raise core.StreamCancelled
                steps = agent_plan.parse_plan(text, allowed)
        except core.StreamCancelled:
            raise
        except agent_plan.PlanError as exc:
            if engine is not None and engine.expired() and not cancel.is_set():
                self._plan_outcome = "timeout"
                engine.note("approval", "plan_timeout")
                raise core.StreamCancelled
            self._note_plan_invalid(exc.reason)
            return
        except Exception:
            if cancel.is_set():
                raise core.StreamCancelled
            if engine is not None and engine.expired():
                self._plan_outcome = "timeout"
                engine.note("approval", "plan_timeout")
                raise core.StreamCancelled
            self._note_plan_invalid("unavailable")
            return
        tracker = agent_plan.PlanTracker(
            steps, chat_id=self.states[self.index]["id"])
        self.agent_plan = tracker
        if self.task_engine is not None:
            self.task_engine.note("plan", tracker.event_detail())
        worker = self.worker
        if worker is not None and hasattr(worker, "plan_ready"):
            worker.plan_ready.emit()
        self._await_plan_approval(tracker, cancel)
        self._plan_prompt = agent_plan.execution_prompt(steps)

    def insert_attachment(self, text, truncated=False):
        self.prompt.appendPlainText(text)
        self.attachments.add(self.states[self.index]["id"])
        self.setStatus(self.words["attachment_truncated"] if truncated else self.t["file_draft_notice"],
                       "warning")

    def send(self):
        s = self.prompt.toPlainText().strip()
        if not self.canSend(s):
            if s and not self.model.currentText().strip():
                self.setStatus(self.t["choose_model"], "warning")
            return
        source = self.states[self.index]["id"]
        attached = source in self.attachments
        if memory.explicit(s) and not attached:
            if not self.memory.enabled:
                self.setStatus(self.words["disabled"], "warning")
                return
            text, kind = memory.extract(s)[0]
            if not self.save(sync=True):
                return
            try:
                self.memory.remember(text, self.states[self.index]["id"], kind, ["explicit"])
            except (OSError, ValueError) as exc:
                self.setStatus(self.words["failed"] + " · " + str(exc), "error")
                return
            self.prompt.clear()
            self.setStatus(self.words["remembered"], "success")
            return
        if core.cloud_model(self.model.currentText()):
            self.setStatus(self.words["local_only"], "warning")
            return
        if core.known_non_chat(self.model.currentText()):
            self.setStatus(self.words["local_model"], "warning")
            return
        self._maybe_route(s, attached)
        try:
            self.memory.set_model(self.model.currentText().strip())
        except (OSError, ValueError):
            pass
        self.planning = self.planToggle.isChecked() or skills.wants_plan(s)
        message = dict(role="user", content=s)
        if attached:
            message["attachment"] = True
        if not self.memory.enabled or attached:
            message["no_memory"] = True
        self.messages.append(message)
        saved = self.save()
        if saved and self._queued_save_failed():
            saved = False  # async write already failed; not sent
        if not saved and not self.readonly:
            self.messages.pop()
            self.render()
            return
        if self._last_save_queued and self._save_busy():
            # Generation proceeds (memory/success stay deferred),
            # but a failed write rolls the draft back instead of
            # presenting an unsaved message as sent.
            self._unsaved_send = (message, s, source, attached)
        self.attachments.discard(source)
        self.prompt.clear()
        self.render()
        self._begin_turn(s)

    def file(self):
        p, _ = QFileDialog.getOpenFileName(
            self, self.t["choose_text_file"], options=QFileDialog.Option.DontResolveSymlinks
        )
        if p:
            try:
                text, truncated = core.read_file_excerpt(p)
                self.insert_attachment(
                    "[" + pathlib.Path(p).name + "]\n" + text, truncated)
            except (ValueError, OSError) as e:
                self.fail(str(e))

    def calc(self):
        s, ok = QInputDialog.getText(self, self.buttons[4].text(), self.t["expression"])
        if ok:
            try:
                self.prompt.appendPlainText(f"{s} = {core.calculate(s)}")
            except (ValueError, SyntaxError, ArithmeticError, RecursionError) as e:
                self.fail(str(e))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(
                url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls()
                 if url.isLocalFile()][:3]
        for path in paths:
            try:
                text, truncated = core.read_file_excerpt(path)
                self.insert_attachment(
                    "[" + pathlib.Path(path).name + "]\n" + text, truncated)
            except (ValueError, OSError) as e:
                self.fail(str(e))
        if paths:
            event.acceptProposedAction()
            self.prompt.setFocus()

    def _adopt_compare_worker(self, worker):
        """Keep a detached compare thread referenced until finished.

        A set (removed by identity) so overlapping detached workers
        cannot overwrite or clear each other's reference, and
        closeEvent can wait for every one of them."""
        self._compare_workers.add(worker)

        def _done(worker=worker):
            self._compare_workers.discard(worker)
            worker.deleteLater()
            if self.closing:
                self.close()

        worker.finished.connect(_done)

    def closeEvent(self, e):
        self.closing = True
        self.stopGeneration()
        self.pulse.stop()
        self.setup_timer.stop()
        self.services.stop()
        if self.bootstrap_worker is not None:
            self.bootstrap_worker.cancel()
            self.setStatus(self.extra["cancelling"], "warning")
        if self.worker is not None:
            self.worker.cancel()
            self.setStatus(self.t["wait_operation"], "warning")
        if self.tool_worker is not None:
            self.tool_worker.cancel()
        if self.update_worker is not None:
            self.update_worker.cancel()
        for worker in list(self._compare_workers):
            worker.cancel()
        if self._save_error and not self._save_busy() and not self.readonly:
            # The last write failed and nothing is queued: retry once
            # before closing, and stay open if it still cannot land
            # instead of silently discarding unsaved history.
            if not self.save(sync=True):
                self.closing = False
                e.ignore()
                return
        if (self.bootstrap_worker is not None or self.worker is not None
                or self.tool_worker is not None
                or self.update_worker is not None
                or any(w.isRunning() for w in self._compare_workers)
                or self._save_busy()):
            # Defer until the named thread finishes; its finished
            # handler retries close().  Accepting here would destroy
            # a running QThread (abnormal exit) or lose queued history.
            e.ignore()
        else:
            # Settle any task still open (deferred tool round,
            # planning, between rounds): executed tools must leave
            # a history record.  Idempotent when already recorded.
            self._finish_task(partial=True, cancelled=True)
            self.mcp_manager.close()
            self.started = False
            e.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("LocalAgent Desktop")
    app.setApplicationVersion(__version__)
    if "--smoke" in sys.argv:
        import tempfile
        smoke_profile = tempfile.TemporaryDirectory(prefix="localagent-smoke-")
        STORE = pathlib.Path(smoke_profile.name) / "chat.json"
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    lock = QLockFile(str(STORE.parent / "app.lock"))
    if "--smoke" not in sys.argv and not lock.tryLock(100):
        if lock.error() != QLockFile.LockFailedError:
            QMessageBox.critical(
                None, "LocalAgent Desktop",
                "Cannot lock the profile. Check folder permissions.\n"
                "无法锁定用户数据，请检查文件夹权限。\n"
                "プロファイルをロックできません。フォルダーの権限を確認してください。"
            )
            sys.exit(1)
        QMessageBox.information(
            None,
            "LocalAgent Desktop",
            "LocalAgent Desktop is already running.\n"
            "应用已在运行，请勿重复打开。\n"
            "すでに起動しています。",
        )
        sys.exit(0)
    if lock.isLocked():
        app.aboutToQuit.connect(lock.unlock)
    w = Window()
    w.show()
    if "--smoke" in sys.argv:
        w.chat.setHtml(
            transcript(
                [{"role": "assistant", "content": "```python\nreturn 42\n```"}],
                {"assistant": "Assistant"},
            )
        )
        if "return 42" not in w.chat.toPlainText():
            sys.exit(1)
        QTimer.singleShot(400, app.quit)
    sys.exit(app.exec())
