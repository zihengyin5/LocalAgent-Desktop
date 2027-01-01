"""Regression tests for the 2027-01-02 Windows real-device findings
(main d24a79e): gpt-oss thinking leak, settings notice blanking,
plan events while the plan toggle is off, unbranded approval
dialog, initial focus, and legacy plaintext profile migration.
"""
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

import storage


class StorageMigrationTests(unittest.TestCase):
    def _plaintext(self, folder, data):
        path = Path(folder) / "memory.json"
        path.write_text(json.dumps(data), encoding="utf8")
        return path

    def test_legacy_plaintext_migrates_to_dpapi_envelope_on_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            data = [{"text": "remember me"}]
            path = self._plaintext(folder, data)
            fake = lambda raw, protect: raw[::-1]  # noqa: E731
            with patch.object(storage, "_dpapi", fake), \
                    patch.object(storage, "_WINDOWS", True):
                store = storage.JsonFile(path, [], lambda d: isinstance(d, list))
                self.assertEqual(store.data, data)
                self.assertEqual(store.error, "")
                self.assertEqual(store.migration_error, "")
                on_disk = json.loads(path.read_text(encoding="utf8"))
                self.assertEqual(set(on_disk), {"__localagent_dpapi_v2__"})
                self.assertNotIn("remember me", path.read_text(encoding="utf8"))
                self.assertEqual(storage.read_json(path), data)

    def test_migration_failure_keeps_data_and_original_file(self):
        with tempfile.TemporaryDirectory() as folder:
            data = [{"text": "keep me"}]
            path = self._plaintext(folder, data)
            before = path.read_bytes()

            def broken(raw, protect):
                raise OSError("DPAPI operation failed")

            with patch.object(storage, "_dpapi", broken), \
                    patch.object(storage, "_WINDOWS", True):
                store = storage.JsonFile(path, [], lambda d: isinstance(d, list))
            # Loaded, not bricked, failure surfaced, file untouched.
            self.assertEqual(store.data, data)
            self.assertEqual(store.error, "")
            self.assertIn("memory.json", store.migration_error)
            self.assertEqual(path.read_bytes(), before)

    def test_posix_plaintext_stays_plaintext_with_0600(self):
        if os.name != "posix":
            self.skipTest("POSIX only")
        with tempfile.TemporaryDirectory() as folder:
            path = self._plaintext(folder, [{"text": "x"}])
            os.chmod(path, 0o644)
            store = storage.JsonFile(path, [], lambda d: isinstance(d, list))
            self.assertEqual(store.migration_error, "")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertIn("x", path.read_text(encoding="utf8"))

    def test_envelope_file_is_not_rewritten_on_load(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "memory.json"
            fake = lambda raw, protect: raw[::-1]  # noqa: E731
            with patch.object(storage, "_dpapi", fake), \
                    patch.object(storage, "_WINDOWS", True):
                storage.JsonFile(path, [], lambda d: True).commit([1])
                before = path.read_bytes()
                store = storage.JsonFile(path, [], lambda d: isinstance(d, list))
                self.assertEqual(store.data, [1])
                self.assertEqual(path.read_bytes(), before)


class WindowFixTests(unittest.TestCase):
    def setUp(self):
        require_qt()
        import core
        import main
        self.core = core
        self.main = main
        self.app = main.QApplication.instance() or main.QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        profile = patch.object(main, "STORE", Path(tmp.name) / "chat.json")
        profile.start()
        self.addCleanup(profile.stop)

    def _window(self):
        window = self.main.Window()
        self.addCleanup(window.close)
        return window

    def _wait_idle(self, window):
        end = time.monotonic() + 30
        while (window.worker or window.tool_worker) \
                and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(window.worker)
        self.assertIsNone(window.tool_worker)

    def _mock_stream(self, window, rounds):
        # Capability probe (/api/show) goes through local_request;
        # answer it with a plan-shaped body like test_app.mock_chat.
        plan = {"message": {"content":
                '{"steps":[{"title":"Calculate","tool":"calculate"}]}'}}
        contexts = [
            patch.object(self.core, "models",
                         return_value=[window.model.currentText().strip()]),
            patch.object(self.core, "local_request"),
            patch.object(self.core, "_stream", side_effect=rounds),
        ]
        mocks = []
        for ctx in contexts:
            mocks.append(ctx.start())
            self.addCleanup(ctx.stop)
        request = mocks[1]
        request.return_value.__enter__.return_value.json.return_value = plan
        return request

    def test_thinking_never_shown_or_saved_and_no_plan_when_off(self):
        w = self._window()
        w.create()
        w.agent.setChecked(True)
        self.assertFalse(w.planToggle.isChecked())
        w.confirm = Mock(return_value=True)
        call = {"function": {"name": "calculate",
                             "arguments": {"expression": "2+3"}}}
        request = self._mock_stream(w, [
            [{"message": {"thinking": "SECRET REASONING ONE",
                          "tool_calls": [call]}}],
            [{"message": {"thinking": "SECRET REASONING TWO",
                          "content": "The answer is 5."}}],
        ])
        mock_request = request
        w.prompt.setPlainText("calculate 2+3")
        w.send()
        self._wait_idle(w)
        contents = [m.get("content", "") for m in w.messages]
        self.assertFalse(any("SECRET REASONING" in c for c in contents),
                         contents)
        self.assertNotIn("SECRET REASONING", w.chat.toPlainText())
        self.assertEqual(contents[-1], "The answer is 5.")
        # Tool-call assistant message carries no reasoning text.
        tool_turn = [m for m in w.messages if m.get("tool_calls")]
        self.assertEqual(len(tool_turn), 1)
        self.assertNotIn("SECRET", tool_turn[0]["content"])
        # Plan off: no plan steps, no plan_invalid event.
        self.assertIsNone(w.agent_plan)
        self.assertEqual(w._plan_events, [])
        self.assertEqual(w._plan_warning, "")
        chat_calls = [c for c in mock_request.call_args_list
                      if len(c.args) > 1 and c.args[1] == "/api/chat"]
        self.assertEqual(chat_calls, [])

    def test_thinking_only_reply_is_empty_not_reasoning_answer(self):
        w = self._window()
        w.create()
        self._mock_stream(w, [
            [{"message": {"thinking": "ONLY REASONING, NO ANSWER"}}],
        ])
        w.prompt.setPlainText("hello")
        w.send()
        self._wait_idle(w)
        self.assertTrue(w.error)
        self.assertFalse(any("ONLY REASONING" in m.get("content", "")
                             for m in w.messages))
        self.assertNotIn("ONLY REASONING", w.chat.toPlainText())

    def test_settings_notice_survives_low_performance_toggle(self):
        w = self._window()
        panel = self.main.SettingsPanel(w)
        self.addCleanup(panel.close)
        hint = w.words["glass_opacity_hint"]
        self.assertEqual(panel.notice.text(), hint)
        panel.low_performance.setChecked(True)
        self.app.processEvents()
        self.assertEqual(panel.notice.text(), hint)
        panel.low_performance.setChecked(False)
        self.app.processEvents()
        self.assertEqual(panel.notice.text(), hint)

    def test_confirm_dialog_has_title_minimum_size_and_parent(self):
        w = self._window()
        captured = []

        def fake_exec(box):
            captured.append(box)
            return 0

        with patch.object(self.main.QMessageBox, "exec", fake_exec):
            self.assertFalse(w.confirm("Allow?\ncalculate\n2+3",
                                       title=w.words["approve_tool"]))
            self.assertFalse(w.confirm("Delete this chat?"))
        approval, generic = captured
        self.assertEqual(approval.windowTitle(), w.words["approve_tool"])
        self.assertIs(approval.parent(), w)
        self.assertGreaterEqual(approval.minimumWidth(), 380)
        self.assertGreaterEqual(approval.minimumHeight(), 160)
        self.assertEqual(generic.windowTitle(), "LocalAgent Desktop")

    def test_approval_dialog_minimum_size_title_parent(self):
        import panels
        w = self._window()
        captured = []

        def fake_exec(box):
            captured.append(box)
            return 0

        with patch.object(panels.QDialog, "exec", fake_exec):
            self.assertFalse(panels.approval_dialog(w, "x" * 600))
        box = captured[0]
        self.assertEqual(box.windowTitle(), w.words["approve_tool"])
        self.assertIs(box.parent(), w)
        self.assertGreaterEqual(box.minimumWidth(), 480)
        self.assertGreaterEqual(box.minimumHeight(), 300)

    def test_initial_focus_is_composer(self):
        w = self._window()
        w.show()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), w.prompt)


if __name__ == "__main__":
    unittest.main()
