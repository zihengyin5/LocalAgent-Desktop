"""Format completed answers without loading embedded content."""

from html import escape
from markdown_it import MarkdownIt
from pygments import highlight
from pygments.styles.monokai import MonokaiStyle
from pygments.formatters.html import HtmlFormatter
from pygments.lexers.python import PythonLexer
from pygments.lexers.javascript import JavascriptLexer
from pygments.lexers.data import JsonLexer
from pygments.lexers.shell import BashLexer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QTextBrowser
from ui import THEME

LEXERS = {
    "py": PythonLexer,
    "python": PythonLexer,
    "js": JavascriptLexer,
    "javascript": JavascriptLexer,
    "json": JsonLexer,
    "sh": BashLexer,
    "bash": BashLexer,
}
FORMAT = HtmlFormatter(nowrap=True, noclasses=True, style=MonokaiStyle)


def code(text, language, attrs):
    lexer = LEXERS.get(language.lower())
    if not lexer or len(text) > 16000:
        return escape(text)
    return highlight(text, lexer(), FORMAT)


MD = MarkdownIt(
    "commonmark", {"html": False, "highlight": code, "breaks": True}
).disable(["image", "link", "autolink"])
MD.enable("table")


def transcript(messages, roles):
    sections = []
    for message in messages:
        role = message["role"]
        text = message["content"]
        color = THEME[role]
        if role == "assistant" and len(text) <= 65536:
            body = MD.render(text)
        else:
            # Keep indentation and consecutive spaces in pasted code and files.
            style = "white-space:pre-wrap"
            if role == "tool":
                style += ";font-family:monospace;font-size:14px"
            body = f'<p style="{style}">' + escape(text).replace("\n", "<br>") + "</p>"
        sections.append(f'<h4 style="color:{color}">{escape(roles[role])}</h4>{body}')
    return "".join(sections)


class Conversation(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.document().setDefaultStyleSheet(
            "pre,code { background-color:%s; color:%s; font-family:monospace; font-size:14px; }"
            " h4 { font-size:14px; font-weight:bold; margin-top:20px; margin-bottom:6px; }"
            " p { margin:6px 0; }"
            % (THEME["code_bg"], THEME["code_text"])
        )

    def loadResource(self, kind, url):
        return None

    def append_stream(self, text):
        bar = self.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 32
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(text)
        if follow:
            bar.setValue(bar.maximum())
