import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import desktop
import tools


class ComputerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Mock()
        self.p.resolve.side_effect = lambda kind, value: value
        self.p.window.return_value = (111, "Notes")
        self.screen = Mock(width=640, height=480, fingerprint="same")
        self.screen.highlight.return_value = b"PNG"
        self.p.capture.return_value = self.screen
        self.vision = Mock(return_value=dict(x=40, y=30, confidence=0.9))
        self.pc = desktop.Desktop(self.p, Path(tmp.name), self.vision)
        self.cancel = threading.Event()
        self.ask = Mock(return_value=True)

    def enable(self):
        self.pc.enabled = True
        self.pc.dry_run = False

    def act(self, op, **args):
        return self.pc.run(op, args, self.ask, self.cancel)

    def test_off_dry_and_rejection(self):
        with self.assertRaises(desktop.Denied):
            self.act("launch", app="notepad")
        self.pc.enabled = True
        self.assertIn("Dry run", self.act("launch", app="notepad"))
        self.enable()
        self.ask.return_value = False
        with self.assertRaises(desktop.Denied):
            self.act("launch", app="notepad")
        self.p.open.assert_not_called()

    def test_launch_fallback_and_language(self):
        for text in ("open Notepad", "打开记事本", "メモ帳を開いて"):
            self.assertEqual(desktop.parse_app(text), "notepad")
        self.enable()
        self.p.protocol_handler.return_value = r"C:\Apps\Handler.exe"
        self.p.open.side_effect = [False, False, False, True]
        with patch.object(desktop.web, "resolve_public", return_value=["93.184.216.34"]) as dns:
            self.act("launch", app="B站")
            dns.assert_called_once_with("www.bilibili.com")
        self.assertEqual([call.args[0] for call in self.p.open.call_args_list],
                         ["protocol", "exe", "shortcut", "url"])
        for ask, opened in zip(self.ask.call_args_list, self.p.open.call_args_list):
            self.assertIn(opened.args[1], ask.args[0])
        self.assertIn(r"C:\Apps\Handler.exe", self.ask.call_args_list[0].args[0])
        self.assertIn("unverified", self.ask.call_args_list[2].args[0])
        self.assertIn("redirects", self.ask.call_args_list[3].args[0])

    def test_changed_protocol_handler_or_folder_cancels_launch(self):
        self.enable()
        self.p.protocol_handler.side_effect = ["first.exe", "second.exe"]
        with self.assertRaises(desktop.Denied):
            self.act("launch", app="calculator")
        self.p.resolve.side_effect = ["original", "different"]
        with self.assertRaises(desktop.Denied):
            self.act("open_folder", folder="downloads")
        self.p.open.assert_not_called()

    def test_log_failure_blocks_further_actions_without_reporting_a_retry(self):
        self.enable()
        with patch.object(self.pc.log, "commit", side_effect=OSError("full")):
            result = self.act("clipboard_write", text="note")
        self.assertIn("executed", result)
        self.assertIn("Logging failed", result)
        with self.assertRaises(desktop.Denied):
            self.act("clipboard_write", text="repeat")
        self.p.write.assert_called_once_with("note")

    def test_browser_approval_discloses_network_boundary(self):
        self.enable()
        self.ask.return_value = False
        with patch.object(desktop.web, "resolve_public") as resolve, self.assertRaises(desktop.Denied):
            self.act("open_url", url="https://example.com/")
        prompt = self.ask.call_args.args[0]
        self.assertIn("DNS", prompt)
        self.assertIn("redirects", prompt)
        self.assertIn("outside", prompt)
        resolve.assert_not_called()
        self.p.open.assert_not_called()

    def test_privileged_targets_and_spoofing(self):
        self.enable()
        for value in ("regedit", "shell", "cmd.exe", "C:\\x.exe", "notepad /c", "file:///x"):
            with self.assertRaises(desktop.Denied):
                self.act("launch", app=value)
        for title in ("Sign-in", "Login", "ＣＭＤ", "Password", "登录", "パスワード", "LocalAgent"):
            with self.assertRaises(desktop.Denied):
                self.act("type", title=title, text="hello")
        for op, args in (("open_folder", {"folder": "../x"}), ("open_url", {"url": "file:///x"}),
                         ("open_url", {"url": "https://127.0.0.1"}), ("launch", {"app": "notepad", "approved": True}),
                         ("type", {"title": "Notes", "text": "a\nb"})):
            with self.assertRaises(ValueError):
                desktop.validate(op, args)
        self.ask.assert_not_called()

    def test_clipboard_consent_log_and_cap(self):
        self.enable()
        self.p.read.return_value = "test clip"
        self.assertEqual(self.act("clipboard_read"), "test clip")
        self.assertEqual(self.ask.call_count, 2)
        self.assertNotIn("test clip", self.pc.log.path.read_text())
        with patch.object(desktop, "MAX_LOG", 3):
            for _ in range(9):
                self.act("clipboard_write", text="hello")
        self.assertEqual(len(self.pc.log.data), 3)
        with self.assertRaises(desktop.Denied):
            self.act("focus", title="Notes")
        self.pc.log.commit([])
        self.pc.begin()
        self.act("focus", title="Notes")
        self.p.focus.assert_called_once()

    def test_stop_and_window_change(self):
        self.enable()
        self.ask.side_effect = lambda *a: self.pc.stop.set() or True
        with self.assertRaises(desktop.Denied):
            self.act("type", title="Notes", text="hello")
        self.pc.begin()
        self.ask.side_effect = None
        self.p.window.side_effect = [(1, "Notes"), (2, "Notes")]
        with self.assertRaises(desktop.Denied):
            self.act("type", title="Notes", text="hello")
        self.p.type_text.assert_not_called()

    def test_verified_click_preview_and_changed_pixels(self):
        self.enable()
        self.act("click", title="Notes", target="word")
        self.assertEqual(self.ask.call_count, 2)
        self.assertEqual(self.ask.call_args.args[1], b"PNG")
        self.p.click.assert_called_once_with((111, "Notes"), 40, 30)
        self.p.capture.side_effect = [self.screen, Mock(fingerprint="changed")]
        with self.assertRaises(desktop.Denied):
            self.act("click", title="Notes", target="word")
        self.assertEqual(self.p.click.call_count, 1)

    def test_low_confidence_bad_coordinates_disagreement_or_veto(self):
        self.enable()
        first = dict(x=40, y=30, confidence=0.9)
        for bad in (dict(first, x=600), dict(first, x=100), dict(first, y=-1),
                    dict(first, confidence=0.49), dict(first, confidence=float("nan")),
                    dict(first, x=True), {}):
            self.vision.side_effect = [first, bad]
            with self.assertRaises(desktop.Denied):
                self.act("click", title="Notes", target="word")
        self.vision.side_effect = None
        self.ask.side_effect = [True, False]
        with self.assertRaises(desktop.Denied):
            self.act("click", title="Notes", target="word")
        self.p.click.assert_not_called()

    def test_registry_rounds_and_duplicate_order(self):
        self.enable()
        calls = [("desktop_launch", {"app": "notepad"})]*2
        for name in ("desktop_launch", "web_search", "mcp__a__b"):
            result = tools.dispatch([(name, {})], tools.specs(), 0, self.ask, self.cancel,
                                    computer=self.pc)
            self.assertIn("denied", result[0]["content"])
        self.ask.assert_not_called()
        offered = tools.specs(desktop_enabled=True)
        self.ask.side_effect = [True, False]
        results = tools.dispatch(calls, offered, 3, self.ask, self.cancel, computer=self.pc)
        self.assertIn("executed", results[0]["content"])
        self.assertIn("denied", results[1]["content"])
        self.p.open.assert_called_once()
        with self.assertRaises(tools.ToolError):
            tools.dispatch(calls, offered, 4, self.ask, self.cancel, computer=self.pc)
        self.cancel.set()
        self.assertEqual(tools.dispatch(calls, offered, 0, self.ask, self.cancel), [])
