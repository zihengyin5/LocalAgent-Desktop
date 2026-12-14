import sys, json, pathlib, requests
from PySide6.QtCore import QThread, Signal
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
import core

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

    def run(self):
        try:
            if self.kind == "chat":
                for x in core.stream("/api/chat", self.data):
                    self.calls.extend(x.get("message", {}).get("tool_calls") or [])
                    self.chunk.emit(x.get("message", {}).get("content", ""))
            elif self.kind == "pull":
                for x in core.stream("/api/pull", {"model": self.data}):
                    self.result.emit(x.get("status", ""))
            elif self.kind == "delete":
                r = requests.delete(
                    core.BASE + "/api/delete", json={"model": self.data}, timeout=30
                )
                r.raise_for_status()
            elif self.kind == "refresh":
                self.result.emit(json.dumps(core.models()))
        except requests.ConnectionError:
            self.failed.emit("offline")
        except Exception as e:
            self.failed.emit(str(e))


from PySide6.QtWidgets import QCheckBox, QListWidget
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShortcut
from ui import STYLE, WORDS


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LocalAgent Desktop")
        self.resize(1050, 720)
        self.setStyleSheet(STYLE)
        self.worker = None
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
        body.setContentsMargins(22, 20, 22, 20)
        body.setSpacing(20)
        side = QVBoxLayout()
        body.addLayout(side)
        brand = QLabel("LocalAgent")
        brand.setObjectName("brand")
        side.addWidget(brand)
        self.lang = QComboBox()
        self.lang.addItems(LANG)
        side.addWidget(self.lang)
        self.new = QPushButton()
        side.addWidget(self.new)
        self.new.clicked.connect(self.create)
        self.history = QListWidget()
        self.history.setFixedWidth(212)
        side.addWidget(self.history, 1)
        self.history.currentRowChanged.connect(self.select)
        self.remove = QPushButton()
        side.addWidget(self.remove)
        self.remove.clicked.connect(self.clear)
        layout = QVBoxLayout()
        body.addLayout(layout, 1)
        layout.setSpacing(12)
        h = core.hardware()
        self.suggest = core.recommend(h)
        self.info = QLabel()
        layout.addWidget(self.info)
        layout.addWidget(
            QLabel(
                f"{h['cpu']}   ·   RAM {h['ram']} GiB   ·   {h['gpu']}   ·   VRAM {h['vram'] or '—'} GiB"
            )
        )
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItem(self.suggest)
        bar.addWidget(self.model, 1)
        self.buttons = []
        for fn in (self.refresh, self.pull, self.delete):
            self.add_button(bar, fn)
        self.chat = QPlainTextEdit()
        self.chat.setReadOnly(True)
        layout.addWidget(self.chat, 1)
        self.prompt = QPlainTextEdit()
        self.prompt.setMaximumHeight(108)
        layout.addWidget(self.prompt)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.agent = QCheckBox()
        bar.addWidget(self.agent)
        bar.addStretch()
        for fn in (self.file, self.calc, self.send):
            self.add_button(bar, fn)
        self.buttons[-1].setObjectName("primary")
        self.shortcut = QShortcut("Ctrl+Return", self)
        self.shortcut.activated.connect(self.buttons[-1].click)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.lang.currentTextChanged.connect(self.translate)
        self.translate(self.lang.currentText())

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
        self.info.setText(t[2] + "   ·   " + self.suggest)
        self.agent.setText(t[4])
        self.prompt.setPlaceholderText(t[3])
        self.chat.setPlaceholderText(t[23])
        self.status.setText(t[19] if self.readonly else "Ollama   ·   127.0.0.1:11434")
        self.remove.setEnabled(not self.readonly)
        self.render()

    def render(self):
        self.history.blockSignals(True)
        self.history.clear()
        for c in self.chats:
            self.history.addItem(
                c[0]["content"].split("\n")[0][:28] if c else self.t[0]
            )
        self.history.setCurrentRow(self.index)
        self.history.blockSignals(False)
        roles = dict(zip(("user", "assistant", "tool"), self.t[11:14]))
        self.chat.setPlainText(
            "\n\n".join(roles[m["role"]] + "\n" + m["content"] for m in self.messages)
        )
        self.chat.moveCursor(self.chat.textCursor().MoveOperation.End)

    def select(self, i):
        if i < 0:
            return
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

    def save(self):
        if self.readonly:
            self.status.setText(self.t[19])
            return
        try:
            core.save(STORE, self.chats)
        except OSError as e:
            self.status.setText(self.t[16] + str(e))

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
        if self.confirm(self.t[10]):
            self.chats.pop(self.index)
            self.drafts.pop(self.index)
            if not self.chats:
                self.chats = [[]]
                self.drafts = [""]
            self.index = 0
            self.messages = self.chats[0]
            self.prompt.setPlainText(self.drafts[0])
            self.render()
            self.save()

    def start(self, k, d):
        self.error = False
        self.answer = ""
        self.worker = Worker(k, d)
        self.worker.chunk.connect(self.chunk)
        self.worker.failed.connect(self.fail)
        self.worker.result.connect(self.result)
        self.worker.finished.connect(self.done)
        self.controls = self.buttons + [
            self.new,
            self.remove,
            self.history,
            self.lang,
            self.model,
            self.agent,
        ]
        for b in self.controls:
            b.setEnabled(False)
        self.status.setText(self.t[14])
        self.worker.start()

    def fail(self, s):
        self.error = True
        self.status.setText(self.t[15] if s == "offline" else s)

    def result(self, s):
        if self.worker.kind == "refresh":
            names = json.loads(s)
            self.model.clear()
            self.model.addItems(names or [self.suggest])
        else:
            self.status.setText(s)

    def chunk(self, s):
        self.answer += s
        self.chat.moveCursor(self.chat.textCursor().MoveOperation.End)
        self.chat.insertPlainText(s)

    def done(self):
        worker = self.worker
        if worker.kind == "chat":
            try:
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
                        self.render()
                        self.save()
                        self.request(False)
                        return
                    if not self.answer:
                        raise ValueError("Empty response")
                    self.messages.append(dict(role="assistant", content=self.answer))
            except (KeyError, TypeError, ValueError) as e:
                self.fail(str(e))
            self.render()
        for b in self.controls:
            b.setEnabled(True)
        self.remove.setEnabled(not self.readonly)
        if not self.error:
            self.status.setText(self.t[6])
        if worker.kind == "chat":
            self.save()
        self.worker = None

    def refresh(self):
        self.start("refresh", None)

    def pull(self):
        m = self.model.currentText().strip()
        if m and self.confirm(self.t[20] + "\n" + m):
            self.start("pull", m)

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
        self.chat.appendPlainText("\n" + self.t[12] + "\n")
        self.start("chat", payload)

    def send(self):
        s = self.prompt.toPlainText().strip()
        if not self.model.currentText().strip():
            self.status.setText(self.t[22])
            return
        if not s or self.worker:
            return
        self.messages.append(dict(role="user", content=s))
        self.prompt.clear()
        self.render()
        self.save()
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
        if self.worker:
            self.status.setText(self.t[7])
            e.ignore()
        else:
            e.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Window()
    w.show()
    if "--smoke" in sys.argv:
        QTimer.singleShot(400, app.quit)
    sys.exit(app.exec())
