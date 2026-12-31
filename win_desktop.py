"""Windows-only capabilities for desktop.Desktop. No model-supplied commands."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path
import subprocess

from desktop import Denied, FOLDERS
from storage import regular_file_info

PTR = c.c_void_p
SIZE = c.c_size_t


def api(dll, name, result, *params):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = params, result
    return fn


def require(value):
    if not value:
        raise Denied("Windows refused the operation")
    return value


class Screen:
    def __init__(self, image):
        self.image = image
        self.width, self.height = image.width(), image.height()
        self.fingerprint = hashlib.sha256(image.constBits()).digest()

    def render(self, image, point=None):
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QPainter, QColor, QPen
        with QPainter(image) as painter:
            if point:
                painter.setPen(QPen(QColor("#ff2040"), 3))
                painter.drawEllipse(point[0]-10, point[1]-10, 20, 20)
            else:
                painter.setPen(QColor(0, 170, 230, 175))
                for x in range(0, image.width(), 80):
                    painter.drawLine(x, 0, x, image.height())
                    painter.drawText(x+2, 14, str(x))
                for y in range(0, image.height(), 80):
                    painter.drawLine(0, y, image.width(), y)
                    painter.drawText(2, y+28, str(y))
        buffer = QBuffer()
        require(buffer.open(QIODevice.WriteOnly))
        require(image.save(buffer, "PNG"))
        return bytes(buffer.data())

    def grid(self, *rect):
        return self.render(self.image.copy(*rect))

    def highlight(self, x, y):
        return self.render(self.image.copy(), (x, y))


class Windows:
    def __init__(self, owner):
        self.owner = owner
        self.user = c.WinDLL("user32")
        self.kernel = c.WinDLL("kernel32")
        self.win = Path(os.environ["SystemRoot"])
        self.enum = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def escape(self):
        return bool(self.user.GetAsyncKeyState(0x77) & 0x8000)  # F8

    def resolve(self, kind, value):
        if kind in ("url", "protocol"):
            return value
        if kind == "folder":
            if value not in FOLDERS:
                raise Denied("Invalid folder")
            root = Path.home()
            path = root if value == "home" else root / value.title()
        elif kind == "shortcut":
            # Only fixed, machine-wide Start Menu entries, never user .lnk files.
            root = Path(os.environ["ProgramData"]) / "Microsoft/Windows/Start Menu/Programs"
            path = root / value
            try:
                regular_file_info(path)
            except (OSError, ValueError):
                return None
        elif kind == "exe":
            root = self.win if value.startswith("System32/") else Path(os.environ["ProgramFiles"])
            path = root / value
        else:
            raise Denied("Unknown handler")
        if (not root.is_absolute() or not path.resolve().is_relative_to(root.resolve())
                or path.resolve() != path or not (path.is_dir() if kind == "folder" else path.is_file())):
            return None
        return str(path)

    def protocol_handler(self, target):
        """Ask Windows for the current association without activating it."""
        try:
            query = api(c.WinDLL("shlwapi"), "AssocQueryStringW", w.LONG, w.DWORD,
                        w.DWORD, w.LPCWSTR, w.LPCWSTR, w.LPWSTR, c.POINTER(w.DWORD))
            size = w.DWORD(32768)
            path = c.create_unicode_buffer(size.value)
            # ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE
            if query(0x1000, 2, target.partition(":")[0], "open", path, c.byref(size)) == 0:
                if Path(path.value).is_absolute():
                    return path.value
        except (AttributeError, OSError):
            pass
        return None

    def open(self, kind, target):
        try:
            if kind == "exe":
                subprocess.Popen([target], cwd=str(Path(target).parent), shell=False)
            else:
                os.startfile(target, "open")
            return True
        except OSError:
            return False

    def _clipboard(self, data=None):
        u, k = self.user, self.kernel
        lock = api(k, "GlobalLock", PTR, PTR)
        unlock = api(k, "GlobalUnlock", w.BOOL, PTR)
        require(api(u, "OpenClipboard", w.BOOL, w.HWND)(self.owner))
        try:
            if data is None:
                handle = require(api(u, "GetClipboardData", PTR, w.UINT)(13))
                size = api(k, "GlobalSize", SIZE, PTR)(handle)
                if not 2 <= size <= 16384:
                    raise Denied("Clipboard too large")
                address = require(lock(handle))
                try:
                    return c.wstring_at(address, size//2).partition("\0")[0]
                finally:
                    unlock(handle)
            raw = (data + "\0").encode("utf-16-le")
            handle = require(api(k, "GlobalAlloc", PTR, w.UINT, SIZE)(2, len(raw)))
            try:
                address = require(lock(handle))
                c.memmove(address, raw, len(raw))
                unlock(handle)
                require(u.EmptyClipboard())
                require(api(u, "SetClipboardData", PTR, w.UINT, PTR)(13, handle))
                handle = None  # ownership transferred
            finally:
                if handle:
                    api(k, "GlobalFree", PTR, PTR)(handle)
        finally:
            u.CloseClipboard()

    def read(self):
        return self._clipboard()

    def write(self, text):
        self._clipboard(text)

    def _pid(self, hwnd):
        pid = w.DWORD()
        require(api(self.user, "GetWindowThreadProcessId", w.DWORD, w.HWND,
                    c.POINTER(w.DWORD))(hwnd, c.byref(pid)))
        return pid.value

    def _class(self, hwnd):
        buf = c.create_unicode_buffer(256)
        require(api(self.user, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)(hwnd, buf, 256))
        return buf.value.casefold()

    def window(self, title, editor):
        import psutil
        u = self.user
        matches = []
        visible = api(u, "IsWindowVisible", w.BOOL, w.HWND)
        get_text = api(u, "GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)

        @self.enum
        def collect(hwnd, _):
            buf = c.create_unicode_buffer(512)
            if visible(hwnd) and get_text(hwnd, buf, 512) and buf.value == title:
                matches.append(hwnd)
            return True

        require(api(u, "EnumWindows", w.BOOL, self.enum, w.LPARAM)(collect, 0))
        if len(matches) != 1:
            raise Denied("Need one visible window with this exact title")
        hwnd = matches[0]
        pid = self._pid(hwnd)
        process = psutil.Process(pid)
        exe = Path(process.exe())
        if pid == os.getpid() or exe.name.lower() not in (
                "notepad.exe", "calc.exe", "calculatorapp.exe", "msedge.exe",
                "chrome.exe", "firefox.exe", "bilibili.exe"):
            raise Denied("Protected application")
        child = 0
        if editor:
            roots = [self.win.resolve(), (Path(os.environ["ProgramFiles"]) / "WindowsApps").resolve()]
            if (exe.name.lower() != "notepad.exe" or self._class(hwnd) != "notepad"
                    or not any(exe.resolve().is_relative_to(root) for root in roots)):
                raise Denied("Notepad editor required")
            editors = []

            @self.enum
            def find(handle, _):
                if visible(handle) and self._class(handle) in ("edit", "richeditd2dpt", "richedit50w"):
                    editors.append(handle)
                return True

            api(u, "EnumChildWindows", w.BOOL, w.HWND, self.enum, w.LPARAM)(hwnd, find, 0)
            if len(editors) != 1 or self._pid(editors[0]) != pid:
                raise Denied("No unique Notepad edit control")
            child = editors[0]
            if api(u, "GetWindowLongW", w.LONG, w.HWND, c.c_int)(child, -16) & 0x20:
                raise Denied("Password control")
        return hwnd, child, pid, process.create_time(), title

    def focus(self, window):
        require(api(self.user, "SetForegroundWindow", w.BOOL, w.HWND)(window[0]))

    def _send(self, hwnd, msg, wp, lp):
        result = SIZE()
        require(api(self.user, "SendMessageTimeoutW", w.LPARAM, w.HWND, w.UINT,
                    w.WPARAM, w.LPARAM, w.UINT, w.UINT, c.POINTER(SIZE))(
                        hwnd, msg, wp, lp, 2, 1000, c.byref(result)))

    def type_text(self, window, text, stopped):
        # Address the approved edit control, never the user's current keyboard focus.
        if stopped() or self.window(window[-1], True) != window or stopped():
            raise Denied("Stopped or changed editor")
        buf = c.create_unicode_buffer(text)
        self._send(window[1], 0x00C2, 1, c.addressof(buf))  # EM_REPLACESEL

    def click(self, window, x, y):
        if self._pid(window[1]) != window[2]:
            raise Denied("Changed editor")
        pos = x | (y << 16)
        self._send(window[1], 0x0201, 1, pos)
        self._send(window[1], 0x0202, 0, pos)

    def capture(self, window):
        """Request only the editor client area, avoiding unrelated windows."""
        from PySide6.QtGui import QImage
        if self.window(window[-1], True) != window:
            raise Denied("Changed editor")
        rect = w.RECT()
        require(api(self.user, "GetClientRect", w.BOOL, w.HWND, c.POINTER(w.RECT))(
            window[1], c.byref(rect)))
        width, height = rect.right, rect.bottom
        if not (40 <= width <= 4096 and 40 <= height <= 4096):
            raise Denied("Unsupported editor dimensions")
        gdi = c.WinDLL("gdi32")
        dc = require(api(gdi, "CreateCompatibleDC", PTR, PTR)(None))
        bitmap = old = None
        try:
            header = (w.DWORD * 10)(40, width, -height, 1 | (32 << 16))
            bits = PTR()
            bitmap = require(api(gdi, "CreateDIBSection", PTR, PTR, PTR, w.UINT,
                                 c.POINTER(PTR), PTR, w.DWORD)(
                                     dc, header, 0, c.byref(bits), None, 0))
            select = api(gdi, "SelectObject", PTR, PTR, PTR)
            old = require(select(dc, bitmap))
            self._send(window[1], 0x0318, dc, 0xC)  # WM_PRINTCLIENT
            gdi.GdiFlush()
            raw = c.string_at(bits, width * height * 4)
            if raw.count(raw[:4]) == width * height:
                raise Denied("Editor did not render a usable preview")
            return Screen(QImage(raw, width, height, QImage.Format_RGB32).copy())
        finally:
            if old:
                select(dc, old)
            if bitmap:
                api(gdi, "DeleteObject", w.BOOL, PTR)(bitmap)
            api(gdi, "DeleteDC", w.BOOL, PTR)(dc)
