"""Final-polish regressions: approval-dialog lifetime, the Windows
desktop guard logic (driven through fake Win32 DLLs so it runs on
every platform), panel actions, and first-run onboarding states.

The win_desktop tests exercise the real path-traversal / protected
-app / clipboard-size guards; only the OS boundary is faked.
"""
import ctypes
import os
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import isolate_profile, require_qt

require_qt()
import glass
import main
import panels
import task_engine
import win_desktop
import workers
from desktop import Denied

app = main.QApplication.instance() or main.QApplication([])


class ApprovalLifetimeTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)

    def make_worker(self, deadline=600):
        engine = task_engine.TaskEngine(deadline_seconds=deadline)
        engine.transition("RUNNING")
        return workers.ToolWorker([], [], 0, None, None, engine=engine)

    def test_ask_timeout_consumes_the_pending_sequence(self):
        worker = self.make_worker(deadline=0.05)
        seen = []
        worker.needs.connect(lambda text, preview: seen.append(worker._pending_seq))
        self.assertFalse(worker.ask("run?", None))
        self.assertEqual(seen, [1])
        self.assertIsNone(worker._pending_seq)
        self.assertFalse(worker.approved)

    def test_normal_approval_applies_and_wakes_worker(self):
        w = main.Window()
        self.addCleanup(w.close)
        worker = self.make_worker()
        w.tool_worker = worker
        worker._pending_seq = 5
        worker.needs.connect(w.approve_tool)
        with patch.object(main, "approval_dialog", return_value=True) as dialog:
            worker.needs.emit("x" * 600, None)
        self.assertTrue(worker.approved)
        self.assertTrue(worker.decision.is_set())
        self.assertIn("timeout_ms", dialog.call_args.kwargs)

    def test_stale_dialog_answer_cannot_approve_next_call(self):
        # The deadline passes while the dialog is open; the worker
        # consumed seq 5 and the next ask() is already pending as
        # seq 6.  A late "Yes" on the stale dialog must neither
        # approve nor wake the new approval.
        w = main.Window()
        self.addCleanup(w.close)
        worker = self.make_worker()
        w.tool_worker = worker
        worker._pending_seq = 5
        worker.needs.connect(w.approve_tool)

        def late_yes(*args, **kwargs):
            worker._pending_seq = 6  # next ask() already waiting
            return True

        with patch.object(main, "approval_dialog", side_effect=late_yes):
            worker.needs.emit("x" * 600, None)
        self.assertFalse(worker.approved)
        self.assertFalse(worker.decision.is_set())

    def test_no_pending_ask_shows_no_dialog(self):
        w = main.Window()
        self.addCleanup(w.close)
        worker = self.make_worker()
        w.tool_worker = worker
        worker._pending_seq = None
        worker.needs.connect(w.approve_tool)
        with patch.object(main, "approval_dialog") as dialog:
            worker.needs.emit("x" * 600, None)
        dialog.assert_not_called()

    def test_approval_dialog_auto_rejects_at_timeout(self):
        w = main.Window()
        self.addCleanup(w.close)
        started = time.monotonic()
        self.assertFalse(panels.approval_dialog(w, "allow?", timeout_ms=50))
        self.assertLess(time.monotonic() - started, 5)

    def test_confirm_auto_rejects_at_timeout(self):
        w = main.Window()
        self.addCleanup(w.close)
        started = time.monotonic()
        self.assertFalse(w.confirm("allow?", timeout_ms=50))
        self.assertLess(time.monotonic() - started, 5)


class GlassClearTests(unittest.TestCase):
    def test_clear_reports_each_outcome(self):
        api = Mock()
        api.DwmSetWindowAttribute.return_value = 0
        api.SetWindowCompositionAttribute.return_value = 1
        with patch.object(glass.sys, "platform", "win32"), \
                patch.object(ctypes, "WinDLL", create=True, return_value=api):
            self.assertEqual(glass.clear_native_glass(42), "cleared")
            data = api.DwmSetWindowAttribute.call_args.args[2]._obj
            self.assertEqual(data.value, glass.DWMSBT_NONE)
            api.DwmSetWindowAttribute.return_value = -1
            api.SetWindowCompositionAttribute.return_value = 0
            self.assertTrue(glass.clear_native_glass(42).startswith("unavailable:"))
            api.DwmSetWindowAttribute.side_effect = OSError("gone")
            api.SetWindowCompositionAttribute.side_effect = AttributeError("gone")
            self.assertTrue(glass.clear_native_glass(42).startswith("unavailable:"))
            self.assertEqual(glass.clear_native_glass(0),
                             "unavailable: invalid HWND")
        with patch.object(glass.sys, "platform", "linux"):
            self.assertEqual(glass.clear_native_glass(42),
                             "unavailable: not Windows")


class FakeFn:
    """A Win32 function stand-in: argtypes/restype are settable."""

    def __init__(self, impl=None):
        self.impl = impl or (lambda *args: 1)
        self.calls = []
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.calls.append(args)
        return self.impl(*args)


class FakeDLL:
    def __init__(self, **fns):
        self._fns = {name: (fn if isinstance(fn, FakeFn) else FakeFn(fn))
                     for name, fn in fns.items()}

    def __getattr__(self, name):
        return self._fns.setdefault(name, FakeFn())


class WinDesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.win_root = self.root / "Windows"
        self.program_data = self.root / "ProgramData"
        self.program_files = self.root / "Program Files"
        for path in (self.home / "Desktop", self.home / "Documents",
                     self.win_root / "System32",
                     self.program_data / "Microsoft/Windows/Start Menu/Programs",
                     self.program_files / "App"):
            path.mkdir(parents=True)
        (self.win_root / "System32" / "notepad.exe").write_bytes(b"MZ")
        (self.program_files / "App" / "app.exe").write_bytes(b"MZ")
        (self.root / "evil.exe").write_bytes(b"MZ")
        self.dlls = {"user32": FakeDLL(), "kernel32": FakeDLL(),
                     "gdi32": FakeDLL(), "shlwapi": FakeDLL()}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "SystemRoot": str(self.win_root),
            "ProgramData": str(self.program_data),
            "ProgramFiles": str(self.program_files),
            "HOME": str(self.home), "USERPROFILE": str(self.home)}))
        self.stack.enter_context(patch.object(
            ctypes, "WinDLL", create=True,
            side_effect=lambda name: self.dlls[name]))
        self.stack.enter_context(patch.object(
            ctypes, "WINFUNCTYPE", create=True,
            side_effect=lambda *types: (lambda fn: fn)))
        self.win = win_desktop.Windows(owner=7)

    # -- Screen / helpers -------------------------------------------------
    def test_screen_render_grid_highlight_fingerprint(self):
        from PySide6.QtGui import QImage
        image = QImage(160, 120, QImage.Format_RGB32)
        image.fill(0xFF204060)
        screen = win_desktop.Screen(image)
        self.assertEqual((screen.width, screen.height), (160, 120))
        grid = screen.grid()
        self.assertTrue(grid.startswith(b"\x89PNG"))
        self.assertTrue(screen.highlight(40, 40).startswith(b"\x89PNG"))
        self.assertNotEqual(grid, screen.highlight(40, 40))
        other = QImage(160, 120, QImage.Format_RGB32)
        other.fill(0xFF000000)
        self.assertNotEqual(screen.fingerprint,
                            win_desktop.Screen(other).fingerprint)
        cropped = screen.grid(0, 0, 80, 60)
        self.assertTrue(cropped.startswith(b"\x89PNG"))

    def test_require_and_api(self):
        self.assertEqual(win_desktop.require(3), 3)
        with self.assertRaises(Denied):
            win_desktop.require(0)
        fn = win_desktop.api(self.dlls["user32"], "GetAsyncKeyState",
                             ctypes.c_short, ctypes.c_int)
        self.assertEqual(fn.restype, ctypes.c_short)
        self.assertEqual(fn.argtypes, (ctypes.c_int,))

    def test_escape_reads_f8(self):
        self.dlls["user32"]._fns["GetAsyncKeyState"] = FakeFn(lambda vk: 0x8000)
        self.assertTrue(self.win.escape())
        self.assertEqual(
            self.dlls["user32"]._fns["GetAsyncKeyState"].calls, [(0x77,)])
        self.dlls["user32"]._fns["GetAsyncKeyState"] = FakeFn(lambda vk: 0)
        self.assertFalse(self.win.escape())

    # -- resolve(): the path-traversal guard ------------------------------
    def test_resolve_known_targets(self):
        self.assertEqual(self.win.resolve("url", "https://example.com"),
                         "https://example.com")
        self.assertEqual(self.win.resolve("protocol", "ms-settings:"),
                         "ms-settings:")
        self.assertEqual(self.win.resolve("folder", "home"), str(self.home))
        self.assertEqual(self.win.resolve("folder", "desktop"),
                         str(self.home / "Desktop"))
        self.assertEqual(self.win.resolve("exe", "System32/notepad.exe"),
                         str(self.win_root / "System32" / "notepad.exe"))
        self.assertEqual(self.win.resolve("exe", "App/app.exe"),
                         str(self.program_files / "App" / "app.exe"))
        shortcut = (self.program_data
                    / "Microsoft/Windows/Start Menu/Programs/app.lnk")
        shortcut.write_bytes(b"lnk")
        self.assertEqual(self.win.resolve("shortcut", "app.lnk"),
                         str(shortcut))

    def test_resolve_rejects_escape_and_unknown(self):
        with self.assertRaises(Denied):
            self.win.resolve("folder", "system32")
        with self.assertRaises(Denied):
            self.win.resolve("registry", "x")
        # Traversal out of the allowed root, even to a real file.
        self.assertIsNone(self.win.resolve("exe", "System32/../../evil.exe"))
        self.assertIsNone(self.win.resolve("exe", "../evil.exe"))
        self.assertIsNone(self.win.resolve("shortcut", "../../../../evil.exe"))
        self.assertIsNone(self.win.resolve("shortcut", "missing.lnk"))
        self.assertIsNone(self.win.resolve("exe", "App/missing.exe"))
        self.assertIsNone(self.win.resolve("folder", "pictures"))

    def test_resolve_rejects_symlink_escape(self):
        link = self.program_files / "App" / "linked.exe"
        try:
            link.symlink_to(self.root / "evil.exe")
        except (NotImplementedError, OSError) as exc:
            self.skipTest(str(exc))
        self.assertIsNone(self.win.resolve("exe", "App/linked.exe"))

    # -- protocol handler / open ------------------------------------------
    def test_protocol_handler(self):
        exe = str(self.program_files / "App" / "app.exe")

        def assoc(flags, kind, scheme, verb, buf, size):
            self.assertEqual((flags, kind, scheme, verb),
                             (0x1000, 2, "https", "open"))
            buf.value = exe
            return 0
        self.dlls["shlwapi"]._fns["AssocQueryStringW"] = FakeFn(assoc)
        self.assertEqual(self.win.protocol_handler("https://example.com"), exe)
        self.dlls["shlwapi"]._fns["AssocQueryStringW"] = FakeFn(
            lambda *a: 1)
        self.assertIsNone(self.win.protocol_handler("https://example.com"))

        def relative(flags, kind, scheme, verb, buf, size):
            buf.value = "relative.exe"
            return 0
        self.dlls["shlwapi"]._fns["AssocQueryStringW"] = FakeFn(relative)
        self.assertIsNone(self.win.protocol_handler("https://example.com"))
        with patch.object(ctypes, "WinDLL", create=True,
                          side_effect=OSError("no dll")):
            self.assertIsNone(self.win.protocol_handler("https://example.com"))

    def test_open_exe_and_other(self):
        with patch.object(win_desktop.subprocess, "Popen") as popen:
            self.assertTrue(self.win.open("exe", "C:/App/app.exe"))
            args, kwargs = popen.call_args
            self.assertEqual(args, (["C:/App/app.exe"],))
            self.assertEqual(Path(kwargs["cwd"]), Path("C:/App"))
            self.assertFalse(kwargs["shell"])
        with patch.object(os, "startfile", create=True) as startfile:
            self.assertTrue(self.win.open("folder", "C:/Users"))
            startfile.assert_called_once_with("C:/Users", "open")
        with patch.object(os, "startfile", create=True,
                          side_effect=OSError("refused")):
            self.assertFalse(self.win.open("url", "https://example.com"))

    # -- clipboard ----------------------------------------------------------
    def clipboard_dlls(self, *, size=None, text="hello", set_ok=True):
        # CF_UNICODETEXT is UTF-16; on POSIX wchar_t is 4 bytes, so
        # model the Windows buffer + wstring_at semantics explicitly.
        buffer = ctypes.create_string_buffer(
            text.encode("utf-16-le") + b"\0\0", 128)
        self.stack.enter_context(patch.object(
            ctypes, "wstring_at",
            side_effect=lambda addr, n: ctypes.string_at(
                addr, n * 2).decode("utf-16-le")))
        user, kernel = self.dlls["user32"], self.dlls["kernel32"]
        user._fns.update({
            "OpenClipboard": FakeFn(lambda owner: 1),
            "GetClipboardData": FakeFn(lambda fmt: 1234),
            "EmptyClipboard": FakeFn(lambda: 1),
            "SetClipboardData": FakeFn(
                lambda fmt, handle: handle if set_ok else 0),
            "CloseClipboard": FakeFn(lambda: 1),
        })
        kernel._fns.update({
            "GlobalSize": FakeFn(
                lambda handle: size if size is not None
                else (len(text) + 1) * 2),
            "GlobalLock": FakeFn(lambda handle: ctypes.addressof(buffer)),
            "GlobalUnlock": FakeFn(lambda handle: 1),
            "GlobalAlloc": FakeFn(lambda flags, n: ctypes.addressof(buffer)),
            "GlobalFree": FakeFn(lambda handle: 0),
        })
        return buffer

    def test_clipboard_read_write_roundtrip(self):
        buffer = self.clipboard_dlls()
        self.assertEqual(self.win.read(), "hello")
        self.assertEqual(
            self.dlls["user32"]._fns["CloseClipboard"].calls, [()])
        self.win.write("world")
        self.assertEqual(
            buffer.raw[:12].decode("utf-16-le").partition("\0")[0], "world")
        # Ownership transferred: the handle must not be freed.
        self.assertEqual(self.dlls["kernel32"]._fns["GlobalFree"].calls, [])

    def test_clipboard_guards(self):
        self.clipboard_dlls(size=20000)
        with self.assertRaises(Denied):
            self.win.read()
        # Clipboard is closed even when the guard fires.
        self.assertEqual(
            len(self.dlls["user32"]._fns["CloseClipboard"].calls), 1)
        self.clipboard_dlls(set_ok=False)
        with self.assertRaises(Denied):
            self.win.write("world")
        self.assertEqual(
            len(self.dlls["kernel32"]._fns["GlobalFree"].calls), 1)
        self.clipboard_dlls()
        self.dlls["user32"]._fns["GetClipboardData"] = FakeFn(lambda fmt: 0)
        with self.assertRaises(Denied):
            self.win.read()

    # -- window identification ---------------------------------------------
    def window_dlls(self, *, titles, classes=None, children=(),
                    pids=None, style=0):
        classes = classes or {}
        pids = pids or {}
        user = self.dlls["user32"]

        def enum_windows(collect, _):
            for hwnd in titles:
                collect(hwnd, 0)
            return 1

        def get_text(hwnd, buf, size):
            buf.value = titles.get(hwnd, "")
            return len(buf.value)

        def get_pid(hwnd, pid_ptr):
            pid_ptr._obj.value = pids.get(hwnd, 4242)
            return 1

        def get_class(hwnd, buf, size):
            buf.value = classes.get(hwnd, "")
            return len(buf.value)

        def enum_children(hwnd, find, _):
            for child in children:
                find(child, 0)
            return 1
        user._fns.update({
            "EnumWindows": FakeFn(enum_windows),
            "IsWindowVisible": FakeFn(lambda hwnd: 1),
            "GetWindowTextW": FakeFn(get_text),
            "GetWindowThreadProcessId": FakeFn(get_pid),
            "GetClassNameW": FakeFn(get_class),
            "EnumChildWindows": FakeFn(enum_children),
            "GetWindowLongW": FakeFn(lambda hwnd, index: style),
            "SetForegroundWindow": FakeFn(lambda hwnd: 1),
            "SendMessageTimeoutW": FakeFn(lambda *a: 1),
        })

    @contextmanager
    def fake_process(self, exe_name="notepad.exe", pid=4242):
        exe = self.win_root / "System32" / exe_name
        if not exe.exists():
            exe.write_bytes(b"MZ")
        process = Mock()
        process.exe.return_value = str(exe)
        process.create_time.return_value = 123.0
        with patch("psutil.Process", return_value=process):
            yield process

    def test_window_requires_exactly_one_match(self):
        self.window_dlls(titles={11: "Other"})
        with self.assertRaises(Denied):
            self.win.window("Notes", False)
        self.window_dlls(titles={11: "Notes", 12: "Notes"})
        with self.assertRaises(Denied):
            self.win.window("Notes", False)

    def test_window_rejects_protected_and_own_process(self):
        self.window_dlls(titles={11: "Notes"})
        with self.fake_process("evil.exe"):
            with self.assertRaises(Denied):
                self.win.window("Notes", False)
        self.window_dlls(titles={11: "Notes"}, pids={11: os.getpid()})
        with self.fake_process("notepad.exe"):
            with self.assertRaises(Denied):
                self.win.window("Notes", False)

    def test_window_editor_happy_path_and_focus(self):
        self.window_dlls(titles={11: "Notes"},
                         classes={11: "Notepad", 21: "Edit"},
                         children=(21,))
        with self.fake_process():
            window = self.win.window("Notes", True)
        self.assertEqual(window, (11, 21, 4242, 123.0, "Notes"))
        self.win.focus(window)
        self.assertEqual(
            self.dlls["user32"]._fns["SetForegroundWindow"].calls, [(11,)])

    def test_window_editor_guards(self):
        # Wrong top-level class.
        self.window_dlls(titles={11: "Notes"},
                         classes={11: "Chrome_WidgetWin_1", 21: "Edit"},
                         children=(21,))
        with self.fake_process():
            with self.assertRaises(Denied):
                self.win.window("Notes", True)
        # Two edit controls: ambiguous target.
        self.window_dlls(titles={11: "Notes"},
                         classes={11: "Notepad", 21: "Edit", 22: "Edit"},
                         children=(21, 22))
        with self.fake_process():
            with self.assertRaises(Denied):
                self.win.window("Notes", True)
        # Edit control owned by another process.
        self.window_dlls(titles={11: "Notes"},
                         classes={11: "Notepad", 21: "Edit"},
                         children=(21,), pids={11: 4242, 21: 9999})
        with self.fake_process():
            with self.assertRaises(Denied):
                self.win.window("Notes", True)
        # Password-style edit control.
        self.window_dlls(titles={11: "Notes"},
                         classes={11: "Notepad", 21: "Edit"},
                         children=(21,), style=0x20)
        with self.fake_process():
            with self.assertRaises(Denied):
                self.win.window("Notes", True)

    def test_type_text_and_click_address_the_approved_control(self):
        window = (11, 21, 4242, 123.0, "Notes")
        self.window_dlls(titles={11: "Notes"})
        with patch.object(self.win, "window", return_value=window):
            self.win.type_text(window, "hello", lambda: False)
        send = self.dlls["user32"]._fns["SendMessageTimeoutW"]
        self.assertEqual(send.calls[-1][:4], (21, 0x00C2, 1, send.calls[-1][3]))
        with patch.object(self.win, "window", return_value=window):
            with self.assertRaises(Denied):
                self.win.type_text(window, "hello", lambda: True)
        changed = (11, 99, 4242, 123.0, "Notes")
        with patch.object(self.win, "window", return_value=changed):
            with self.assertRaises(Denied):
                self.win.type_text(window, "hello", lambda: False)
        self.win.click(window, 30, 40)
        down, up = send.calls[-2], send.calls[-1]
        self.assertEqual((down[0], down[1], down[2]), (21, 0x0201, 1))
        self.assertEqual((up[0], up[1], up[2]), (21, 0x0202, 0))
        self.assertEqual(down[3], 30 | (40 << 16))
        self.window_dlls(titles={11: "Notes"}, pids={21: 9999})
        with self.assertRaises(Denied):
            self.win.click(window, 1, 1)

    def test_capture_guards_and_happy_path(self):
        window = (11, 21, 4242, 123.0, "Notes")
        rect_size = [40, 40]

        def client_rect(hwnd, rect_ptr):
            rect_ptr._obj.right, rect_ptr._obj.bottom = rect_size
            return 1
        self.dlls["user32"]._fns["GetClientRect"] = FakeFn(client_rect)
        self.dlls["user32"]._fns["SendMessageTimeoutW"] = FakeFn(lambda *a: 1)
        pixels = ctypes.create_string_buffer(
            bytes(range(256)) * 25, 40 * 40 * 4)

        def create_dib(dc, header, usage, bits_ptr, section, offset):
            ctypes.cast(bits_ptr, ctypes.POINTER(ctypes.c_void_p)
                        ).contents.value = ctypes.addressof(pixels)
            return 555
        gdi = self.dlls["gdi32"]
        gdi._fns.update({
            "CreateCompatibleDC": FakeFn(lambda dc: 444),
            "CreateDIBSection": FakeFn(create_dib),
            "SelectObject": FakeFn(lambda dc, obj: 333),
            "DeleteObject": FakeFn(lambda obj: 1),
            "DeleteDC": FakeFn(lambda dc: 1),
            "GdiFlush": FakeFn(lambda: 1),
        })
        with patch.object(self.win, "window", return_value=window):
            screen = self.win.capture(window)
        self.assertEqual((screen.width, screen.height), (40, 40))
        self.assertEqual(gdi._fns["DeleteObject"].calls, [(555,)])
        self.assertEqual(gdi._fns["DeleteDC"].calls, [(444,)])
        # Uniform pixels mean the editor did not render: refuse.
        ctypes.memset(pixels, 0, 40 * 40 * 4)
        with patch.object(self.win, "window", return_value=window):
            with self.assertRaises(Denied):
                self.win.capture(window)
        # Unsupported dimensions.
        rect_size[:] = [10, 40]
        with patch.object(self.win, "window", return_value=window):
            with self.assertRaises(Denied):
                self.win.capture(window)
        # Changed editor.
        with patch.object(self.win, "window",
                          return_value=(11, 99, 4242, 123.0, "Notes")):
            with self.assertRaises(Denied):
                self.win.capture(window)


class PanelActionTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)
        self.w = main.Window()
        self.addCleanup(self.w.close)

    def test_mcp_panel_add_toggle_remove(self):
        panel = main.McpPanel(self.w)
        self.assertEqual(panel.notice.text(), panel.words["no_servers"])
        panel.name.setText("demo")
        panel.command.setText("python")
        panel.args.setPlainText("server.py\n--flag")
        panel.add_server()
        self.assertIn("demo", self.w.mcp_config.servers)
        self.assertTrue(self.w.mcp_config.servers["demo"]["enabled"])
        self.assertEqual(panel.current(), "demo")
        panel.toggle_server()
        self.assertFalse(self.w.mcp_config.servers["demo"]["enabled"])
        panel.toggle_server()
        self.assertTrue(self.w.mcp_config.servers["demo"]["enabled"])
        panel.remove_server()
        self.assertNotIn("demo", self.w.mcp_config.servers)
        panel.remove_server()  # nothing selected: no-op, no crash

    def test_mcp_panel_test_server_paths(self):
        panel = main.McpPanel(self.w)
        panel.name.setText("demo")
        panel.command.setText("")  # invalid: review must refuse
        panel.test_server()
        self.assertIsNone(panel.worker)
        self.assertIn(panel.words["failed"], panel.notice.text())
        panel.command.setText("python")
        panel.args.setPlainText("server.py")
        with patch.object(panels, "approval_dialog", return_value=False):
            panel.test_server()
        self.assertIsNone(panel.worker)  # declined: never started
        fake_client = Mock()
        fake_client.review.return_value = "python server.py"
        fake_client.tools = [{"name": "echo"}, {"name": "ping"}]
        with patch("mcp.McpClient", return_value=fake_client), \
                patch.object(panels, "approval_dialog", return_value=True):
            panel.test_server()
            self.assertIsNotNone(panel.worker)
            self.assertFalse(panel.name.isEnabled())
            self.assertTrue(panel.worker.wait(5000))
            app.processEvents()
        self.assertIsNone(panel.worker)
        self.assertEqual(panel.notice.text(), "OK · echo, ping")
        self.assertTrue(panel.name.isEnabled())
        fake_client.start.assert_called_once()
        fake_client.close.assert_called_once()

    def test_mcp_panel_test_done_error_and_reject(self):
        panel = main.McpPanel(self.w)
        worker = Mock()
        worker.cancel = threading.Event()
        worker.error = "boom"
        worker.tools = []
        panel.worker = worker
        panel.test_done()
        self.assertIn("boom", panel.notice.text())
        worker = Mock()
        worker.cancel = threading.Event()
        panel.worker = worker
        panel.reject()  # cancels the test instead of closing
        self.assertTrue(worker.cancel.is_set())
        panel.worker = None
        panel.reject()
        self.assertEqual(panel.result(), panels.QDialog.Rejected)

    def test_desktop_panel_enable_and_clear(self):
        self.w.computer.log.commit(["one", "two"])
        panel = main.DesktopPanel(self.w)
        self.assertEqual(panel.entries.count(), 2)
        panel.enable(True)
        self.assertTrue(self.w.computer.enabled)
        self.assertTrue(self.w.desktopButton.text().startswith("● "))
        panel.enable(False)
        self.assertFalse(self.w.computer.enabled)
        panel.clear()
        self.assertEqual(panel.entries.count(), 0)
        self.assertEqual(self.w.computer.log.data, [])

    def test_task_panel_refresh_select_clear(self):
        panel = main.TaskPanel(self.w)
        self.assertEqual(panel.detail.toPlainText(), panel.words["task_empty"])
        self.w.task_history.append(
            {"state": "PARTIAL", "calls": 2,
             "events": [{"t": 0.5, "kind": "call", "detail": "calculate"}],
             "counts": {"admitted": 2, "ok": 1, "failed": 0, "denied": 1}},
            started=1000.0, ended=1005.0)
        panel.refresh()
        self.assertEqual(panel.entries.count(), 1)
        detail = panel.detail.toPlainText()
        self.assertIn("admitted 2 · ok 1 · failed 0 · denied 1", detail)
        self.assertIn("call · calculate", detail)
        panel.select(99)  # out of range: keeps current detail
        self.assertEqual(panel.detail.toPlainText(), detail)
        panel.clear()
        self.assertEqual(panel.entries.count(), 0)
        self.assertEqual(self.w.task_history.records, [])

    def test_memory_panel_entry_lifecycle(self):
        store = self.w.memory
        store.remember("I like oolong tea", "chat1")
        store.remember("I live in Tokyo", "chat1")
        panel = main.MemoryPanel(self.w)
        self.assertEqual(panel.entries.count(), 2)
        panel.query.setText("oolong")
        panel.refresh()
        self.assertEqual(panel.entries.count(), 1)
        panel.query.clear()
        panel.refresh()
        self.assertEqual(panel.entries.count(), 2)
        # Pin, expiry, edit, remove through the panel actions.
        entry = panel._current()
        panel.toggle_pin(True)
        pinned_entry = next(e for e in store.entries if e["id"] == entry["id"])
        self.assertTrue(pinned_entry.get("pinned"))
        panel.expiry.setCurrentIndex(1)  # 7 days; fires change_expiry
        entry = next(e for e in store.entries if e["id"] == entry["id"])
        self.assertIn("expires", entry)
        panel.editor.setPlainText("I like jasmine tea")
        panel.update_entry()
        self.assertTrue(any("jasmine" in e["text"] for e in store.entries))
        panel.remove()
        self.assertEqual(len(store.entries), 1)
        # Expired entries purge; unexpired stay.
        store.set_expiry(store.entries[0]["id"], 7)
        store.entries[0]["expires"] = "2000-01-01T00:00:00+00:00"
        store.file.commit(store.entries)
        panel.refresh()
        self.assertTrue(panel.purge.isEnabled())
        panel.purge_expired()
        self.assertEqual(store.entries, [])
        # Enable/semantic toggles round-trip through the store.
        panel.enable(False)
        self.assertFalse(store.enabled)
        panel.enable(True)
        self.assertTrue(store.enabled)
        panel.change_semantic(True)
        self.assertTrue(store.semantic)
        panel.change_semantic(False)
        self.assertFalse(store.semantic)
        # Clear needs confirmation.
        store.remember("keep me", "chat1")
        panel.refresh()
        with patch.object(self.w, "confirm", return_value=False):
            panel.clear_all()
        self.assertEqual(len(store.entries), 1)
        with patch.object(self.w, "confirm", return_value=True):
            panel.clear_all()
        self.assertEqual(store.entries, [])

    def test_memory_panel_pull_embed_hands_off_to_window(self):
        panel = main.MemoryPanel(self.w)
        with patch.object(self.w, "confirmPull") as pull:
            panel.pull_embed()
        pull.assert_called_once()
        self.assertEqual(panel.result(), panels.QDialog.Accepted)

    def test_search_panel_library_lifecycle(self):
        folder = Path(main.STORE).parent / "notes"
        folder.mkdir()
        (folder / "note.md").write_text("coffee notes", encoding="utf8")
        panel = main.SearchPanel(self.w)

        def finish():
            self.assertTrue(panel.worker.wait(5000))
            app.processEvents()
            self.assertIsNone(panel.worker, panel.notice.text())

        with patch.object(main.QFileDialog, "getExistingDirectory",
                          return_value=str(folder)):
            panel.choose_folder()
            finish()
        panel.query.setText("coffee")
        panel.run_query()
        finish()
        self.assertEqual(panel.results.count(), 1)
        with patch.object(self.w, "insert_attachment") as insert:
            panel.insert_snippet()
        insert.assert_called_once()
        self.assertIn("coffee notes", insert.call_args.args[0])
        # Create / rename / switch / delete a second library.
        with patch.object(panels.QInputDialog, "getText",
                          return_value=("work", True)):
            panel.create_library()
        names = [lib["name"] for lib in panel.index.libraries()]
        self.assertIn("work", names)
        with patch.object(panels.QInputDialog, "getText",
                          return_value=("renamed", True)):
            panel.rename_current()
        names = [lib["name"] for lib in panel.index.libraries()]
        self.assertIn("renamed", names)
        panel.library.setCurrentIndex(0)  # switch back to default
        app.processEvents()
        self.assertEqual(panel.index.active_id,
                         panel.index.libraries()[0]["id"])
        # Delete is confirm-gated.
        panel.library.setCurrentIndex(1)
        app.processEvents()
        with patch.object(self.w, "confirm", return_value=False):
            panel.delete_current()
        self.assertEqual(len(panel.index.libraries()), 2)
        with patch.object(self.w, "confirm", return_value=True):
            panel.delete_current()
        self.assertEqual(len(panel.index.libraries()), 1)
        # Cancelled name prompt creates nothing.
        with patch.object(panels.QInputDialog, "getText",
                          return_value=("", False)):
            panel.create_library()
        self.assertEqual(len(panel.index.libraries()), 1)

    def test_search_panel_reject_cancels_worker(self):
        panel = main.SearchPanel(self.w)
        worker = Mock()
        panel.worker = worker
        panel.reject()
        self.assertTrue(panel.closing)
        worker.requestInterruption.assert_called_once()
        panel.worker = None
        panel.reject()
        self.assertEqual(panel.result(), panels.QDialog.Rejected)


class OnboardingStateTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)
        self.w = main.Window()
        self.addCleanup(self.w.close)

    def test_setup_button_and_placeholder_follow_state(self):
        w = self.w
        w.show()
        for connected, has_models, visible in (
                (None, None, False), (False, None, True),
                (True, None, False), (True, False, True),
                (True, True, False)):
            w.connected, w.hasLocalModels = connected, has_models
            w.updateSetupButton()
            w.updatePlaceholder()
            self.assertEqual(w.install.isVisible(), visible,
                             (connected, has_models))
        w.connected, w.hasLocalModels = True, False
        w.updateSetupButton()
        self.assertEqual(w.install.text(), w.words["guide_get_model"])
        w.connected, w.hasLocalModels = False, None
        w.updateSetupButton()
        self.assertEqual(w.install.text(), w.extra["install_ollama"])
        w.updatePlaceholder()
        self.assertIn(w.extra["not_connected"],
                      w.chat.placeholderText())
        w.connected, w.hasLocalModels = True, True
        w.updatePlaceholder()
        self.assertIn(w.extra["start_new_chat"], w.chat.placeholderText())
        self.assertEqual(w.chat.empty_title, w.t["new_chat"])

    def test_connection_status_never_claims_ready_early(self):
        w = self.w
        w.hasLocalModels = None
        w.connection(True)
        self.assertNotEqual(w.status.text(), w.extra["no_model"])
        w.hasLocalModels = False
        w.connection(True)
        self.assertEqual(w.status.text(), w.extra["no_model"])
        w.connection(False)
        self.assertEqual(w.status.text(), w.extra["not_connected"])
        self.assertTrue(w.check.isVisible() or not w.isVisible())

    def test_guide_routes_by_state(self):
        w = self.w
        w.connected, w.hasLocalModels = True, False
        with patch.object(w, "open_catalog") as catalog:
            w.guide()
        catalog.assert_called_once()
        w.connected, w.hasLocalModels = False, None
        with patch.object(main.sys, "platform", "win32"), \
                patch.object(w, "maybe_bootstrap") as bootstrap:
            w.guide()
        bootstrap.assert_called_once_with(force=True)
        with patch.object(main.sys, "platform", "linux"), \
                patch.object(w, "confirm", return_value=False), \
                patch.object(main.QDesktopServices, "openUrl") as open_url:
            w.guide()
        open_url.assert_not_called()
        with patch.object(main.sys, "platform", "linux"), \
                patch.object(w, "confirm", return_value=True), \
                patch.object(main.QDesktopServices, "openUrl") as open_url:
            w.guide()
        open_url.assert_called_once()
        self.assertIn("ollama.com/download",
                      open_url.call_args.args[0].toString())


class ModelClientTests(unittest.TestCase):
    def test_disabled_client_never_sends(self):
        import model_client
        client = model_client.OpenAICompatibleClient()
        self.assertFalse(client.enabled)
        self.assertFalse(client.is_local)
        for call in (lambda: client.chat_once("m", [{"role": "user"}]),
                     lambda: client.stream_chat({"model": "m"}),
                     lambda: client.capabilities("m"),
                     lambda: client.embed("m", ["x"]),
                     lambda: client.generate("m", "p"),
                     lambda: client.list_models(),
                     lambda: client.delete_model("m")):
            with self.assertRaises(model_client.ModelUnavailable):
                call()

    def test_ollama_client_validation(self):
        import model_client
        transport = Mock()
        client = model_client.OllamaClient(transport)
        with self.assertRaises(model_client.ModelUnavailable):
            client.chat_once("", [{"role": "user", "content": "x"}])
        with self.assertRaises(model_client.ModelUnavailable):
            client.chat_once("m", [])
        transport.chat_once.return_value = {"message": {"content": 3}}
        with self.assertRaises(model_client.ModelUnavailable):
            client.chat_once("m", [{"role": "user", "content": "x"}])
        transport.chat_once.return_value = {"message": {"content": "hi"}}
        self.assertEqual(
            client.chat_once("m", [{"role": "user", "content": "x"}]), "hi")
        with self.assertRaises(model_client.ModelUnavailable):
            client.stream_chat("not-a-dict")
        with self.assertRaises(model_client.ModelUnavailable):
            client.embed("m", [])
        with self.assertRaises(model_client.ModelUnavailable):
            client.embed("m", [1])
        transport.embed.return_value = [[0.1]]
        with self.assertRaises(model_client.ModelUnavailable):
            client.embed("m", ["a", "b"])
        transport.embed.return_value = [[0.1], [0.2]]
        self.assertEqual(client.embed("m", ["a", "b"]), [[0.1], [0.2]])
        client.capabilities("m")
        client.generate("m", "p")
        client.list_models()
        client.delete_model("m")
        transport.capabilities.assert_called_once_with("m", timeout=5)
        transport.delete_model.assert_called_once_with("m")

    def test_core_transport_payloads_and_local_only_guard(self):
        import core
        import model_client
        transport = model_client._CoreTransport()
        reply = Mock()
        reply.json.return_value = {"message": {"content": "ok"},
                                   "embeddings": [[1.0]],
                                   "response": "{}"}
        request = MagicMock()
        request.return_value.__enter__.return_value = reply
        with patch.object(core, "local_request", request), \
                patch.object(core, "require_local_model") as require:
            transport.chat_once("m:7b", [{"role": "user"}],
                                tools=[{"type": "function"}],
                                options={"temperature": 0})
            payload = request.call_args.kwargs["json"]
            self.assertEqual(payload["tools"], [{"type": "function"}])
            self.assertEqual(payload["options"], {"temperature": 0})
            self.assertFalse(payload["stream"])
            self.assertEqual(transport.embed("m:7b", ["x"]), [[1.0]])
            self.assertEqual(
                transport.generate("m:7b", "p", images=["AA"]), "{}")
            self.assertIn("images", request.call_args.kwargs["json"])
            transport.delete_model("m:7b")
            self.assertEqual(request.call_args.args[:2],
                             ("DELETE", "/api/delete"))
            require.assert_called()
        with patch.object(core, "local_request", request):
            with self.assertRaises(core.LocalModelError):
                transport.chat_once("big:cloud", [{"role": "user"}])
        with patch.object(core, "stream", return_value=iter([1])) as stream, \
                patch.object(core, "model_capabilities",
                             return_value={"tools"}) as caps, \
                patch.object(core, "models", return_value=["m:7b"]):
            self.assertEqual(list(transport.stream_chat({"model": "m"})), [1])
            self.assertEqual(transport.capabilities("m"), {"tools"})
            self.assertEqual(transport.list_models(), ["m:7b"])
            stream.assert_called_once()
            caps.assert_called_once_with("m", timeout=5)


class WebPinnedGetTests(unittest.TestCase):
    def fake_stack(self, *, status=200, body=b"hello", headers=None):
        import web
        raw = Mock()
        tls = Mock()
        context = Mock()
        context.wrap_socket.return_value = tls
        response = Mock()
        response.status = status
        response.read.return_value = body
        response.getheaders.return_value = list((headers or {}).items())
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        conn = Mock()
        conn.getresponse.return_value = response
        stack = ExitStack()
        stack.enter_context(patch.object(
            web.socket, "create_connection", return_value=raw))
        stack.enter_context(patch.object(
            web.ssl, "create_default_context", return_value=context))
        stack.enter_context(patch.object(
            web.http.client, "HTTPConnection", return_value=conn))
        return stack, raw, tls, context, conn

    def test_pinned_get_connects_to_ip_with_sni_and_host(self):
        import web
        stack, raw, tls, context, conn = self.fake_stack(
            headers={"Content-Type": "text/html"})
        with stack:
            status, headers, body = web._pinned_get(
                "93.184.216.34", "example.com", 443, "/path", None,
                time.monotonic() + 30)
        self.assertEqual((status, body), (200, b"hello"))
        self.assertEqual(headers, {"content-type": "text/html"})
        # TLS SNI/cert name is the hostname, socket target is the IP.
        self.assertEqual(context.wrap_socket.call_args.kwargs["server_hostname"],
                         "example.com")
        request = conn.request.call_args
        self.assertEqual(request.args[:2], ("GET", "/path"))
        self.assertEqual(request.kwargs["headers"]["Host"], "example.com")
        conn.close.assert_called_once()

    def test_pinned_get_deadline_and_handshake_failure(self):
        import web
        with self.assertRaises(web.WebError):
            web._pinned_get("93.184.216.34", "example.com", 443, "/",
                            None, time.monotonic() - 1)
        stack, raw, tls, context, conn = self.fake_stack()
        context.wrap_socket.side_effect = OSError("handshake")
        with stack:
            with self.assertRaises(OSError):
                web._pinned_get("93.184.216.34", "example.com", 443, "/",
                                None, time.monotonic() + 30)
        raw.close.assert_called_once()

    def test_pinned_get_ipv6_host_header(self):
        import web
        stack, raw, tls, context, conn = self.fake_stack()
        with stack:
            web._pinned_get("2606:2800:220:1:248:1893:25c8:1946",
                            "2606:2800:220:1:248:1893:25c8:1946", 443, "/",
                            None, time.monotonic() + 30)
        host = conn.request.call_args.kwargs["headers"]["Host"]
        self.assertTrue(host.startswith("[") and host.endswith("]"))


class BootstrapEdgeTests(unittest.TestCase):
    def test_find_ollama_platform_candidates_and_cwd_exclusion(self):
        import bootstrap
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        exe = root / "Programs" / "Ollama" / "ollama.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        found = bootstrap.find_ollama(
            env={"LOCALAPPDATA": str(root)}, which=lambda name: None,
            platform="win32")
        self.assertEqual(found, exe)
        self.assertIsNone(bootstrap.find_ollama(
            env={}, which=lambda name: None, platform="win32"))
        # A PATH hit inside the current directory is never trusted
        # (planted-binary guard); an absolute one elsewhere is.
        cwd_hit = Path.cwd() / "ollama"
        self.assertIsNone(bootstrap.find_ollama(
            env={}, which=lambda name: str(cwd_hit), platform="linux"))
        elsewhere = root / "ollama"
        elsewhere.write_bytes(b"MZ")
        self.assertEqual(bootstrap.find_ollama(
            env={}, which=lambda name: str(elsewhere), platform="linux"),
            elsewhere)
        self.assertIsNone(bootstrap.find_ollama(
            env={}, which=lambda name: "relative/ollama", platform="darwin"))

    def test_is_online_requires_a_version_string(self):
        import bootstrap
        import core
        for payload, expected in (({"version": "0.9.0"}, True),
                                  ({"version": "  "}, False),
                                  ({"version": 9}, False), ({}, False)):
            request = MagicMock()
            request.return_value.__enter__.return_value.json.return_value = payload
            with patch.object(core, "local_request", request):
                self.assertEqual(bootstrap.is_online(), expected, payload)
        with patch.object(core, "local_request", side_effect=OSError("down")):
            self.assertFalse(bootstrap.is_online())

    def test_wait_online_timeout_and_cancel(self):
        import bootstrap
        self.assertFalse(bootstrap.wait_online(
            timeout=0.05, interval=0.01, probe=lambda: False))
        calls = iter([False, True])
        self.assertTrue(bootstrap.wait_online(
            timeout=5, interval=0.01, probe=lambda: next(calls)))
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(bootstrap.BootstrapCancelled):
            bootstrap.wait_online(timeout=5, cancel=cancel,
                                  probe=lambda: True)

    def test_download_installer_redirect_and_size_guards(self):
        import bootstrap
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        dest = Path(temp.name) / "OllamaSetup.exe"

        def response(url, status=200, headers=None, chunks=(b"MZ",)):
            resp = Mock()
            resp.url = url
            resp.status_code = status
            resp.headers = headers or {"Content-Length": "2"}
            resp.iter_content.return_value = iter(chunks)
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=False)
            return resp
        # Redirect loop to an allowed host still caps out.
        loop = lambda url, **kw: response(
            url, status=302, headers={"Location": bootstrap.INSTALLER_URL})
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.download_installer(dest, get=loop)
        self.assertFalse(dest.exists())
        # Non-200, empty body, and short body are all refused and
        # leave no .part behind.
        for get in (lambda url, **kw: response(url, status=500),
                    lambda url, **kw: response(
                        url, headers={"Content-Length": "0"}, chunks=()),
                    lambda url, **kw: response(
                        url, headers={"Content-Length": "99"})):
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.download_installer(dest, get=get)
            self.assertFalse(dest.exists())
            self.assertEqual(list(Path(temp.name).iterdir()), [])

    def test_verify_signature_signer_parsing(self):
        import bootstrap

        def run_with(stdout, returncode=0):
            return lambda *a, **kw: Mock(stdout=stdout,
                                         returncode=returncode)
        good = "Valid\nCN=Ollama, O=Ollama Inc., L=SF"
        bootstrap.verify_signature("x.exe", run=run_with(good))
        # Quoted DN commas must not smuggle a second organization.
        smuggled = 'Valid\nCN="x, O=Ollama Inc.", O=Evil Corp'
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.verify_signature("x.exe", run=run_with(smuggled))
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.verify_signature(
                "x.exe", run=run_with("HashMismatch\nO=Ollama Inc."))
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.verify_signature(
                "x.exe", run=run_with(good, returncode=1))

        def boom(*a, **kw):
            raise OSError("no powershell")
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.verify_signature("x.exe", run=boom)

    def test_install_windows_cancel_and_failure(self):
        import bootstrap
        proc = Mock()
        proc.poll.return_value = None
        proc.returncode = 3
        cancel = threading.Event()
        cancel.set()
        with patch.object(bootstrap, "_launch_windows", return_value=proc):
            with self.assertRaises(bootstrap.BootstrapCancelled):
                bootstrap.install_windows("OllamaSetup.exe", cancel=cancel)
        proc.kill.assert_called_once()
        proc.poll.return_value = 3
        with patch.object(bootstrap, "_launch_windows", return_value=proc):
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.install_windows("OllamaSetup.exe")
        proc.poll.return_value = 0
        proc.returncode = 0
        with patch.object(bootstrap, "_launch_windows", return_value=proc):
            bootstrap.install_windows("OllamaSetup.exe")  # no raise
