import os, sys, json, pathlib, requests, threading, math
from PySide6.QtCore import QThread, Signal, QLockFile
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QLabel,
    QFileDialog,
    QMessageBox,
    QInputDialog,
)
import bootstrap, core

STORE = pathlib.Path.home() / ".localagent-desktop" / "chat.json"
LANG = {
    "中文": [
        "刷新模型",
        "下载模型",
        "删除模型",
        "发送",
        "读取文件",
        "计算",
        "清空聊天",
    ],
    "English": [
        "Refresh",
        "Pull model",
        "Delete model",
        "Send",
        "Read file",
        "Calculate",
        "Clear chat",
    ],
    "日本語": [
        "更新",
        "モデル取得",
        "モデル削除",
        "送信",
        "ファイル読込",
        "計算",
        "履歴消去",
    ],
}


class Worker(QThread):
    chunk = Signal(str)
    failed = Signal(str)
    result = Signal(str)

    def __init__(self, kind, data):
        super().__init__()
        self.kind = kind
        self.data = data
        self.calls = []
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            if self.kind == "chat":
                for x in core.stream("/api/chat", self.data, cancel=self.cancel_event):
                    self.calls.extend(x.get("message", {}).get("tool_calls") or [])
                    self.chunk.emit(x.get("message", {}).get("content", ""))
            elif self.kind == "delete":
                with core.local_request(
                    "DELETE", "/api/delete", json={"model": self.data}, timeout=30
                ):
                    pass
            elif self.kind == "refresh":
                self.result.emit(json.dumps(core.models()))
        except core.StreamCancelled:
            self.failed.emit("cancelled")
        except requests.ConnectionError:
            self.failed.emit("offline")
        except Exception as e:
            self.failed.emit(str(e))


class BootstrapWorker(QThread):
    """First-run setup: check, wait for the user's confirmation, then
    provision Ollama + the default model (see bootstrap.py)."""

    progress = Signal(str, int, str)
    needs = Signal(str)
    done_setup = Signal(bool, str, str)

    def __init__(self):
        super().__init__()
        self.cancel_event = threading.Event()
        self.decision = threading.Event()
        self.approved = False

    def approve(self, value):
        self.approved = value
        self.decision.set()

    def cancel(self):
        self.cancel_event.set()
        self.decision.set()

    def run(self):
        try:
            if not bootstrap.needs_setup():
                models = bootstrap.installed_models()
                model = (
                    bootstrap.DEFAULT_MODEL
                    if bootstrap.DEFAULT_MODEL in models
                    else models[0]
                )
                self.done_setup.emit(True, "", model)
                return
            self.needs.emit("setup")
            self.decision.wait()
            if self.cancel_event.is_set():
                self.done_setup.emit(False, "cancelled", "")
                return
            if not self.approved:
                self.done_setup.emit(False, "declined", "")
                return
            model = bootstrap.ensure_ready(
                progress=lambda stage, percent, detail="": self.progress.emit(
                    stage, percent, detail
                ),
                cancel=self.cancel_event,
            )
            self.done_setup.emit(True, "", model)
        except (bootstrap.BootstrapCancelled, core.StreamCancelled):
            self.done_setup.emit(False, "cancelled", "")
        except Exception as e:
            self.done_setup.emit(False, str(e), "")


from PySide6.QtWidgets import QCheckBox, QListWidget, QListWidgetItem, QSplitter
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShortcut, QTextCursor
from ui import STYLE, WORDS, EXTRA, SETUP
from services import Services
from rendering import Conversation, transcript
from PySide6.QtWidgets import QProgressBar
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LocalAgent Desktop")
        self.resize(1120, 760)
        self.setStyleSheet(STYLE)
        self.worker = None
        self.bootstrap_worker = None
        self._bootstrap_locked = False
        self._retry_text = ""
        self.readonly = False
        try:
            self.chats = core.load(STORE)
        except (ValueError, OSError):
            self.chats = [[]]
            self.readonly = True
        self.drafts = [""] * len(self.chats)
        self.index = 0
        self.messages = self.chats[0]
        root = QWidget()
        self.setCentralWidget(root)
        body = QHBoxLayout(root)
        body.setContentsMargins(20, 20, 20, 20)
        body.setSpacing(16)
        self.splitter = QSplitter(Qt.Horizontal)
        body.addWidget(self.splitter)
        self.sidebar = QWidget()
        self.sidebar.setMinimumWidth(180)
        self.sidebar.setMaximumWidth(320)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(8)
        self.splitter.addWidget(self.sidebar)
        self._sidebar_hidden = False
        brand = QLabel("LocalAgent")
        brand.setObjectName("brand")
        side.addWidget(brand)
        self.lang = QComboBox()
        self.lang.addItems(LANG)
        side.addWidget(self.lang)
        self.new = QPushButton()
        side.addWidget(self.new)
        self.new.clicked.connect(self.create)
        self.historyLabel = QLabel()
        self.historyLabel.setObjectName("sectionTitle")
        side.addWidget(self.historyLabel)
        self.history = QListWidget()
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setTextElideMode(Qt.ElideRight)
        side.addWidget(self.history, 1)
        self.history.currentRowChanged.connect(self.select)
        self.remove = QPushButton()
        self.remove.setProperty("danger", True)
        side.addWidget(self.remove)
        side.addSpacing(12)
        self.remove.clicked.connect(self.clear)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.splitter.addWidget(content)
        self.splitter.setSizes([220, 860])
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(1, False)
        self.splitter.splitterMoved.connect(lambda *_: self.resizePrompt())
        self.services = Services(self)
        self.connected = None
        self.started = False
        self.services.sampled.connect(self.metrics)
        self.services.online.connect(self.connection)
        self.services.progress.connect(self.progress)
        self.services.finished.connect(self.downloaded)
        self.connectionLabel = QLabel()
        side.addWidget(self.connectionLabel)
        self.install = QPushButton()
        self.install.clicked.connect(self.guide)
        side.addWidget(self.install)
        self.check = QPushButton()
        self.check.clicked.connect(self.services.probe)
        side.addWidget(self.check)
        self.stats = core.hardware(False)
        self.suggest = core.recommend(self.stats)
        self.hasLocalModels = None
        bar = QHBoxLayout()
        bar.setSpacing(8)
        layout.addLayout(bar)
        self.toggleSidebar = QPushButton("☰")
        self.toggleSidebar.setFixedWidth(40)
        self.toggleSidebar.clicked.connect(self.toggle_sidebar)
        bar.addWidget(self.toggleSidebar)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItem(self.suggest)
        bar.addWidget(self.model, 1)
        self.buttons = []
        for fn in (self.refresh, self.pull, self.delete):
            self.add_button(bar, fn)
        self.buttons[2].setProperty("danger", True)
        row = QHBoxLayout()
        row.setSpacing(8)
        layout.addLayout(row)
        self.cards = []
        for _ in range(4):
            card = QLabel()
            card.setObjectName("metric")
            card.setAlignment(Qt.AlignCenter)
            row.addWidget(card)
            self.cards.append(card)
        self.info = QPushButton()
        self.info.setObjectName("suggest")
        self.info.clicked.connect(lambda: self.model.setCurrentText(self.suggest))
        row.addWidget(self.info, 1)
        self.transfer = QProgressBar()
        self.cancel = QPushButton()
        self.retry = QPushButton()
        self.cancel.clicked.connect(self.cancelDownload)
        self.retry.clicked.connect(self.retryDownload)
        row = QHBoxLayout()
        row.setSpacing(8)
        layout.addLayout(row)
        for widget in (self.transfer, self.cancel, self.retry):
            row.addWidget(widget)
            widget.hide()
        self.chat = Conversation()
        self.chat.setReadOnly(True)
        layout.addWidget(self.chat, 1)
        self.prompt = QPlainTextEdit()
        layout.addWidget(self.prompt)
        self.prompt.textChanged.connect(self.resizePrompt)
        self.prompt.textChanged.connect(self.updateSendState)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        layout.addLayout(bar)
        self.agent = QCheckBox()
        bar.addWidget(self.agent)
        bar.addStretch()
        for fn in (self.file, self.calc, self.send):
            self.add_button(bar, fn)
        self.buttons[-1].setObjectName("primary")
        self.sendButton = self.buttons[-1]
        self.retryChat = QPushButton()
        self.retryChat.clicked.connect(self.send)
        self.retryChat.hide()
        bar.addWidget(self.retryChat)
        self.stop = QPushButton()
        self.stop.clicked.connect(self.stopGeneration)
        self.stop.hide()
        bar.addWidget(self.stop)
        self.shortcuts = []
        for key, action in [
            ("Ctrl+Return", self.sendButton.click),
            ("Ctrl+Enter", self.sendButton.click),
            ("Ctrl+N", self.new.click),
            ("Ctrl+L", self.prompt.setFocus),
            ("Ctrl+R", self.buttons[0].click),
            ("Ctrl+O", self.buttons[3].click),
        ]:
            shortcut = QShortcut(key, self)
            shortcut.activated.connect(action)
            self.shortcuts.append(shortcut)
        self.model.currentTextChanged.connect(self.updateSendState)
        self.status = QLabel()
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.lang.currentTextChanged.connect(self.translate)
        self.translate(self.lang.currentText())

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:
            self.started = True
            self.services.start()
            if "--smoke" not in sys.argv and not os.environ.get(
                "LOCALAGENT_NO_BOOTSTRAP"
            ):
                QTimer.singleShot(800, self.maybe_bootstrap)

    def setup_marker(self):
        return STORE.parent / "setup.json"

    def maybe_bootstrap(self, force=False):
        if self.bootstrap_worker is not None or self.worker is not None:
            return
        if self.services.pull is not None:
            return
        if not force:
            marker = bootstrap.load_marker(self.setup_marker())
            if marker.get("setup_done") or marker.get("setup_declined"):
                return
        worker = BootstrapWorker()
        self.bootstrap_worker = worker
        worker.needs.connect(self.bootstrap_needs)
        worker.progress.connect(self.bootstrap_progress)
        worker.done_setup.connect(self.bootstrap_finished)
        worker.start()

    def bootstrap_needs(self, _reason):
        worker = self.bootstrap_worker
        if worker is None:
            return
        if self.worker is not None or self.services.pull is not None:
            worker.approve(False)
            self._bootstrap_busy = True
            return
        if not self.confirm(self.setup[0]):
            worker.approve(False)
            return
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
        index = {
            "check": 1,
            "download_installer": 2,
            "verify": 3,
            "install": 4,
            "start": 5,
            "pull": 6,
            "done": 7,
        }.get(stage, 1)
        text = self.setup[index]
        if stage == "pull":
            text += " " + bootstrap.DEFAULT_MODEL
            if detail:
                text += " · " + detail
        self.setStatus(text, "busy")
        self.transfer.setRange(0, 100 if percent >= 0 else 0)
        if percent >= 0:
            self.transfer.setFormat("%p%")
            self.transfer.setValue(percent)

    def bootstrap_finished(self, ok, error, model):
        self.bootstrap_worker = None
        busy = getattr(self, "_bootstrap_busy", False)
        self._bootstrap_busy = False
        locked = self._bootstrap_locked
        if locked:
            self._bootstrap_locked = False
            self.cancel.setEnabled(True)
            self.cancel.hide()
            self.transfer.hide()
            self.install.setEnabled(True)
            self.check.setEnabled(True)
            self.unlock()
        if busy:
            pass  # another operation was running; ask again next launch
        elif ok:
            bootstrap.save_marker(
                self.setup_marker(), setup_done=True, setup_declined=False
            )
            self.hasLocalModels = True
            self.updatePlaceholder()
            if model:
                if self.model.findText(model) < 0:
                    self.model.addItem(model)
                self.model.setCurrentText(model)
            if locked:
                self.setStatus(self.setup[7], "success")
                self.services.probe()
                if not getattr(self, "closing", False):
                    self.refresh()
        elif error in ("declined", "cancelled"):
            # Honour the prompt's promise not to ask again automatically;
            # the setup-guide button can still retry on demand.
            bootstrap.save_marker(self.setup_marker(), setup_declined=True)
            if error == "cancelled":
                self.setStatus(self.setup[9], "warning")
        else:
            bootstrap.save_marker(self.setup_marker(), setup_declined=True)
            self.setStatus(self.setup[8] + " · " + error, "error")
            self.services.probe()
        if getattr(self, "closing", False):
            self.closing = False
            self.close()

    def setStatus(self, text, level="normal"):
        self.status.setText(text)
        self.status.setProperty("level", level)
        style = self.status.style()
        style.unpolish(self.status)
        style.polish(self.status)

    def updateSendState(self):
        if getattr(self, "_retry_text", "") and (
            self.prompt.toPlainText().strip() != self._retry_text
        ):
            self._retry_text = ""
            self.retryChat.hide()
        ready = (
            bool(self.prompt.toPlainText().strip())
            and bool(self.model.currentText().strip())
            and self.worker is None
            and self.services.pull is None
            and self.bootstrap_worker is None
        )
        self.sendButton.setEnabled(ready)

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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() < 900:
            self.sidebar.hide()
        elif not self._sidebar_hidden:
            self.sidebar.show()
        self.resizePrompt()

    def updatePlaceholder(self):
        if self.connected is None:
            text = self.extra[19]
        elif not self.connected:
            text = self.extra[20]
        elif self.hasLocalModels is False:
            text = self.extra[21]
        else:
            text = self.extra[22]
        self.chat.setPlaceholderText(text)

    def cancelDownload(self):
        self.cancel.setEnabled(False)
        self.setStatus(self.extra[23], "warning")
        if self.bootstrap_worker is not None:
            self.bootstrap_worker.cancel()
        else:
            self.services.cancel()

    def guide(self):
        # Retry the integrated setup on demand; on platforms without
        # automatic installation it reports why and the user can still
        # install manually from ollama.com/download.
        if sys.platform == "win32":
            self.maybe_bootstrap(force=True)
        elif self.confirm(self.extra[9]):
            QDesktopServices.openUrl(QUrl("https://ollama.com/download"))

    def connection(self, online):
        self.connected = online
        self.connectionLabel.setText(
            "●  Ollama  ·  " + self.extra[0 if online is None else 1 if online else 2]
        )
        self.connectionLabel.setObjectName("connected" if online else "offline")
        style = self.connectionLabel.style()
        style.unpolish(self.connectionLabel)
        style.polish(self.connectionLabel)
        self.install.setVisible(online is False)
        self.check.setVisible(online is False)
        if hasattr(self, "extra"):
            self.updatePlaceholder()

    def metrics(self, h):
        self.stats = h
        self.suggest = core.recommend(h)
        low = h["available"] < 2 and (h["free_vram"] or 0) < 2
        self.info.setText(
            self.extra[12] if low else self.t[2] + "   ·   " + self.suggest + "   ↗"
        )
        self.info.setEnabled(not low and not self.worker and self.services.pull is None)
        gpu = h["gpu_percent"]
        free = h["free_vram"]
        values = [
            f"CPU  {h['cpu_percent']:.0f}%",
            f"RAM  {h['ram_percent']:.0f}%",
            "GPU  " + ("—" if gpu is None else f"{gpu}%"),
            "VRAM  "
            + (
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
            self.transfer.setFormat(self.extra[10] + "  %p%")
            self.transfer.setValue(percent)

    def retryDownload(self):
        self.confirmPull(self.lastModel)

    def downloaded(self, error, cancelled):
        self.cancel.setEnabled(True)
        self.cancel.hide()
        self.transfer.hide()
        self.retry.setVisible(bool(error or cancelled))
        self.setStatus(
            error or self.extra[7 if cancelled else 8],
            "error" if error else "warning" if cancelled else "success",
        )
        self.unlock()
        if not error and not cancelled:
            self.hasLocalModels = True
            self.updatePlaceholder()
            if self.model.findText(self.lastModel) < 0:
                self.model.addItem(self.lastModel)
            self.model.setCurrentText(self.lastModel)
        self.services.probe()

    def add_button(self, bar, fn):
        b = QPushButton()
        b.clicked.connect(fn)
        bar.addWidget(b)
        self.buttons.append(b)

    def translate(self, l):
        self.t = WORDS[l].split("|")
        t = self.t
        for b, i in zip(self.buttons, [0, 1, 2, 4, 5, 3]):
            b.setText(LANG[l][i])
        self.new.setText("+  " + t[0])
        self.remove.setText(t[1])
        self.extra = EXTRA[l].split("|")
        self.setup = SETUP[l].split("|")
        self.install.setText(self.extra[3])
        self.check.setText(self.extra[4])
        self.cancel.setText(self.extra[5])
        self.stop.setText(self.extra[13])
        self.retryChat.setText(self.extra[16])
        self.toggleSidebar.setToolTip(self.extra[17])
        self.toggleSidebar.setAccessibleName(self.extra[17])
        self.historyLabel.setText(t[25])
        self.history.setAccessibleName(t[25])
        self.prompt.setAccessibleName(t[3])
        self.model.setAccessibleName(self.extra[18])
        self.lang.setAccessibleName("Language")
        self.chat.setAccessibleName(t[25])
        self.status.setAccessibleName(t[6])
        self.transfer.setAccessibleName(self.extra[10])
        self.sendButton.setToolTip("Ctrl+Enter")
        self.retry.setText(self.extra[6])
        self.info.setToolTip(self.extra[11])
        self.metrics(self.stats)
        self.connection(self.connected)
        self.model.lineEdit().setPlaceholderText(t[22])
        self.agent.setText(t[4])
        self.prompt.setPlaceholderText(t[3])
        self.updatePlaceholder()
        self.setStatus(
            t[19] if self.readonly else "Ollama   ·   127.0.0.1:11434",
            "warning" if self.readonly else "normal",
        )
        self.remove.setEnabled(not self.readonly)
        self.resizePrompt()
        self.updateSendState()
        self.render()

    def render(self, preserve_scroll=False):
        bar = self.chat.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 32
        position = bar.value()
        self.history.blockSignals(True)
        self.history.clear()
        for c in self.chats:
            title = (c[0]["content"].split("\n")[0].strip()[:256] if c else "") or self.t[0]
            item = QListWidgetItem(title)
            item.setToolTip(title[:300])
            self.history.addItem(item)
        self.history.setCurrentRow(self.index)
        self.history.blockSignals(False)
        roles = dict(zip(("user", "assistant", "tool"), self.t[11:14]))
        self.chat.setHtml(transcript(self.messages, roles))
        if preserve_scroll and not follow:
            bar.setValue(min(position, bar.maximum()))
        else:
            bar.setValue(bar.maximum())

    def select(self, i):
        if i < 0:
            return
        self._retry_text = ""
        if hasattr(self, "retryChat"):
            self.retryChat.hide()
        self.drafts[self.index] = self.prompt.toPlainText()
        self.index = i
        self.messages = self.chats[i]
        self.prompt.setPlainText(self.drafts[i])
        self.render()

    def create(self):
        self.chats.append([])
        self.drafts.append("")
        self.select(len(self.chats) - 1)
        self.save()
        self.prompt.setFocus()

    def save(self, chats=None):
        if self.readonly:
            self.setStatus(self.t[19], "warning")
            return False
        try:
            core.save(STORE, self.chats if chats is None else chats)
            return True
        except OSError as e:
            self.setStatus(self.t[16] + " · " + str(e), "error")
            return False

    def confirm(self, text):
        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        yes = box.addButton(self.t[17], QMessageBox.AcceptRole)
        no = box.addButton(self.t[18], QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() == yes

    def clear(self):
        self._retry_text = ""
        self.retryChat.hide()
        item = self.history.currentItem()
        title = item.text() if item else ""
        if self.confirm(self.t[10] + ("\n" + title if title else "")):
            remaining = self.chats[: self.index] + self.chats[self.index + 1 :]
            # Commit the deletion before discarding any in-memory drafts.
            updated = remaining or [[]]
            if not self.save(updated):
                return
            self.chats = updated
            self.drafts.pop(self.index)
            if not remaining:
                self.drafts = [""]
            self.index = min(self.index, len(self.chats) - 1)
            self.messages = self.chats[self.index]
            self.prompt.setPlainText(self.drafts[self.index])
            self.render()

    def start(self, k, d):
        self.error = False
        self.answer = ""
        self.worker = Worker(k, d)
        self.worker.chunk.connect(self.chunk)
        self.worker.failed.connect(self.fail)
        self.worker.result.connect(self.result)
        self.worker.finished.connect(self.done)
        self.stop.setVisible(k == "chat")
        self.lock()
        self.worker.start()

    def lock(self):
        self.retry.hide()
        self.controls = self.buttons + [
            self.info,
            self.new,
            self.remove,
            self.history,
            self.lang,
            self.model,
            self.agent,
        ]
        for b in self.controls:
            b.setEnabled(False)
        self.setStatus(self.t[14], "busy")

    def unlock(self):
        for b in self.controls:
            b.setEnabled(True)
        self.remove.setEnabled(not self.readonly)
        self.metrics(self.stats)
        self.updateSendState()

    def fail(self, s):
        self.error = True
        self.setStatus(
            self.t[15] if s == "offline" else self.extra[14] if s == "cancelled" else s,
            "warning" if s == "cancelled" else "error",
        )

    def stopGeneration(self):
        if self.worker and self.worker.kind == "chat":
            self.stop.setEnabled(False)
            self.worker.cancel()

    def result(self, s):
        if self.worker.kind == "refresh":
            names = json.loads(s)
            self.hasLocalModels = bool(names)
            self.updatePlaceholder()
            selected = self.model.currentText().strip()
            self.model.clear()
            self.model.addItems(names)
            if selected in names:
                self.model.setCurrentIndex(names.index(selected))
            elif not names:
                self.model.setCurrentText(self.suggest)
        else:
            self.status.setText(s)

    def chunk(self, s):
        self.answer += s
        bar = self.chat.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 32
        cursor = QTextCursor(self.chat.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(s)
        if follow:
            bar.setValue(bar.maximum())

    def done(self):
        worker = self.worker
        if worker.kind == "delete" and not self.error:
            # Ollama treats an omitted tag as :latest.
            def canonical(name):
                return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"

            for i in reversed(range(self.model.count())):
                if canonical(self.model.itemText(i)) == canonical(worker.data):
                    self.model.removeItem(i)
            self.model.setCurrentIndex(0 if self.model.count() else -1)
            if not self.model.count():
                self.model.clearEditText()
        if worker.kind == "chat":
            try:
                if worker.cancel_event.is_set() and not self.error:
                    self.fail("cancelled")
                if not self.error:
                    if worker.calls:
                        if "tools" not in worker.data or len(worker.calls) > 4:
                            raise ValueError("Unexpected tool calls")
                        results = []
                        for call in worker.calls:
                            result = core.tool_result(
                                call, lambda expr: self.confirm(self.t[5] + "\n" + expr)
                            )
                            results.append(
                                dict(role="tool", tool_name="calculate", content=result)
                            )
                        self.messages.append(
                            dict(
                                role="assistant",
                                content=self.answer,
                                tool_calls=worker.calls,
                            )
                        )
                        self.messages.extend(results)
                        self.render(preserve_scroll=True)
                        if not self.save() and not self.readonly:
                            raise ValueError(self.status.text())
                        self.request(False)
                        return
                    if not self.answer:
                        raise ValueError("Empty response")
                    self.messages.append(dict(role="assistant", content=self.answer))
            except (KeyError, TypeError, ValueError) as e:
                self.fail(str(e))
            if self.error:
                if self.answer and not any(
                    m.get("role") == "assistant" and m.get("content") == self.answer
                    for m in self.messages[-3:]
                ):
                    self.messages.append(
                        dict(
                            role="assistant",
                            content=self.answer.rstrip() + "\n\n" + self.extra[15],
                        )
                    )
                elif (
                    not self.answer
                    and self.messages
                    and self.messages[-1].get("role") == "tool"
                ):
                    self.messages.append(
                        dict(role="assistant", content=self.extra[15])
                    )
                elif (
                    not self.answer
                    and not getattr(self, "closing", False)
                    and self.messages
                    and self.messages[-1].get("role") == "user"
                    and not self.prompt.toPlainText().strip()
                ):
                    # Put the question back in the draft so retrying
                    # does not duplicate it in the context.
                    self.prompt.setPlainText(self.messages.pop()["content"])
            self.render(preserve_scroll=True)
            self._retry_text = (
            self.prompt.toPlainText().strip() if self.error else ""
        )
        self.retryChat.setVisible(bool(self._retry_text))
        self.worker = None
        self._retry_text = ""
        self.stop.hide()
        self.stop.setEnabled(True)
        self.unlock()
        saved = self.save() if worker.kind == "chat" else True
        if not self.error and saved:
            self.setStatus(self.t[6], "success")
        if getattr(self, "closing", False):
            self.closing = False
            self.close()

    def refresh(self):
        self.start("refresh", None)

    def pull(self):
        self.confirmPull(self.model.currentText().strip())

    def confirmPull(self, m):
        if m and self.confirm(self.t[20] + "\n" + m):
            self.model.setCurrentText(m)
            self.lastModel = m
            self.lock()
            self.setStatus(f"{m} · {self.t[14]}", "busy")
            self.cancel.setEnabled(True)
            self.cancel.show()
            self.transfer.setRange(0, 0)
            self.transfer.show()
            self.services.download(m)

    def delete(self):
        m = self.model.currentText().strip()
        if m and self.confirm(self.t[21] + "\n" + m):
            self.start("delete", m)

    def request(self, tools):
        payload = dict(
            model=self.model.currentText().strip(),
            messages=self.messages.copy(),
            stream=True,
        )
        if tools:
            payload["tools"] = core.TOOLS
        bar = self.chat.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 32
        cursor = QTextCursor(self.chat.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText("\n" + self.t[12] + "\n")
        if follow:
            bar.setValue(bar.maximum())
        self.start("chat", payload)

    def send(self):
        s = self.prompt.toPlainText().strip()
        if not self.model.currentText().strip():
            self.setStatus(self.t[22], "warning")
            return
        if not s or self.worker or self.services.pull is not None:
            return
        self.retryChat.hide()
        self.messages.append(dict(role="user", content=s))
        if not self.save() and not self.readonly:
            self.messages.pop()
            self.render()
            return
        self.prompt.clear()
        self.render()
        self.request(self.agent.isChecked())

    def file(self):
        p, _ = QFileDialog.getOpenFileName(self, self.t[8])
        if p:
            try:
                self.prompt.appendPlainText(
                    "[" + pathlib.Path(p).name + "]\n" + core.read_file(p)
                )
                self.status.setText(self.t[24])
            except Exception as e:
                self.fail(str(e))

    def calc(self):
        s, ok = QInputDialog.getText(self, self.buttons[4].text(), self.t[9])
        if ok:
            try:
                self.prompt.appendPlainText(f"{s} = {core.calculate(s)}")
            except Exception as e:
                self.fail(str(e))

    def closeEvent(self, e):
        if self.services.pull is not None:
            self.services.cancel()
        if self.bootstrap_worker is not None:
            self.closing = True
            self.bootstrap_worker.cancel()
            self.setStatus(self.extra[23], "warning")
            e.ignore()
        elif self.worker:
            self.closing = True
            self.worker.cancel()
            self.setStatus(self.t[7], "warning")
            e.ignore()
        else:
            e.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass
    lock = QLockFile(str(STORE.parent / "app.lock"))
    if not lock.tryLock(100) and lock.error() == QLockFile.LockFailedError:
        QMessageBox.information(
            None,
            "LocalAgent Desktop",
            "LocalAgent Desktop is already running.\n"
            "应用已在运行，请勿重复打开。\n"
            "すでに起動しています。",
        )
        sys.exit(0)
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
