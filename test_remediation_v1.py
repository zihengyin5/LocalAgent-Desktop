"""Regression tests for the v1.0 acceptance remediation round.

Failure presentation must be honest: crashed workers report errors
(not "no results" / "OK · 0 tools"), truncated attachments say so,
bootstrap failures do not masquerade as user declines, and MCP
servers fail closed when Windows job limits cannot be applied.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import knowledge
import mcp
from qt_test_support import require_qt


class AttachmentTests(unittest.TestCase):
    def test_truncation_is_reported_not_silent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "big.txt"
            path.write_bytes(b"a" * 70000)
            text, truncated = core.read_file_excerpt(path)
            self.assertEqual(len(text), core.ATTACHMENT_LIMIT)
            self.assertTrue(truncated)
            small = Path(folder) / "small.txt"
            small.write_text("hello")
            self.assertEqual(core.read_file_excerpt(small), ("hello", False))
            exact = Path(folder) / "exact.txt"
            exact.write_bytes(b"b" * core.ATTACHMENT_LIMIT)
            self.assertFalse(core.read_file_excerpt(exact)[1])


class CalculatorTests(unittest.TestCase):
    def test_deeply_nested_expression_is_value_error(self):
        # The 200-char cap keeps nesting shallow at the default
        # recursion limit; lower it to prove the guard converts
        # RecursionError instead of crashing the caller.
        import sys
        old = sys.getrecursionlimit()
        sys.setrecursionlimit(120)
        try:
            with self.assertRaises(ValueError):
                core.calculate("-" * 150 + "1")
        finally:
            sys.setrecursionlimit(old)


class KnowledgeSkippedTests(unittest.TestCase):
    def test_unreadable_indexed_file_is_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "docs"
            root.mkdir()
            (root / "note.md").write_text("alpha beta")
            index = knowledge.KnowledgeIndex(Path(folder))
            index.rebuild(str(root))
            (root / "note.md").unlink()
            self.assertEqual(index.search("alpha"), [])
            self.assertEqual(index.last_search_skipped, 1)


class McpJobFailClosedTests(unittest.TestCase):
    def test_windows_without_job_limits_refuses_to_start(self):
        cfg = {"command": "python3", "args": ["server.py"],
               "cwd": "", "env": {}, "enabled": True}
        client = mcp.McpClient("probe", cfg)
        fake_proc = unittest.mock.Mock()
        with patch.object(mcp, "_launch_details") as launch, \
                patch.object(mcp.subprocess, "Popen", return_value=fake_proc), \
                patch.object(mcp, "_apply_job_limits", return_value=None), \
                patch.object(mcp.os, "name", "nt"), \
                patch.object(client, "close") as close:
            launch.return_value = unittest.mock.Mock(
                command="python3", args=(), cwd=".", env=())
            client._reviewed = launch.return_value
            with self.assertRaises(mcp.McpError):
                client.start()
            close.assert_called()

    def test_job_api_declares_handle_prototypes(self):
        # Regression: without argtypes/restype ctypes truncates the
        # 64-bit job HANDLE to C int; SetInformation/Assign then fail
        # on machines with large handle values (CI runners) and the
        # fail-closed path refused every MCP server on Windows.
        import ctypes
        from ctypes import wintypes
        kernel = unittest.mock.Mock()
        mcp._configure_job_api(kernel)
        self.assertIs(kernel.CreateJobObjectW.restype, wintypes.HANDLE)
        self.assertEqual(kernel.CreateJobObjectW.argtypes,
                         (wintypes.LPVOID, wintypes.LPCWSTR))
        self.assertEqual(kernel.SetInformationJobObject.argtypes[0],
                         wintypes.HANDLE)
        self.assertEqual(kernel.AssignProcessToJobObject.argtypes,
                         (wintypes.HANDLE, wintypes.HANDLE))
        self.assertEqual(kernel.CloseHandle.argtypes, (wintypes.HANDLE,))
        self.assertIs(kernel.SetInformationJobObject.restype, wintypes.BOOL)
        self.assertEqual(ctypes.sizeof(wintypes.HANDLE), ctypes.sizeof(ctypes.c_void_p))

    def test_job_failure_message_names_the_stage(self):
        cfg = {"command": "python3", "args": ["server.py"],
               "cwd": "", "env": {}, "enabled": True}
        client = mcp.McpClient("probe", cfg)
        fake_proc = unittest.mock.Mock()

        def fail(proc):
            proc._job_limit_error = "AssignProcessToJobObject failed (Win32 5)"
            return None

        with patch.object(mcp, "_launch_details") as launch, \
                patch.object(mcp.subprocess, "Popen", return_value=fake_proc), \
                patch.object(mcp, "_apply_job_limits", side_effect=fail), \
                patch.object(mcp.os, "name", "nt"), \
                patch.object(client, "close"):
            launch.return_value = unittest.mock.Mock(
                command="python3", args=(), cwd=".", env=())
            client._reviewed = launch.return_value
            with self.assertRaisesRegex(
                    mcp.McpError, "AssignProcessToJobObject failed"):
                client.start()


class WorkerFailurePresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_qt()
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_index_worker_unexpected_error_surfaces(self):
        import panels

        class Boom:
            last_search_skipped = 0

            def search(self, *args):
                raise TypeError("boom")

        worker = panels.IndexWorker(Boom(), query="x")
        worker.run()
        self.assertEqual(worker.error, "boom")
        self.assertEqual(worker.results, [])

    def test_index_worker_cancelled_rebuild_flagged(self):
        import panels

        class Cancelled:
            def rebuild(self, *args, **kwargs):
                return None

        worker = panels.IndexWorker(Cancelled())
        worker.run()
        self.assertTrue(worker.cancelled)
        self.assertEqual(worker.error, "")

    def test_mcp_test_worker_crash_is_not_ok_zero_tools(self):
        import panels

        class Boom:
            def start(self, cancel):
                raise TypeError("kaboom")

            def close(self):
                pass

        worker = panels.McpTestWorker(Boom())
        worker.run()
        self.assertEqual(worker.error, "kaboom")
        self.assertEqual(worker.tools, [])


if __name__ == "__main__":
    unittest.main()


class TaskEngineRemediationTests(unittest.TestCase):
    def test_admit_requires_running(self):
        import task_engine
        e = task_engine.TaskEngine()
        self.assertFalse(e.admit("calculate", {"expression": "1"})[0])
        e.transition("RUNNING")
        e.pause()
        self.assertFalse(e.admit("calculate", {"expression": "1"})[0])
        e.resume()
        self.assertTrue(e.admit("calculate", {"expression": "1"})[0])

    def test_pause_freezes_deadline(self):
        import task_engine
        now = [0.0]
        e = task_engine.TaskEngine(deadline_seconds=10, clock=lambda: now[0])
        e.transition("RUNNING")
        now[0] = 5.0
        e.pause()
        now[0] = 500.0
        self.assertFalse(e.expired())
        self.assertEqual(e.remaining(), 5.0)
        e.resume()
        now[0] = 504.0
        self.assertFalse(e.expired())
        now[0] = 506.0
        self.assertTrue(e.expired())

    def test_finish_cancelled_and_terminal_counts_frozen(self):
        import task_engine
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        self.assertEqual(e.finish(cancelled=True), "CANCELLED")
        e.note_result("calculate", "ok")
        self.assertEqual(e.successes, 0)


class I18nConsistencyTests(unittest.TestCase):
    def test_label_tables_have_identical_named_keys(self):
        # Named keys replaced pipe-joined positional tables, where
        # one missing segment silently shifted every later label.
        # Lock identical, non-empty key sets across languages.
        import i18n
        for table in (i18n.BUTTONS, i18n.WORDS, i18n.EXTRA, i18n.SETUP):
            self.assertEqual(set(table), set(i18n.LANGUAGES))
            key_sets = {lang: set(strings) for lang, strings in table.items()}
            self.assertEqual(len({frozenset(v) for v in key_sets.values()}), 1,
                             key_sets)
            for strings in table.values():
                self.assertTrue(all(isinstance(v, str) and v.strip()
                                    for v in strings.values()))
        self.assertEqual(set(i18n.SEND_HINT), set(i18n.LANGUAGES))


class MirrorFallbackTests(unittest.TestCase):
    def test_corrupt_mirror_falls_back_to_libraries(self):
        import copy
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "docs"
            root.mkdir()
            (root / "note.md").write_text("alpha beta")
            index = knowledge.KnowledgeIndex(Path(folder))
            index.rebuild(str(root))
            path = Path(folder) / "knowledge.json"
            # Take the plaintext document from memory, not the file:
            # on Windows the file is a DPAPI envelope, and grafting
            # mirror keys onto the envelope is corruption the loader
            # rightly rejects, not a damaged mirror. Writing the
            # document back as plaintext simulates the legacy file
            # an older build / partial edit could leave behind.
            data = copy.deepcopy(index.file.data)
            data["root"] = "/nonexistent"
            data["files"] = {"ghost.md": 3}
            data["limited"] = True
            path.write_text(json.dumps(data))
            reopened = knowledge.KnowledgeIndex(Path(folder))
            self.assertEqual(reopened.file.error, "")
            self.assertEqual(reopened.root, str(root.resolve())
                             if str(root) != reopened.root else str(root))
            self.assertTrue(reopened.search("alpha"))
            self.assertTrue(reopened._needs_persist)
            # Next commit persists the repaired mirror. Verify by
            # reopening (the file itself may be a DPAPI envelope).
            reopened.select_library(reopened.active_id)
            repaired = knowledge.KnowledgeIndex(Path(folder))
            self.assertEqual(repaired.file.error, "")
            self.assertEqual(repaired.root, reopened.root)
            self.assertNotIn("ghost.md", repaired.file.data["files"])
            self.assertFalse(repaired._needs_persist)

    def test_corrupt_libraries_still_rejected(self):
        self.assertFalse(knowledge.valid_index(
            {"version": 2, "active": "default",
             "libraries": [{"id": "default"}], "root": "", "files": {},
             "mtimes": {}, "limited": False}))


class TaskCountsTests(unittest.TestCase):
    def test_counts_split_admitted_ok_failed_denied(self):
        import task_engine
        import task_history
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        for name in ("calculate", "web_search", "web_fetch"):
            self.assertTrue(e.admit(name, {})[0])
        e.note_result("calculate", "ok")
        e.note_result("web_search", "denied")
        e.note_result("web_fetch", "failed")
        self.assertEqual(e.finish(partial=True), "PARTIAL")
        record = e.record()
        self.assertEqual(record["counts"],
                         {"admitted": 3, "ok": 1, "failed": 1,
                          "denied": 1, "blocked": 0, "timeout": 0})
        cleaned = task_history.clean_record(record, started=1, ended=2)
        self.assertEqual(cleaned["counts"], record["counts"])
        self.assertTrue(task_history.valid_history([cleaned]))
        # Records written before counts existed still load.
        legacy = {k: v for k, v in cleaned.items() if k != "counts"}
        self.assertTrue(task_history.valid_history([legacy]))
        for bad_counts in (
                {"admitted": 2, "ok": 1, "failed": 1, "denied": 1},
                {"admitted": 3, "ok": 3, "failed": 1, "denied": 0},
                {"admitted": 3, "ok": 1, "failed": 1, "denied": 1,
                 "prompt": "x"}):
            bad = dict(record, counts=bad_counts)
            self.assertIsNone(
                task_history.clean_record(bad, started=1, ended=2))


class DeadlineHardCapTests(unittest.TestCase):
    def test_pause_cannot_extend_past_hard_cap(self):
        import task_engine
        now = [0.0]
        e = task_engine.TaskEngine(deadline_seconds=600,
                                   clock=lambda: now[0])
        e.transition("RUNNING")
        now[0] = 10.0
        self.assertTrue(e.pause())
        now[0] = task_engine.HARD_CAP_SECONDS + 1
        self.assertTrue(e.expired())  # even while paused
        self.assertEqual(e.remaining(), 0.0)
        e.resume()
        self.assertTrue(e.expired())
        self.assertFalse(e.admit("calculate", {})[0])


class StreamSemaphoreCancelTests(unittest.TestCase):
    def test_cancel_while_waiting_for_reader_slot(self):
        import threading
        import time
        for _ in range(4):
            self.assertTrue(core._readers.acquire(timeout=1))
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        try:
            timer.start()
            started = time.monotonic()
            with self.assertRaises(core.StreamCancelled):
                list(core._stream("/api/chat", {}, cancel=cancel))
            self.assertLess(time.monotonic() - started, 1.5)
        finally:
            timer.cancel()
            for _ in range(4):
                core._readers.release()


class AsyncSaveDeferralTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_qt()
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import main
        self.main = main
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        p = patch.object(main, "STORE", self.dir / "chat.json")
        p.start()
        self.addCleanup(p.stop)
        self.w = main.Window()
        self.addCleanup(self._close)

    def _close(self):
        self.w.flush_save(5)
        self.w.close()
        self.app.processEvents()

    def _until(self, condition, timeout=10):
        import time
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def _fake_tool_worker(self):
        import threading
        worker = unittest.mock.Mock()
        worker.results = [dict(role="tool", tool_name="calculate",
                               content="2")]
        worker.calls = [("calculate", {})]
        worker.cancel_event = threading.Event()
        worker.error = ""
        return worker

    def _prime_large_history(self):
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 500)]]
        self.w.states = [core.conversation()]
        self.w.index = 0
        self.w.messages = self.w.chats[0]
        self.w.drafts = [""]
        self.w.pending_answer = ""
        self.w.pending_calls = [dict(role="assistant", content="")]

    def test_tools_done_defers_until_save_lands(self):
        import threading
        self._prime_large_history()
        self.w.lock()
        gate = threading.Event()
        self.addCleanup(gate.set)
        real_save = core.save

        def blocking_save(path, chats, states=None):
            gate.wait(10)
            real_save(path, chats, states)

        with patch.object(core, "save", side_effect=blocking_save), \
                patch.object(self.w, "request") as request:
            self.w.tool_worker = self._fake_tool_worker()
            self.w.tools_done()
            # Queued is not saved: next round must wait.
            request.assert_not_called()
            self.assertIsNotNone(self.w._deferred_tools)
            self.assertFalse(self.w.canSend("again"))
            gate.set()
            self._until(lambda: request.called)
            request.assert_called_once_with(True)

    def test_tools_done_save_failure_finishes_honestly(self):
        import threading
        self._prime_large_history()
        self.w.lock()
        gate = threading.Event()
        self.addCleanup(gate.set)

        def failing_save(path, chats, states=None):
            gate.wait(10)
            raise OSError("disk full")

        with patch.object(core, "save", side_effect=failing_save), \
                patch.object(self.w, "request") as request:
            self.w.tool_worker = self._fake_tool_worker()
            self.w.tools_done()
            self.assertIsNotNone(self.w._deferred_tools)
            gate.set()
            self._until(lambda: self.w._deferred_tools is None
                        and not self.w._controls_locked)
            request.assert_not_called()
            self.assertIn("disk full", self.w.status.text())
        self.assertTrue(self.w.save(sync=True))  # land for cleanup

    def test_unsaved_send_rolls_back_draft(self):
        message = dict(role="user", content="hello unsaved")
        self.w.messages = [message]
        self.w.chats = [self.w.messages]
        self.w._unsaved_send = (message, "hello unsaved",
                                self.w.states[0]["id"], False)
        self.w._save_error = "disk full"
        self.w._save_finished()
        self.assertEqual(self.w.messages, [])
        self.assertEqual(self.w.prompt.toPlainText(), "hello unsaved")
        self.assertIn("disk full", self.w.status.text())
        self.w.prompt.clear()
        self.w._save_error = ""

    def test_progressed_send_is_not_rolled_back(self):
        message = dict(role="user", content="q")
        answer = dict(role="assistant", content="a")
        self.w.messages = [message, answer]
        self.w.chats = [self.w.messages]
        self.w._unsaved_send = (message, "q",
                                self.w.states[0]["id"], False)
        self.w._save_error = "disk full"
        self.w._save_finished()
        self.assertEqual(self.w.messages, [message, answer])
        self.assertEqual(self.w.prompt.toPlainText(), "")
        self.w._save_error = ""
