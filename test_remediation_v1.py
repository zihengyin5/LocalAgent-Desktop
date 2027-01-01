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
    def test_label_tables_have_equal_segment_counts(self):
        # Positional label tuples: one missing segment in any
        # language silently shifts every later label. Lock counts.
        import ui
        for table in (ui.WORDS, ui.EXTRA, ui.SETUP):
            counts = {lang: len(text.split("|"))
                      for lang, text in table.items()}
            self.assertEqual(len(set(counts.values())), 1, counts)
            for text in table.values():
                self.assertNotIn("||", text)
