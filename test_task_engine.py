import threading
import unittest
from unittest import mock

import task_engine
import tools


class EngineTests(unittest.TestCase):
    def test_state_machine_rejects_illegal_transition(self):
        e = task_engine.TaskEngine()
        with self.assertRaises(task_engine.TaskError):
            e.transition("COMPLETED")
        e.transition("RUNNING")
        e.transition("WAITING_APPROVAL")
        e.transition("RUNNING")
        self.assertEqual(e.finish(), "COMPLETED")
        with self.assertRaises(task_engine.TaskError):
            e.transition("RUNNING")

    def test_duplicate_and_budget_blocked(self):
        e = task_engine.TaskEngine(max_calls=2)
        e.transition("RUNNING")
        self.assertTrue(e.admit("calculate", {"expression": "1+1"})[0])
        ok, why, _ = e.admit("calculate", {"expression": "1+1"})
        self.assertFalse(ok)
        self.assertIn("duplicate", why)
        self.assertTrue(e.admit("calculate", {"expression": "2+2"})[0])
        ok, why, _ = e.admit("calculate", {"expression": "3+3"})
        self.assertFalse(ok)
        self.assertIn("budget", why)

    def test_deadline_blocks(self):
        now = [0.0]
        e = task_engine.TaskEngine(deadline_seconds=10, clock=lambda: now[0])
        e.transition("RUNNING")
        now[0] = 11.0
        self.assertFalse(e.admit("calculate", {"expression": "1"})[0])
        self.assertTrue(e.expired())

    def test_record_has_no_arguments(self):
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        e.admit("web_search", {"query": "secret-query-text"})
        self.assertNotIn("secret-query-text", str(e.record()))

    def test_pause_resume(self):
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        e.pause()
        self.assertEqual(e.state, "PAUSED")
        cancel = threading.Event()
        cancel.set()
        self.assertFalse(e.wait_if_paused(cancel, timeout=0.01))
        e.resume()
        self.assertEqual(e.state, "RUNNING")
        self.assertTrue(e.wait_if_paused(threading.Event(), timeout=0.01))


class DispatchEngineTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.offered = tools.specs(web_enabled=True)

    def test_dispatch_dedupes_across_rounds(self):
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        call = [("calculate", {"expression": "1+1"})]
        first = tools.dispatch(call, self.offered, 0, lambda *a: True,
                               self.cancel, engine=e)
        second = tools.dispatch(call, self.offered, 1, lambda *a: True,
                                self.cancel, engine=e)
        self.assertEqual(first[0]["content"], "2")
        self.assertIn("duplicate", second[0]["content"])

    def test_retryable_tool_retried_once(self):
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        with mock.patch.object(tools.web, "search",
                               side_effect=[OSError("x"), []]) as search, \
                mock.patch.object(tools.web, "format_results", return_value="ok"):
            result = tools.dispatch(
                [("web_search", {"query": "ollama"})], self.offered, 0,
                lambda *a: True, self.cancel, engine=e)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(result[0]["content"], "ok")

    def test_non_retryable_never_replayed(self):
        e = task_engine.TaskEngine()
        e.transition("RUNNING")
        with mock.patch.object(tools.web, "fetch",
                               side_effect=OSError("x")) as fetch:
            result = tools.dispatch(
                [("web_fetch", {"url": "https://example.org/"})],
                self.offered, 0, lambda *a: True, self.cancel, engine=e)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result[0]["content"], "Tool failed")


if __name__ == "__main__":
    unittest.main()


class TerminalHonestyTests(unittest.TestCase):
    def test_denied_tool_never_completed(self):
        e = task_engine.TaskEngine(); e.transition("RUNNING")
        tools.dispatch([("calculate", {"expression": "1+1"})],
                       tools.specs(web_enabled=True), 0,
                       lambda *a: False, threading.Event(), engine=e)
        self.assertEqual(e.finish(), "FAILED")

    def test_mixed_outcomes_partial(self):
        e = task_engine.TaskEngine(); e.transition("RUNNING")
        e.note_result("calculate", "ok"); e.note_result("web_search", "failed")
        self.assertEqual(e.finish(), "PARTIAL")

    def test_expired_never_completed(self):
        now=[0.0]; e=task_engine.TaskEngine(deadline_seconds=10, clock=lambda: now[0])
        e.transition("RUNNING"); now[0]=11.0
        self.assertEqual(e.finish(), "FAILED")
