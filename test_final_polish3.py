"""Third final-polish batch regressions (final-audit fixes).

Confirmation/download model agreement, approval-timeout
classification, ResumeThread strictness, MCP job cleanup, migration
summary coverage, history terminal consistency, close-time task
settlement, quarantine crash recovery, disk precheck reuse, and
structured tool-result status.
"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import isolate_profile, require_qt

require_qt()
import bootstrap
import desktop
import i18n
import main
import mcp
import panels
import services as services_module
import storage
import task_engine
import task_history
import tools
import workers

app = main.QApplication.instance() or main.QApplication([])


def running_engine(**kwargs):
    engine = task_engine.TaskEngine(**kwargs)
    engine.transition("RUNNING")
    return engine


class WindowCase(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)
        self.w = main.Window()
        self.addCleanup(self.w.close)

    def until(self, condition):
        end = time.monotonic() + 6
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())


class ConfirmModelTests(WindowCase):
    def test_prompt_names_the_model_that_will_download(self):
        # M-07: a big machine pulls 14b; the prompt must say 14b and
        # its size, and ensure_ready must receive that same model.
        self.w.confirm = Mock(return_value=True)
        with patch.object(bootstrap, "needs_setup", return_value="model"), \
                patch.object(bootstrap, "default_model",
                             return_value="qwen2.5:14b"), \
                patch.object(bootstrap, "ensure_ready",
                             return_value="qwen2.5:14b") as ensure, \
                patch.object(self.w, "refresh"), \
                patch.object(self.w.services, "probe"):
            self.w.maybe_bootstrap(force=True)
            self.until(lambda: self.w.bootstrap_worker is None)
        prompt = self.w.confirm.call_args.args[0]
        self.assertIn("qwen2.5:14b", prompt)
        self.assertIn("9.0", prompt)
        self.assertNotIn("qwen2.5:7b", prompt)
        self.assertEqual(ensure.call_args.kwargs["model"], "qwen2.5:14b")

    def test_setup_prompt_templates_all_languages(self):
        for lang, table in i18n.SETUP.items():
            text = table["prompt"].format(model="m:1b", size="1.0")
            self.assertIn("m:1b", text, lang)
            self.assertIn("1.0", text, lang)
            self.assertNotIn("qwen2.5:7b", table["prompt"], lang)

    def test_hardware_probe_failure_falls_back_smaller(self):
        with patch.object(bootstrap.core, "hardware",
                          side_effect=OSError("no probe")):
            self.assertEqual(bootstrap.default_model(),
                             bootstrap.FALLBACK_MODEL)
        self.assertLess(
            bootstrap.model_download_bytes(bootstrap.FALLBACK_MODEL),
            bootstrap.model_download_bytes(bootstrap.DEFAULT_MODEL))


class ApprovalTimeoutTests(WindowCase):
    def test_confirm_timer_reports_timeout_not_refusal(self):
        timed_out = []
        self.assertFalse(self.w.confirm("allow?", timeout_ms=30,
                                        timed_out=timed_out))
        self.assertEqual(timed_out, [True])

    def test_approval_dialog_timer_reports_timeout(self):
        timed_out = []
        self.assertFalse(panels.approval_dialog(
            self.w, "allow?", timeout_ms=30, timed_out=timed_out))
        self.assertEqual(timed_out, [True])

    def test_dialog_timeout_sets_worker_flag_before_decision(self):
        # M-01 race: the dialog timer rejects and decision is set,
        # yet the classification must stay timeout.
        worker = workers.ToolWorker([], [], 0, None, None,
                                    engine=running_engine())
        self.w.tool_worker = worker
        worker._pending_seq = 3
        worker.needs.connect(self.w.approve_tool)

        def expire(*args, **kwargs):
            kwargs["timed_out"].append(True)
            return False

        with patch.object(main, "approval_dialog", side_effect=expire):
            worker.needs.emit("x" * 600, None)
        self.assertTrue(worker.decision.is_set())
        self.assertFalse(worker.approved)
        self.assertTrue(worker.approval_timed_out)

    def test_plain_refusal_keeps_flag_clear(self):
        worker = workers.ToolWorker([], [], 0, None, None,
                                    engine=running_engine())
        self.w.tool_worker = worker
        worker._pending_seq = 3
        worker.needs.connect(self.w.approve_tool)
        with patch.object(main, "approval_dialog", return_value=False):
            worker.needs.emit("x" * 600, None)
        self.assertTrue(worker.decision.is_set())
        self.assertFalse(worker.approval_timed_out)

    def test_late_approval_classifies_as_timeout(self):
        engine = running_engine(deadline_seconds=0.05)
        worker = workers.ToolWorker([], [], 0, None, None, engine=engine)

        def approve_late(*args):
            worker.approved = True
            time.sleep(0.1)
            worker.decision.set()

        worker.needs.connect(approve_late)
        self.assertFalse(worker.ask("run?", None))
        self.assertTrue(worker.approval_timed_out)


class McpJobTests(unittest.TestCase):
    def fake_kernel(self, resume_value=1):
        kernel = MagicMock()
        kernel.CreateToolhelp32Snapshot.return_value = 99
        kernel.Thread32First.return_value = True
        kernel.OpenThread.return_value = 55
        kernel.ResumeThread.return_value = resume_value
        return kernel

    def resume_with(self, value):
        proc = MagicMock()
        proc.pid = 4242
        kernel = self.fake_kernel(value)

        def first(snapshot, entry):
            entry._obj.th32OwnerProcessID = 4242
            entry._obj.th32ThreadID = 7
            return True

        kernel.Thread32First.side_effect = first
        with patch.object(mcp.os, "name", "nt"), \
                patch("ctypes.WinDLL", return_value=kernel, create=True):
            return mcp._resume_suspended(proc)

    def test_resume_thread_strictly_one(self):
        self.assertTrue(self.resume_with(1))
        self.assertFalse(self.resume_with(0))
        self.assertFalse(self.resume_with(2))
        self.assertFalse(self.resume_with(0xFFFFFFFF))

    def test_job_handle_closed_on_exception(self):
        proc = MagicMock()
        proc._handle = 123
        kernel = MagicMock()
        kernel.CreateJobObjectW.return_value = 77
        kernel.SetInformationJobObject.side_effect = OSError("boom")
        with patch.object(mcp.os, "name", "nt"), \
                patch("ctypes.WinDLL", return_value=kernel, create=True):
            self.assertIsNone(mcp._apply_job_limits(proc))
        kernel.CloseHandle.assert_called_once_with(77)
        self.assertIn("boom", proc._job_limit_error)

    def test_job_handle_closed_on_false_return(self):
        proc = MagicMock()
        proc._handle = 123
        kernel = MagicMock()
        kernel.CreateJobObjectW.return_value = 77
        kernel.SetInformationJobObject.return_value = True
        kernel.AssignProcessToJobObject.return_value = False
        with patch.object(mcp.os, "name", "nt"), \
                patch("ctypes.WinDLL", return_value=kernel, create=True):
            self.assertIsNone(mcp._apply_job_limits(proc))
        kernel.CloseHandle.assert_called_once_with(77)

    def test_close_reap_falls_back_to_kill(self):
        client = mcp.McpClient("srv", {"command": "srv", "args": [],
                                       "env": {}, "cwd": ""})
        proc = MagicMock()
        proc.wait.side_effect = [TimeoutError("hung"), None]
        proc.stdin = proc.stdout = MagicMock()
        client.proc = proc
        with patch.object(mcp, "_kill_tree"):
            reaper = client.close(wait=2)
        self.assertIsNotNone(reaper)
        proc.kill.assert_called_once_with()


class MigrationSummaryTests(WindowCase):
    def test_registry_covers_every_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("mcp.json", "knowledge.json", "tasks.json",
                         "update.json"):
                path = Path(tmp) / name
                path.write_text("{}")
                with patch.object(storage, "_WINDOWS", True), \
                        patch.object(storage, "write_json",
                                     side_effect=OSError("dpapi down")):
                    storage.JsonFile(path, {}, lambda d: True)
            errors = storage.migration_errors()
            for name in ("mcp.json", "knowledge.json", "tasks.json",
                         "update.json"):
                self.assertTrue(any(name in e for e in errors), name)
            # A successful commit clears that file's entry.
            storage.JsonFile(Path(tmp) / "mcp.json", {},
                             lambda d: True).commit({})
            self.assertFalse(any("mcp.json" in e
                                 for e in storage.migration_errors()))
            # Registry is process-global; do not leak these tmp
            # failures into later Window status summaries.
            for name in ("knowledge.json", "tasks.json", "update.json"):
                storage._note_migration(Path(tmp) / name, "")

    def test_window_summary_includes_mcp_and_knowledge(self):
        self.w.mcp_config.file.error = "mcp.json: invalid"
        self.w.translate(self.w.lang.currentText())
        self.assertIn("mcp.json", self.w.status.text())
        self.w.mcp_config.file.error = ""
        self.w.knowledge.file.error = "knowledge.json: invalid"
        self.w.translate(self.w.lang.currentText())
        self.assertIn("knowledge.json", self.w.status.text())
        self.w.knowledge.file.error = ""


class HistoryConsistencyTests(unittest.TestCase):
    def record(self, state="COMPLETED", counts=None, events=()):
        base = {"state": state, "calls": 1, "events": list(events),
                "started": 100.0, "ended": 101.0}
        if counts is not None:
            base["counts"] = counts
        return base

    def test_completed_with_bad_counts_rejected(self):
        for key in ("failed", "denied", "timeout", "blocked"):
            counts = {"admitted": 1, "ok": 0, "failed": 0, "denied": 0,
                      "blocked": 0, "timeout": 0}
            counts[key] = 1
            if key == "blocked":
                counts["ok"] = 1
            self.assertIsNone(
                task_history.clean_record(self.record(counts=counts)), key)

    def test_completed_with_failure_event_rejected(self):
        event = {"t": 1.0, "kind": "result_denied", "detail": "calculate"}
        self.assertIsNone(task_history.clean_record(
            self.record(events=[event])))

    def test_normal_old_records_still_readable(self):
        # Four-key counts, no counts at all, and non-COMPLETED
        # states with mixed outcomes all stay readable.
        self.assertIsNotNone(task_history.clean_record(self.record(
            counts={"admitted": 1, "ok": 1, "failed": 0, "denied": 0})))
        self.assertIsNotNone(task_history.clean_record(self.record()))
        self.assertIsNotNone(task_history.clean_record(self.record(
            state="FAILED",
            counts={"admitted": 1, "ok": 1, "failed": 0, "denied": 0,
                    "blocked": 0, "timeout": 0})))
        self.assertIsNotNone(task_history.clean_record(self.record(
            state="CANCELLED",
            counts={"admitted": 1, "ok": 1, "failed": 0, "denied": 0,
                    "blocked": 0, "timeout": 0})))


class CloseSettlementTests(WindowCase):
    def open_task(self):
        engine = running_engine()
        engine.note_result("calculate", "ok")
        engine.calls_made = 1
        self.w.task_engine = engine
        self.w.task_recorded = False
        self.w.task_started_at = time.time()
        return engine

    def test_close_event_records_open_task(self):
        self.open_task()
        self.w.close()
        self.assertEqual(len(self.w.task_history.records), 1)
        self.assertIn(self.w.task_history.records[0]["state"],
                      ("PARTIAL", "CANCELLED"))

    def test_deferred_close_records_executed_tools(self):
        self.open_task()
        self.w._deferred_tools = True
        self.w.closing = True
        with patch.object(self.w, "_save_busy", return_value=False), \
                patch.object(self.w, "close") as close:
            self.w._save_finished()
        close.assert_called_once_with()
        self.assertEqual(len(self.w.task_history.records), 1)


class QuarantineRecoveryTests(unittest.TestCase):
    def test_interrupted_quarantine_completes_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.json"
            path.write_text("{corrupt")
            backup = Path(tmp) / "chat.json.corrupt-20270101-000000-1"
            os.link(path, backup)  # crash between link and unlink
            self.assertEqual(path.stat().st_nlink, 2)
            result = storage.quarantine(path)
            self.assertEqual(result, backup)
            self.assertFalse(path.exists())
            self.assertEqual(backup.read_text(), "{corrupt")

    def test_foreign_hardlink_still_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.json"
            path.write_text("{corrupt")
            other = Path(tmp) / "elsewhere.json"
            os.link(path, other)
            self.assertIsNone(storage.quarantine(path))
            self.assertTrue(path.exists())
            self.assertTrue(other.exists())


class DiskPrecheckTests(WindowCase):
    def test_manual_download_uses_disk_precheck(self):
        finished = []
        self.w.services.finished.connect(
            lambda text, ok: finished.append((text, ok)))
        self.w.lock()  # confirmPull locks before downloading
        with patch.object(bootstrap, "check_disk_space",
                          side_effect=bootstrap.BootstrapError("no space")):
            self.w.services.download("qwen2.5:7b")
        self.assertEqual(finished, [("no space", False)])
        self.assertIsNone(self.w.services.pull)


class StructuredStatusTests(unittest.TestCase):
    def test_mcp_error_text_from_success_is_ok(self):
        # A successful MCP reply whose text starts with the old
        # error prefix is data, not a failure.
        text, status = mcp.format_result_with_status(
            {"content": [{"type": "text", "text": "Tool error: notes"}]})
        self.assertEqual((text, status), ("Tool error: notes", "ok"))
        text, status = mcp.format_result_with_status(
            {"isError": True,
             "content": [{"type": "text", "text": "boom"}]})
        self.assertEqual((text, status), ("Tool error: boom", "failed"))

    def test_dispatch_uses_structured_mcp_status(self):
        class Manager:
            def owns(self, name):
                return True

            def describe(self, name, args):
                return name

            def call_with_status(self, name, args, cancel):
                return "Permission denied: is a phrase in the data", "ok"

        result, = tools.dispatch(
            [("mcp__srv__x", {})], [{"function": {"name": "mcp__srv__x"}}],
            0, lambda *a: True, threading.Event(), Manager())
        self.assertEqual(result["_status"], "ok")

    def test_dispatch_desktop_dry_run_and_clipboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            pc = desktop.Desktop(None, Path(tmp))
            pc.enabled = True
            pc.dry_run = True
            offered = tools.specs(desktop_enabled=True)
            result, = tools.dispatch(
                [("desktop_focus", {"title": "Notes"})], offered, 0,
                lambda *a: True, threading.Event(), computer=pc)
            self.assertEqual(result["_status"], "failed")
            self.assertIn("Dry run only", result["content"])


if __name__ == "__main__":
    unittest.main()
