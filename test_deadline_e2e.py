"""End-to-end task-deadline regressions.

One turn budget must cover local-model precheck, planning, MCP
startup, tool execution and the async-save continuation.  Timeout,
pause and user cancellation are distinct outcomes, and a late
approval never starts execution.
"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

import core
import mcp
import model_client
import task_engine
import tools
import web


class CoreDeadlineTests(unittest.TestCase):
    def test_local_request_rejects_spent_budget(self):
        with self.assertRaises(TimeoutError):
            with core.local_request("GET", "/api/tags", deadline=0):
                pass

    def test_json_reply_trickle_cannot_outlive_budget(self):
        response = Mock()
        response.iter_content.return_value = [b'{"ok":', b'true}']
        reply = core._JsonReply(response, expires=time.monotonic() - 1)
        with self.assertRaises(TimeoutError):
            reply.json()

    def test_capabilities_budget_covers_model_verification(self):
        core.forget_capabilities("demo")
        with patch.object(core, "require_local_model",
                          side_effect=lambda *a, **k: time.sleep(0.03)), \
                patch.object(core, "local_request") as request:
            with self.assertRaises(TimeoutError):
                core.model_capabilities("demo", timeout=0.01)
            request.assert_not_called()

    def test_chat_once_budget_covers_model_verification(self):
        transport = model_client._CoreTransport()
        with patch.object(core, "require_local_model",
                          side_effect=lambda *a, **k: time.sleep(0.03)), \
                patch.object(core, "local_request") as request:
            with self.assertRaises(TimeoutError):
                transport.chat_once(
                    "demo", [{"role": "user", "content": "x"}],
                    deadline=0.01)
            request.assert_not_called()

    def test_web_budget_is_total_not_per_attempt(self):
        with self.assertRaises(web.WebError):
            web.fetch("https://example.com/", budget=0)
        with self.assertRaises(web.WebError):
            web.search("local llm", budget=0)

    def test_mcp_refresh_shares_one_budget(self):
        manager = mcp.McpManager(Mock())
        manager.config.enabled_servers.return_value = {"srv": {}}
        client = Mock()
        client.name = "srv"
        client.cfg = {}
        client.timeout = 30
        client.tools = []
        client.tools_truncated = False
        remaining = iter([2.0, 0.0])
        specs = manager.refresh([client],
                                deadline_provider=lambda: next(remaining))
        self.assertEqual(specs, [])
        self.assertEqual(client.timeout, 2.0)
        client.start.assert_called_once()
        client.close.assert_called_once()
        self.assertEqual(manager.errors["srv"], "Task deadline exceeded")

    def test_dispatch_passes_remaining_budget_to_mcp(self):
        engine = task_engine.TaskEngine(deadline_seconds=60)
        engine.transition("RUNNING")
        class Manager:
            def __init__(self):
                self.budget = None

            def owns(self, name):
                return True

            def describe(self, name, args):
                return "MCP srv / x"

            def call_with_status(self, name, args, cancel, budget=None):
                self.budget = budget
                return "ok", "ok"

        manager = Manager()
        offered = [{"type": "function",
                    "function": {"name": "mcp__srv__x", "parameters": {}}}]
        results = tools.dispatch(
            [("mcp__srv__x", {})], offered, 0, lambda *a: True,
            threading.Event(), manager=manager, engine=engine)
        self.assertEqual(results[0]["_status"], "ok")
        budget = manager.budget
        self.assertGreater(budget, 0)
        self.assertLessEqual(budget, 60)


class WindowDeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_qt()
        import main
        cls.main = main
        cls.app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        main = self.main
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        profile = patch.object(main, "STORE", Path(tmp.name) / "chat.json")
        profile.start()
        self.addCleanup(profile.stop)
        self.enterContext(patch.dict(
            os.environ, LOCALAGENT_NO_BOOTSTRAP="1",
            LOCALAGENT_GLASS="off"))
        self.enterContext(patch.object(main.Services, "start"))
        self.w = main.Window()
        self.addCleanup(self.w.close)
        self.w.create()
        self.w.model.setCurrentText("demo")
        self.now = [1000.0]
        self.engine = task_engine.TaskEngine(
            deadline_seconds=10, clock=lambda: self.now[0])
        self.engine.transition("RUNNING")
        self.engine.calls_made = 1
        self.engine.note_result("calculate", "ok")
        self.w.task_engine = self.engine
        self.w.task_recorded = False
        self.w.task_started_at = time.time()

    def _deferred(self):
        self.w._deferred_tools = True
        with patch.object(self.w, "_save_busy", return_value=False), \
                patch.object(self.w, "request") as request:
            self.w._save_finished()
        return request

    def test_async_save_expiry_is_timeout_not_cancel(self):
        self.now[0] += 11
        request = self._deferred()
        request.assert_not_called()
        self.assertEqual(self.w.task_history.records[0]["state"],
                         "PARTIAL")
        self.assertEqual(self.w.status.text(),
                         self.w.words["task_timeout"])

    def test_async_save_pause_holds_until_resume(self):
        self.assertTrue(self.engine.pause())
        request = self._deferred()
        request.assert_not_called()
        self.assertTrue(self.w._paused_tools)
        self.assertEqual(self.w.task_history.records, [])
        with patch.object(self.w, "request") as resumed:
            self.w.toggle_pause()
            resumed.assert_called_once_with(True)
        self.assertFalse(self.w._paused_tools)

    def test_async_save_stop_is_user_cancellation(self):
        self.w.computer.stop.set()
        request = self._deferred()
        request.assert_not_called()
        self.assertEqual(self.w.task_history.records[0]["state"],
                         "PARTIAL")
        self.assertEqual(self.w.status.text(),
                         self.w.extra["generation_stopped"])

    def test_precheck_never_starts_after_deadline(self):
        self.w.messages.append({"role": "user", "content": "hello"})
        self.now[0] += 11
        captured = {}
        client = Mock()
        with patch.object(self.w, "start",
                          side_effect=lambda k, d, prepare=None:
                          captured.update(prepare=prepare)), \
                patch.object(self.main.model_client, "select_client",
                             return_value=client):
            self.w.request(False)
            with self.assertRaises(TimeoutError):
                captured["prepare"](threading.Event())
        client.capabilities.assert_not_called()

    def test_plan_result_after_deadline_never_asks_approval(self):
        self.w.turn_specs = tools.specs()
        self.w.worker = Mock()
        client = Mock()

        def slow_plan(*args, **kwargs):
            self.assertLessEqual(kwargs["deadline"], 10)
            self.now[0] += 11
            return ('{"steps":[{"title":"Calculate",'
                    '"tool":"calculate"}]}')

        client.chat_once.side_effect = slow_plan
        with patch.object(self.main.model_client, "select_client",
                          return_value=client), \
                patch.object(self.main, "approval_dialog") as dialog:
            with self.assertRaises(core.StreamCancelled):
                self.w._make_agent_plan(
                    "demo", "calculate", threading.Event())
        dialog.assert_not_called()
        self.assertEqual(self.w._plan_outcome, "timeout")

    def _fake_tool_worker(self):
        worker = Mock()
        worker.results = [{"role": "tool", "tool_name": "calculate",
                           "content": "2", "_status": "ok"}]
        worker.calls = [("calculate", {"expression": "1+1"})]
        worker.cancel_event = threading.Event()
        worker.error = ""
        return worker

    def test_tools_done_pause_defers_continuation(self):
        self.w.messages.append({"role": "user", "content": "calc"})
        self.w.pending_answer = ""
        self.w.pending_calls = [{"function": {"name": "calculate"}}]
        self.assertTrue(self.engine.pause())
        self.w.tool_worker = self._fake_tool_worker()
        with patch.object(self.w, "request") as request:
            self.w.tools_done()
            request.assert_not_called()
            self.assertTrue(self.w._paused_tools)
            self.assertEqual(self.w.task_history.records, [])
            self.w.toggle_pause()
            request.assert_called_once_with(True)

    def test_tools_done_expiry_is_timeout_not_cancel(self):
        self.w.messages.append({"role": "user", "content": "calc"})
        self.w.pending_answer = ""
        self.w.pending_calls = [{"function": {"name": "calculate"}}]
        self.now[0] += 11
        self.w.tool_worker = self._fake_tool_worker()
        with patch.object(self.w, "request") as request:
            self.w.tools_done()
        request.assert_not_called()
        self.assertEqual(self.w.task_history.records[0]["state"],
                         "PARTIAL")
        self.assertEqual(self.w.status.text(),
                         self.w.words["task_timeout"])


if __name__ == "__main__":
    unittest.main()


class EmbedVisionDeadlineTests(unittest.TestCase):
    def test_embed_budget_covers_precheck(self):
        import core
        import model_client
        transport = model_client._CoreTransport()
        with patch.object(core, "require_local_model") as require, \
                patch.object(core, "local_request") as request:
            request.return_value.__enter__.return_value.json.return_value = {
                "embeddings": [[1.0]]}
            transport.embed("m", ["x"], deadline=3.0)
            require.assert_called_once_with("m", timeout=3.0)
            self.assertLessEqual(request.call_args.kwargs["deadline"], 3.0)
            with self.assertRaises(TimeoutError):
                transport.embed("m", ["x"], deadline=0)

    def test_vision_receives_remaining_budget(self):
        import desktop
        seen = {}

        def vision(image, width, height, target, deadline=None):
            seen["deadline"] = deadline
            return {"x": 1, "y": 1, "confidence": 1}

        desk = desktop.Desktop(None, vision=vision)
        bounded = desk._vision_bounded(lambda: 2.5)
        bounded(b"img", 10, 10, "button")
        self.assertEqual(seen["deadline"], 2.5)
        with self.assertRaises(desktop.DeadlineExceeded):
            desk._vision_bounded(lambda: 0)(b"img", 10, 10, "button")
