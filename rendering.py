"""Format completed answers without loading embedded content."""

from html import escape
from markdown_it import MarkdownIt
from functools import lru_cache
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QTextCursor, QTextBlockFormat, QTextCharFormat, QTextOption
from PySide6.QtWidgets import QTextBrowser
from design import MONO, THEME, THEME_NAME, TYPE
from glass_widgets import SmoothScrolling


@lru_cache(maxsize=1)
def highlighter():
    from pygments import highlight
    from pygments.styles.monokai import MonokaiStyle
    from pygments.styles.default import DefaultStyle
    from pygments.formatters.html import HtmlFormatter
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound
    # Allowlist only: an arbitrary fence label must not pull in any lexer.
    aliases = {
        "py": "python", "python": "python", "js": "javascript",
        "javascript": "javascript", "ts": "typescript",
        "typescript": "typescript", "json": "json", "sh": "bash",
        "bash": "bash", "shell": "bash", "powershell": "powershell",
        "ps1": "powershell", "java": "java", "c": "c", "cpp": "cpp",
        "c++": "cpp", "rust": "rust", "rs": "rust", "go": "go",
        "html": "html", "css": "css", "yaml": "yaml", "yml": "yaml",
        "sql": "sql",
    }
    lexers = {}
    for label, name in aliases.items():
        try:
            lexers[label] = get_lexer_by_name(name)
        except ClassNotFound:
            pass
    style = MonokaiStyle if THEME_NAME == "dark" else DefaultStyle
    FORMAT = HtmlFormatter(nowrap=True, noclasses=True, style=style)
    return highlight, lexers, FORMAT


def code(text, language, attrs):
    highlight, lexers, formatter = highlighter()
    lexer = lexers.get(language.lower())
    if not lexer or len(text) > 16000:
        return escape(text)
    return highlight(text, lexer, formatter).rstrip("\n")


MD = MarkdownIt(
    "commonmark", {"html": False, "highlight": code, "breaks": True, "linkify": False}
).disable(["image"])
MD.enable(["table", "strikethrough", "link", "autolink"])


def _safe_href(href):
    # Model output is untrusted: only web/mail links become anchors.
    # Anything else (file:, javascript:, relative paths) renders as text.
    return bool(href) and href.lower().startswith(("https://", "http://", "mailto:"))


def _link_open(tokens, idx, options, env):
    if not _safe_href(tokens[idx].attrGet("href")):
        return ""
    env["_link_depth"] = env.get("_link_depth", 0) + 1
    return MD.renderer.renderToken(tokens, idx, options, env)


def _link_close(tokens, idx, options, env):
    # link_close tokens carry no href; pair with the open decision above.
    if env.get("_link_depth", 0) <= 0:
        return ""
    env["_link_depth"] -= 1
    return MD.renderer.renderToken(tokens, idx, options, env)


MD.renderer.rules["link_open"] = _link_open
MD.renderer.rules["link_close"] = _link_close

import re as _re
from markdown_it.token import Token as _Token

_URL = _re.compile(r"https?://[^\s<>()\[\]{}'\"，。；：！？、【】「」『』]+")


def _autolink(state):
    """Linkify bare URLs in text tokens (no linkify-it dependency).

    Code spans/fences and existing link text are untouched: code_inline is
    its own token type and link children are skipped by depth tracking.
    """
    for block in state.tokens:
        if block.type != "inline" or not block.children:
            continue
        children, depth, changed = [], 0, False
        for token in block.children:
            if token.type == "link_open":
                depth += 1
            elif token.type == "link_close":
                depth = max(0, depth - 1)
            if token.type != "text" or depth or "http" not in token.content:
                children.append(token)
                continue
            pos = 0
            for match in _URL.finditer(token.content):
                url = match.group().rstrip(".,;:!?")
                if not url or match.start() < pos:
                    continue
                changed = True
                if match.start() > pos:
                    text = _Token("text", "", 0)
                    text.content = token.content[pos:match.start()]
                    children.append(text)
                opening = _Token("link_open", "a", 1)
                opening.attrSet("href", url)
                label = _Token("text", "", 0)
                label.content = url
                children.extend((opening, label, _Token("link_close", "a", -1)))
                pos = match.start() + len(url)
            if pos == 0:
                children.append(token)
            elif pos < len(token.content):
                text = _Token("text", "", 0)
                text.content = token.content[pos:]
                children.append(text)
        if changed:
            block.children = children
    return True


MD.core.ruler.push("autolink_urls", _autolink)


@lru_cache(maxsize=256)
def _section(role, title, text):
    """One rendered message. Cached: switching chats or UI language
    re-renders the whole transcript, and Markdown+Pygments on a long
    conversation is the slowest thing the UI thread does."""
    color = THEME[role]
    if role == "assistant" and len(text) <= 65536:
        body = MD.render(text)
        # Task lists have no markdown-it rule here; show real checkboxes.
        body = body.replace("<li>[ ] ", "<li>☐ ").replace("<li>[x] ", "<li>☑ ") \
                   .replace("<li>[X] ", "<li>☑ ")
    else:
        # Keep indentation and consecutive spaces in pasted code and files.
        style = "white-space:pre-wrap"
        if role == "tool":
            style += ";font-family:monospace;font-size:14px"
        body = f'<p style="{style}">' + escape(text).replace("\n", "<br>") + "</p>"
    return f'<h4 style="color:{color}">{escape(title)}</h4>{body}'


def transcript(messages, roles, offset=0):
    sections = []
    for index, message in enumerate(messages):
        role = message["role"]
        title = roles[role]
        if role == "tool" and message.get("tool_name"):
            title += "  ·  " + message["tool_name"]
        # Anchor per message so the context menu can map a cursor
        # position back to a message index (edit / regenerate).
        # Model content cannot forge these: markdown html is off and
        # links carry hrefs, not anchor names.
        sections.append(f'<a name="la-msg-{offset + index}"></a>'
                        + _section(role, title, message["content"]))
    return "".join(sections)


class Conversation(SmoothScrolling, QTextBrowser):
    def __init__(self):
        super().__init__()
        self._init_smooth_scrolling()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._open_link)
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
            f' th,td {{padding:4px 8px; border:1px solid {THEME["border"]};}}'
            ' blockquote {margin:8px 16px;}'
            f' a {{color:{THEME["busy"]}; text-decoration:none;}}'
        )

    @staticmethod
    def _open_link(url):
        if url.scheme().lower() in ("https", "http", "mailto"):
            QDesktopServices.openUrl(url)

    def mouseMoveEvent(self, event):
        self.viewport().setCursor(
            Qt.PointingHandCursor if self.anchorAt(event.position().toPoint())
            else Qt.IBeamCursor)
        super().mouseMoveEvent(event)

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
                cursor.insertHtml(transcript(messages[count:], roles, count))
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

    def message_at(self, position):
        """Message index owning a document position, or None.

        Walks blocks up to the position tracking the last la-msg-*
        anchor; transient stream text after the last message maps to
        that message, which callers treat as busy anyway."""
        found = None
        headings = 0
        titles = set(self._roles.values())
        block = self.document().begin()
        while block.isValid() and block.position() <= position:
            fragment = block.begin()
            while not fragment.atEnd():
                names = fragment.fragment().charFormat().anchorNames()
                for name in names:
                    if name.startswith("la-msg-"):
                        try:
                            found = int(name[7:])
                        except ValueError:
                            pass
                fragment += 1
            # Fallback if a Qt build drops empty anchors: our section
            # headings are h4 blocks whose text is a role title.
            if block.blockFormat().headingLevel() == 4 and (
                    block.text() in titles
                    or any(block.text().startswith(title + "  ·  ")
                           for title in titles)):
                headings += 1
            block = block.next()
        if found is not None:
            return found
        return headings - 1 if headings else None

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
