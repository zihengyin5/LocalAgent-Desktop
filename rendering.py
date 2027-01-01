"""Format completed answers without loading embedded content."""

from html import escape
from markdown_it import MarkdownIt
from functools import lru_cache
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QTextCursor, QTextBlockFormat, QTextCharFormat, QTextOption
from PySide6.QtWidgets import QTextBrowser
from design import MONO, THEME, TYPE
from glass_widgets import SmoothScrolling


@lru_cache(maxsize=1)
def highlighter():
    from pygments import highlight
    from pygments.styles.monokai import MonokaiStyle
    from pygments.formatters.html import HtmlFormatter
    from pygments.lexers.python import PythonLexer
    from pygments.lexers.javascript import JavascriptLexer
    from pygments.lexers.data import JsonLexer
    from pygments.lexers.shell import BashLexer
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
    return highlight, LEXERS, FORMAT


def code(text, language, attrs):
    highlight, lexers, formatter = highlighter()
    lexer = lexers.get(language.lower())
    if not lexer or len(text) > 16000:
        return escape(text)
    return highlight(text, lexer(), formatter).rstrip("\n")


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
        title = roles[role]
        if role == "tool" and message.get("tool_name"):
            title += "  ·  " + message["tool_name"]
        sections.append(f'<h4 style="color:{color}">{escape(title)}</h4>{body}')
    return "".join(sections)


class Conversation(SmoothScrolling, QTextBrowser):
    def __init__(self):
        super().__init__()
        self._init_smooth_scrolling()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setUndoRedoEnabled(False)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.empty_title = ""
        self._rendered = []
        self._roles = {}
        self._end = 0
        self.document().setDefaultStyleSheet(
            f'pre,code {{ background-color:{THEME["code_bg"]}; color:{THEME["code_text"]};'
            f' font-family:{MONO}; font-size:{TYPE["body"]}px; }}'
            ' pre { margin:10px 0; padding:10px; white-space:pre-wrap; }'
            ' h4 { font-size:14px; font-weight:bold; margin-top:20px; margin-bottom:5px; }'
            ' p { margin:5px 0; } li {margin:3px 0;}'
            ' th,td {padding:4px 8px;} blockquote {margin:8px 16px;}'
        )

    def sync(self, messages, roles):
        """Replace the transient stream with rendered messages, preserving the prefix."""
        current = [(m["role"], m["content"], m.get("tool_name")) for m in messages]
        count = len(self._rendered)
        if not count or roles != self._roles or current[:count] != self._rendered:
            self.setHtml(transcript(messages, roles))
        else:
            cursor = QTextCursor(self.document())
            cursor.setPosition(self._end)
            cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
            cursor.beginEditBlock()
            cursor.removeSelectedText()
            if len(current) > count:
                cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
                cursor.insertHtml(transcript(messages[count:], roles))
            cursor.endEditBlock()
        self._end = self.document().characterCount() - 1
        self._rendered = current
        self._roles = roles.copy()

    def paintEvent(self, event):
        if not self.document().isEmpty() or not self.empty_title or self.viewport().height() < 120:
            super().paintEvent(event)
            return
        with QPainter(self.viewport()) as painter:
            bounds = self.viewport().rect().adjusted(12, 0, -12, 0)
            center = bounds.center().y()
            title = self.viewport().rect()
            title.setBottom(center - 6)
            font = self.font()
            font.setPixelSize(TYPE["heading"])
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(THEME["text"]))
            painter.drawText(title, Qt.AlignHCenter | Qt.AlignBottom, self.empty_title)
            font.setPixelSize(TYPE["body"])
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(QColor(THEME["muted"]))
            bounds.setTop(center + 5)
            painter.drawText(bounds, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                             self.placeholderText())

    def loadResource(self, kind, url):
        return None

    def append_stream(self, text):
        bar = self.verticalScrollBar()
        follow = bar.maximum() - bar.value() <= 32
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        if cursor.position() == self._end:
            cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.insertText(text, QTextCharFormat())
        if follow:
            self._stop_smooth_scroll()
            bar.setValue(bar.maximum())
            self._scroll_target = bar.value()
