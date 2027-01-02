"""Dispatch boundary paths: rejection, approval, retry, withholding."""
import threading
import unittest

import task_engine
import tools


def approve_all(*_args):
    return True


class DispatchPathTests(unittest.TestCase):
    def test_unknown_tool_rejected_before_approval(self):
        seen = []
        results = tools.dispatch(
            [("rm_rf", {})], tools.specs(), 0,
            lambda *a: seen.append(a) or True, threading.Event())
        self.assertEqual(results[0]["_status"], "denied")
        self.assertEqual(seen, [])

    def test_missing_required_args_denied(self):
        results = tools.dispatch(
            [("calculate", {})], tools.specs(), 0,
            approve_all, threading.Event())
        self.assertEqual(results[0]["_status"], "denied")
        self.assertIn("missing required", results[0]["content"])

    def test_non_dict_args_denied(self):
        results = tools.dispatch(
            [("calculate", "1+1")], tools.specs(), 0,
            approve_all, threading.Event())
        self.assertEqual(results[0]["_status"], "denied")

    def test_cancel_before_first_call_returns_nothing(self):
        cancel = threading.Event(); cancel.set()
        self.assertEqual(tools.dispatch(
            [("calculate", {"expression": "1"})], tools.specs(), 0,
            approve_all, cancel), [])

    def test_round_and_batch_limits(self):
        with self.assertRaises(tools.ToolError):
            tools.dispatch([("calculate", {"expression": "1"})],
                           tools.specs(), 4, approve_all, threading.Event())
        with self.assertRaises(tools.ToolError):
            tools.dispatch([("calculate", {"expression": "1"})] * 5,
                           tools.specs(), 0, approve_all, threading.Event())

    def test_engine_budget_denial_recorded(self):
        engine = task_engine.TaskEngine(max_calls=1)
        engine.transition("RUNNING")
        engine.admit("calculate", {"expression": "0"})
        results = tools.dispatch(
            [("calculate", {"expression": "1"})], tools.specs(), 0,
            approve_all, threading.Event(), engine=engine)
        self.assertEqual(results[0]["_status"], "denied")

    def test_desktop_without_computer_denied_not_executed(self):
        results = tools.dispatch(
            [("desktop_focus", {"title": "Notes"})],
            tools.specs(desktop_enabled=True), 0,
            approve_all, threading.Event(), computer=None)
        self.assertEqual(results[0]["_status"], "denied")

    def test_desktop_legacy_run_path(self):
        class Computer:
            def run(self, op, args, approve, cancel):
                return "focused"
        results = tools.dispatch(
            [("desktop_focus", {"title": "Notes"})],
            tools.specs(desktop_enabled=True), 0,
            approve_all, threading.Event(), computer=Computer())
        self.assertEqual(results[0]["content"], "focused")
        self.assertEqual(results[0]["_status"], "ok")

    def test_on_event_failure_does_not_break_dispatch(self):
        def boom(*_args):
            raise RuntimeError("ui gone")
        results = tools.dispatch(
            [("calculate", {"expression": "2+2"})], tools.specs(), 0,
            approve_all, threading.Event(), on_event=boom)
        self.assertEqual(results[0]["_status"], "ok")

    def test_result_status_classification(self):
        self.assertEqual(tools.result_status("Permission denied: x"), "denied")
        self.assertEqual(
            tools.result_status("Tool result withheld: y"), "withheld")
        self.assertEqual(tools.result_status("Tool failed"), "failed")
        self.assertEqual(tools.result_status("Dry run only: z"), "failed")
        self.assertEqual(tools.result_status("42"), "ok")

    def test_approval_required_registry(self):
        self.assertTrue(tools.approval_required(
            "desktop_focus", tools.specs(desktop_enabled=True)))
        self.assertFalse(tools.approval_required("nope"))


if __name__ == "__main__":
    unittest.main()
