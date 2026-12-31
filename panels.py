"""Local agent controls. All folder work starts with an explicit dialog action."""
from PySide6.QtCore import Qt, QThread, QSignalBlocker
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout,
)
from glass_widgets import GlassCheckBox
from knowledge import KnowledgeIndex
from memory import normalize

LABELS = {
    "memory": ("Memory", "记忆", "メモリ"),
    "enable": ("Save and use memories in chats", "保存并在对话中使用记忆", "会話の記憶を保存して使用"),
    "remembered": ("Saved to local memory", "已保存到本地记忆", "ローカルに記憶しました"),
    "disabled": ("Memory is off", "记忆已关闭", "メモリは無効です"),
    "filter": ("Filter memories", "筛选记忆", "記憶を絞り込む"),
    "fact": ("Fact", "事实", "事実"),
    "preference": ("Preference", "偏好", "好み"),
    "summary": ("Summary", "摘要", "要約"),
    "save": ("Save", "保存", "保存"),
    "delete": ("Delete", "删除", "削除"),
    "clear": ("Clear all", "全部清除", "すべて消去"),
    "confirm_clear": ("Permanently clear all memories?", "永久清除全部记忆？", "記憶をすべて削除しますか？"),
    "files": ("Search my files", "搜索我的文件", "ファイル検索"),
    "folder": ("Choose folder", "选择文件夹", "フォルダー選択"),
    "rebuild": ("Rebuild index", "重建索引", "索引を再作成"),
    "count": ("Indexed files", "已索引文件数", "索引済みファイル数"),
    "limited": ("Index limit reached", "已达到索引上限", "索引の上限に達しました"),
    "query": ("Keywords", "关键词", "キーワード"),
    "search": ("Search", "搜索", "検索"),
    "none": ("No results", "无搜索结果", "該当なし"),
    "insert": ("Insert snippet into draft", "将片段插入草稿", "抜粋を下書きに追加"),
    "skill": ("No skill", "不使用技能", "スキルなし"),
    "summarize": ("Summarize", "总结", "要約する"),
    "translate": ("Translate", "翻译", "翻訳する"),
    "explain": ("Explain code", "解释代码", "コード解説"),
    "email": ("Draft email", "撰写邮件", "メール作成"),
    "add_skill": ("Add skill", "添加技能", "スキルを追加"),
    "name": ("Skill name", "技能名称", "スキル名"),
    "prompt": ("System prompt", "系统提示词", "システムプロンプト"),
    "plan": ("Plan", "计划", "計画"),
    "no_steps": ("No numbered steps found", "未找到编号步骤", "番号付きの手順がありません"),
    "failed": ("Local data error", "本地数据错误", "ローカルデータエラー"),
    "web": ("Allow web search/fetch", "允许联网搜索/抓取", "Web検索・取得を許可"),
    "mcp": ("MCP servers", "MCP 服务器", "MCP サーバー"),
    "mcp_on": ("Enable MCP tools", "启用 MCP 工具", "MCP ツールを有効化"),
    "server_name": ("Server name", "服务器名称", "サーバー名"),
    "command": ("Command (no shell)", "命令（不经 shell）", "コマンド（シェル不使用）"),
    "args": ("Args, one per line", "参数，每行一个", "引数（1行に1つ）"),
    "add_server": ("Add server", "添加服务器", "サーバー追加"),
    "test_server": ("Test connection", "测试连接", "接続テスト"),
    "approve_tool": ("Allow this tool call?", "允许本次工具调用？", "このツール呼び出しを許可しますか？"),
    "tool_rounds": ("Tool round limit reached", "已达到工具轮次上限", "ツール回数の上限に達しました"),
}


def labels(language):
    index = ("English", "中文", "日本語").index(language)
    return {key: values[index] for key, values in LABELS.items()}


class Panel(QDialog):
    def __init__(self, window, title):
        super().__init__(window)
        self.window = window
        self.words = window.words
        self.setWindowTitle(self.words[title])
        self.resize(570, 450)
        self.body = QVBoxLayout(self)
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setWordWrap(True)
        self.body.addWidget(self.notice)

    def row(self, *widgets):
        layout = QHBoxLayout()
        for widget in widgets:
            layout.addWidget(widget)
        self.body.addLayout(layout)

    def button(self, key, action):
        button = QPushButton(self.words[key])
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def field(self, key):
        field = QLineEdit()
        field.setPlaceholderText(self.words[key])
        field.setAccessibleName(self.words[key])
        return field

    def commit(self, action):
        try:
            action()
        except (ValueError, OSError) as exc:
            self.notice.setText(self.words["failed"] + " · " + str(exc))
            return False
        self.notice.clear()
        return True


class MemoryPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "memory")
        self.store = window.memory
        self.toggle = GlassCheckBox(self.words["enable"])
        self.toggle.setChecked(self.store.enabled)
        self.toggle.toggled.connect(self.enable)
        self.body.addWidget(self.toggle)
        self.query = self.field("filter")
        self.body.addWidget(self.query)
        self.entries = QListWidget()
        self.entries.setTextElideMode(Qt.ElideRight)
        self.body.addWidget(self.entries, 2)
        self.editor = QPlainTextEdit()
        self.body.addWidget(self.editor, 1)
        self.save = self.button("save", self.update_entry)
        self.delete = self.button("delete", self.remove)
        self.clear = self.button("clear", self.clear_all)
        self.row(self.save, self.delete, self.clear)
        self.entries.currentItemChanged.connect(self.select)
        self.query.textChanged.connect(self.refresh)
        self.refresh()

    def enable(self, value):
        if not self.commit(lambda: self.store.set_enabled(value)):
            with QSignalBlocker(self.toggle):
                self.toggle.setChecked(self.store.enabled)
        else:
            self.refresh()

    def refresh(self):
        self.notice.setText(self.store.file.error or self.store.settings.error)
        self.entries.clear()
        query = normalize(self.query.text())
        for entry in sorted(self.store.entries, key=lambda e: e["updated"], reverse=True):
            kind = self.words[entry["kind"]]
            if query in normalize(" ".join([kind, entry["text"], *entry["tags"]])):
                item = QListWidgetItem(kind + " · " + " ".join(entry["text"].split()), self.entries)
                item.setData(Qt.UserRole, entry)
        self.clear.setEnabled(bool(self.store.entries))
        self.entries.setCurrentRow(0)
        self.select(self.entries.currentItem())

    def select(self, item):
        self.editor.setPlainText(item.data(Qt.UserRole)["text"] if item else "")
        for widget in (self.save, self.delete, self.editor):
            widget.setEnabled(item is not None)

    def update_entry(self):
        entry = self.entries.currentItem().data(Qt.UserRole)
        if self.commit(lambda: self.store.edit(entry["id"], self.editor.toPlainText())):
            self.refresh()

    def remove(self):
        entry = self.entries.currentItem().data(Qt.UserRole)
        if self.commit(lambda: self.store.delete(entry["id"])):
            self.refresh()

    def clear_all(self):
        if self.window.confirm(self.words["confirm_clear"]) and self.commit(self.store.clear):
            self.refresh()


class SkillPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "add_skill")
        self.name = self.field("name")
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText(self.words["prompt"])
        self.body.addWidget(self.name)
        self.body.addWidget(self.prompt)
        self.body.addWidget(self.button("save", self.add))
        self.notice.setText(window.skills.file.error)

    def add(self):
        name = self.name.text().strip()
        if self.commit(lambda: self.window.skills.add(name, self.prompt.toPlainText())):
            self.window.fill_skills(name)
            self.accept()


class IndexWorker(QThread):
    def __init__(self, index, folder=None, query=None):
        super().__init__()
        self.index = index
        self.folder = folder
        self.query = query
        self.results = []
        self.error = ""

    def run(self):
        try:
            if self.query is None:
                self.index.rebuild(self.folder, self.isInterruptionRequested)
            else:
                self.results = self.index.search(self.query, self.isInterruptionRequested)
        except (OSError, ValueError, RuntimeError) as exc:
            self.error = str(exc)


class SearchPanel(Panel):
    def __init__(self, window):
        super().__init__(window, "files")
        self.index = KnowledgeIndex(window.directory)
        self.worker = None
        self.closing = False
        self.path = QLabel()
        self.path.setTextFormat(Qt.PlainText)
        self.path.setWordWrap(True)
        self.body.addWidget(self.path)
        self.choose = self.button("folder", self.choose_folder)
        self.rebuild = self.button("rebuild", lambda: self.start())
        self.row(self.choose, self.rebuild)
        self.query = self.field("query")
        self.search = self.button("search", self.run_query)
        self.query.returnPressed.connect(self.run_query)
        self.query.textChanged.connect(self.reset_results)
        self.row(self.query, self.search)
        self.results = QListWidget()
        self.results.setWordWrap(True)
        self.results.currentItemChanged.connect(lambda item: self.insert.setEnabled(item is not None))
        self.body.addWidget(self.results)
        self.insert = self.button("insert", self.insert_snippet)
        self.body.addWidget(self.insert)
        self.reset_results()
        self.refresh()

    def refresh(self):
        data = self.index.file.data
        self.path.setText(self.index.root)
        count = len(data.get("files", {}))
        info = f"{self.words['count']} · {count}"
        if data.get("limited"):
            info += " · " + self.words["limited"]
        self.notice.setText(self.index.file.error or info)
        self.choose.setEnabled(not self.index.file.error)
        self.query.setEnabled(bool(self.index.root))
        self.rebuild.setEnabled(bool(self.index.root))
        self.search.setEnabled(bool(self.index.root and self.query.text().strip()))

    def reset_results(self):
        self.results.clear()
        self.insert.setEnabled(False)
        self.search.setEnabled(bool(self.index.root and self.query.text().strip()))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, self.words["folder"])
        if folder:
            self.start(folder)

    def run_query(self):
        if self.search.isEnabled():
            self.start(query=self.query.text().strip())

    def start(self, folder=None, query=None):
        if self.worker:
            return
        self.reset_results()
        for widget in (self.choose, self.rebuild, self.query, self.search):
            widget.setEnabled(False)
        self.notice.setText(self.window.t[14])
        self.worker = IndexWorker(self.index, folder, query)
        self.worker.finished.connect(self.finished_work)
        self.worker.start()

    def finished_work(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if self.closing:
            self.reject()
            return
        self.refresh()
        if worker.error:
            self.notice.setText(self.words["failed"] + " · " + worker.error)
        elif worker.query is not None:
            if not worker.results:
                self.notice.setText(self.words["none"])
            for name, snippet in worker.results:
                item = QListWidgetItem(name + "\n" + snippet, self.results)
                item.setData(Qt.UserRole, "[" + name + "]\n" + snippet)
            self.results.setCurrentRow(0)

    def insert_snippet(self):
        self.window.prompt.appendPlainText(self.results.currentItem().data(Qt.UserRole))
        self.window.setStatus(self.window.t[24], "warning")
        self.accept()

    def reject(self):
        if self.worker:
            self.closing = True
            self.worker.requestInterruption()
            self.notice.setText(self.window.extra[23])
        else:
            super().reject()


class McpTestWorker(QThread):
    def __init__(self, name, cfg):
        super().__init__()
        self.name = name
        self.cfg = cfg
        self.error = ""
        self.tools = []

    def run(self):
        from mcp import McpClient, McpError
        client = McpClient(self.name, self.cfg, timeout=20)
        try:
            client.start()
            self.tools = [t["name"] for t in client.tools]
        except (McpError, OSError) as exc:
            self.error = str(exc)
        finally:
            client.close()


class McpPanel(Panel):
    """Configure MCP stdio servers. Adding one never starts it; the main
    window toggle plus per-call approval gate every execution."""

    def __init__(self, window):
        super().__init__(window, "mcp")
        self.config = window.mcp_config
        self.worker = None
        self.entries = QListWidget()
        self.body.addWidget(self.entries, 1)
        self.name = self.field("server_name")
        self.command = self.field("command")
        self.args = QPlainTextEdit()
        self.args.setPlaceholderText(self.words["args"])
        self.args.setFixedHeight(70)
        self.body.addWidget(self.name)
        self.body.addWidget(self.command)
        self.body.addWidget(self.args)
        self.add = self.button("add_server", self.add_server)
        self.test = self.button("test_server", self.test_server)
        self.delete = self.button("delete", self.remove_server)
        self.toggle = self.button("mcp_on", self.toggle_server)
        self.row(self.add, self.test, self.delete, self.toggle)
        self.entries.currentItemChanged.connect(self.select)
        self.refresh()

    def refresh(self):
        self.entries.clear()
        for name, cfg in sorted(self.config.servers.items()):
            mark = "●" if cfg["enabled"] else "○"
            item = QListWidgetItem(
                "%s %s · %s %s" % (mark, name, cfg["command"], " ".join(cfg["args"])),
                self.entries)
            item.setData(Qt.UserRole, name)
        self.notice.setText(self.config.error or "")
        self.entries.setCurrentRow(0)

    def current(self):
        item = self.entries.currentItem()
        return item.data(Qt.UserRole) if item else None

    def select(self, item):
        name = item.data(Qt.UserRole) if item else None
        cfg = self.config.servers.get(name) if name else None
        if cfg:
            self.name.setText(name)
            self.command.setText(cfg["command"])
            self.args.setPlainText("\n".join(cfg["args"]))

    def form_cfg(self):
        return {"command": self.command.text().strip(),
                "args": [a for a in self.args.toPlainText().splitlines() if a.strip()],
                "enabled": True}

    def add_server(self):
        name = self.name.text().strip()
        if self.commit(lambda: self.config.add(name, self.form_cfg())):
            self.window.mcp_dirty = True
            self.refresh()

    def remove_server(self):
        name = self.current()
        if name and self.commit(lambda: self.config.remove(name)):
            self.window.mcp_dirty = True
            self.refresh()

    def toggle_server(self):
        name = self.current()
        if name:
            enabled = not self.config.servers[name]["enabled"]
            if self.commit(lambda: self.config.set_enabled(name, enabled)):
                self.window.mcp_dirty = True
                self.refresh()

    def test_server(self):
        if self.worker:
            return
        name = self.name.text().strip() or "test"
        self.test.setEnabled(False)
        self.notice.setText(self.window.t[14])
        self.worker = McpTestWorker(name, self.form_cfg())
        self.worker.finished.connect(self.test_done)
        self.worker.start()

    def test_done(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.test.setEnabled(True)
        self.notice.setText(
            worker.error or ("OK · " + ", ".join(worker.tools) or "OK"))

    def reject(self):
        if self.worker:
            self.notice.setText(self.window.t[14])
        else:
            super().reject()
