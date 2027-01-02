"""Hard-cap deadline regression: paused/approval/desktop paths."""
import threading
import unittest

import desktop
import task_engine
import tools


class Clock:
    def __init__(self):
        self.t = 0.0
    def __call__(self):
        return self.t


def running(clock):
    e = task_engine.TaskEngine(deadline_seconds=600, clock=clock)
    e.transition("RUNNING")
    return e


class PauseHardCapTests(unittest.TestCase):
    def test_wait_if_paused_releases_past_hard_cap(self):
        clock = Clock(); e = running(clock)
        self.assertTrue(e.pause())
        out = []
        th = threading.Thread(
            target=lambda: out.append(e.wait_if_paused(timeout=30)))
        th.start(); clock.t = 3601
        th.join(3)
        self.assertFalse(th.is_alive())
        self.assertEqual(out, [False])
        self.assertTrue(e.expired())

    def test_resume_past_hard_cap_never_running(self):
        clock = Clock(); e = running(clock); e.pause(); clock.t = 3601
        self.assertFalse(e.resume())
        self.assertEqual(e.state, "PAUSED")
        self.assertFalse(e.admit("calculate", {"expression": "1"})[0])

    def test_pause_after_expiry_rejected(self):
        clock = Clock(); e = running(clock); clock.t = 601
        self.assertFalse(e.pause())

    def test_finish_expired_paused_not_completed(self):
        clock = Clock(); e = running(clock)
        e.note_result("calculate", "ok"); e.pause(); clock.t = 3601
        self.assertEqual(e.finish(ok=True), "PARTIAL")
        clock2 = Clock(); e2 = running(clock2); e2.pause(); clock2.t = 3601
        self.assertEqual(e2.finish(ok=True), "FAILED")

    def test_cancel_classification_before_expiry(self):
        clock = Clock(); e = running(clock); e.pause()
        cancel = threading.Event(); cancel.set()
        self.assertFalse(e.wait_if_paused(cancel))
        self.assertFalse(e.expired())


class DesktopDeadlineTests(unittest.TestCase):
    def test_no_side_effect_past_deadline(self):
        calls = []
        class Platform:
            def resolve(self, kind, value):
                return "target"
            def open(self, kind, target):
                calls.append((kind, target)); return True
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmp:
            d = desktop.Desktop(Platform(), directory=pathlib.Path(tmp))
            d.enabled = True; d.dry_run = False
            with self.assertRaises(desktop.DeadlineExceeded):
                d.run_with_status("open_folder", {"folder": "home"},
                                  lambda *a: True, threading.Event(),
                                  expired=lambda: True,
                                  remaining=lambda: 0)
        self.assertEqual(calls, [])

    def test_dispatch_pause_past_hard_cap_timeout(self):
        clock = Clock(); e = running(clock); e.pause(); clock.t = 3601
        results = tools.dispatch(
            [("calculate", {"expression": "1+1"})], {"calculate"}, 0,
            lambda *a: True, threading.Event(), engine=e)
        self.assertEqual(results[0]["_status"], "timeout")


if __name__ == "__main__":
    unittest.main()


class WorkerAskDeadlineTests(unittest.TestCase):
    def test_ask_expired_before_dialog(self):
        try:
            import workers
        except Exception:
            self.skipTest("Qt unavailable")
        clock = Clock(); e = running(clock); clock.t = 3601
        w = workers.ToolWorker([], set(), 0, None, None, engine=e)
        self.assertFalse(w.ask("x", None))
        self.assertTrue(w.approval_timed_out)

    def test_desktop_vision_bounded_no_budget(self):
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmp:
            d = desktop.Desktop(None, directory=pathlib.Path(tmp))
            bounded = d._vision_bounded(lambda: 0)
            with self.assertRaises(desktop.DeadlineExceeded):
                bounded(b"", 1, 1, "x")
            self.assertIs(d._vision_bounded(None), d.vision)


class MoreDeadlineTests(unittest.TestCase):
    def test_hard_remaining_and_wait_expired_not_paused(self):
        clock = Clock(); e = running(clock)
        self.assertAlmostEqual(e.hard_remaining(), 3600)
        clock.t = 3601
        self.assertEqual(e.hard_remaining(), 0)
        self.assertFalse(e.wait_if_paused())

    def test_finish_interrupted_expired_paused(self):
        clock = Clock(); e = running(clock); e.pause(); clock.t = 3601
        self.assertIn(e.finish(interrupted=True), ("FAILED", "PARTIAL"))


class DesktopWriteTests(unittest.TestCase):
    def test_clipboard_write_executes_before_deadline(self):
        import tempfile, pathlib
        written = []
        class Platform:
            def write(self, text):
                written.append(text)
        with tempfile.TemporaryDirectory() as tmp:
            d = desktop.Desktop(Platform(), directory=pathlib.Path(tmp))
            d.enabled = True; d.dry_run = False
            text, status = d.run_with_status(
                "clipboard_write", {"text": "hello"},
                lambda *a: True, threading.Event(),
                expired=lambda: False, remaining=lambda: 100)
        self.assertEqual((text, status), ("Desktop action executed", "ok"))
        self.assertEqual(written, ["hello"])


class FinishExpiredPausedCleanTests(unittest.TestCase):
    def test_clean_expired_paused_finish_failed(self):
        clock = Clock(); e = running(clock); e.pause(); clock.t = 3601
        self.assertEqual(e.finish(ok=True), "FAILED")


class AskPausedExpiryTests(unittest.TestCase):
    def test_approved_then_paused_past_hard_cap(self):
        try:
            import workers
        except Exception:
            self.skipTest("Qt unavailable")
        import time as _time
        clock = Clock(); e = running(clock)
        w = workers.ToolWorker([], set(), 0, None, None, engine=e)
        out = []
        th = threading.Thread(target=lambda: out.append(w.ask("x", None)))
        th.start()
        for _ in range(100):
            if e.state == "WAITING_APPROVAL":
                break
            _time.sleep(0.01)
        self.assertTrue(e.pause())
        w.approved = True
        w.decision.set()
        _time.sleep(0.05)
        clock.t = 3601
        th.join(3)
        self.assertFalse(th.is_alive())
        self.assertEqual(out, [False])
        self.assertTrue(w.approval_timed_out)


class DesktopNoReplayTests(unittest.TestCase):
    """A TypeError from inside a desktop tool must never replay it."""

    def _dispatch(self, computer, engine):
        return tools.dispatch(
            [("desktop_focus", {"title": "Notes"})],
            tools.specs(desktop_enabled=True), 0,
            lambda *a: True, threading.Event(),
            computer=computer, engine=engine)

    def test_typeerror_inside_tool_executes_exactly_once(self):
        calls = []

        class Computer:
            def run_with_status(self, op, args, approve, cancel,
                                expired=None, remaining=None):
                calls.append((op, expired is not None,
                              remaining is not None))
                raise TypeError("boom after side effect")

        clock = Clock(); e = running(clock)
        results = self._dispatch(Computer(), e)
        self.assertEqual(calls, [("focus", True, True)])
        self.assertEqual(results[0]["_status"], "failed")
        self.assertEqual(e.calls_made, 1)

    def test_legacy_signature_called_once_without_kwargs(self):
        calls = []

        class Computer:
            def run_with_status(self, op, args, approve, cancel):
                calls.append(op)
                return "done", "ok"

        clock = Clock(); e = running(clock)
        results = self._dispatch(Computer(), e)
        self.assertEqual(calls, ["focus"])
        self.assertEqual(results[0]["_status"], "ok")
