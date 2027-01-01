"""Second final-polish batch regressions.

Counts/history consistency, updater tag binding, finish locking and
terminal edges, approval pause/timeout semantics, DPAPI v1 migration,
privacy inventory, a11y tails, silent-truncation flags, MCP suspended
launch + dropped-tool warnings, corrupt-profile quarantine, and
hardware-sized bootstrap model + disk precheck.
"""
import base64
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import isolate_profile, require_qt

require_qt()
import bootstrap
import core
import knowledge
import main
import mcp
import panels
import privacy
import storage
import task_engine
import task_history
import tools
import updater
import web
import workers

app = main.QApplication.instance() or main.QApplication([])


def running_engine(**kwargs):
    engine = task_engine.TaskEngine(**kwargs)
    engine.transition("RUNNING")
    return engine


class CountConsistencyTests(unittest.TestCase):
    def test_pre_admit_rejections_do_not_break_history_record(self):
        engine = running_engine()
        offered = tools.specs(web_enabled=True)
        cancel = threading.Event()
        # Unknown tool, missing args, duplicate: all pre-admission.
        tools.dispatch([("nope", {})], offered, 0, lambda *a: True,
                       cancel, engine=engine)
        tools.dispatch([("calculate", {})], offered, 0, lambda *a: True,
                       cancel, engine=engine)
        call = [("calculate", {"expression": "1+1"})]
        tools.dispatch(call, offered, 0, lambda *a: True, cancel,
                       engine=engine)
        tools.dispatch(call, offered, 1, lambda *a: True, cancel,
                       engine=engine)  # duplicate -> blocked
        self.assertEqual(engine.finish(), "PARTIAL")  # blocked bars COMPLETED
        record = engine.record()
        self.assertEqual(record["counts"],
                         {"admitted": 1, "ok": 1, "failed": 0, "denied": 0,
                          "blocked": 3, "timeout": 0})
        with tempfile.TemporaryDirectory() as tmp:
            history = task_history.TaskHistory(tmp)
            history.append(record)  # must not raise / be dropped
            self.assertEqual(len(history.records), 1)
            self.assertEqual(history.error, "")

    def test_admitted_denial_and_timeout_count_separately(self):
        engine = running_engine()
        offered = tools.specs(web_enabled=True)
        tools.dispatch([("calculate", {"expression": "1"})], offered, 0,
                       lambda *a: False, threading.Event(), engine=engine)

        class Approver:
            approval_timed_out = True

            def ask(self, text, preview):
                return False

        result = tools.dispatch(
            [("calculate", {"expression": "2"})], offered, 1,
            Approver().ask, threading.Event(), engine=engine)
        self.assertEqual(result[0]["_status"], "timeout")
        self.assertIn("timed out", result[0]["content"])
        engine.finish(ok=False)
        counts = engine.record()["counts"]
        self.assertEqual((counts["admitted"], counts["denied"],
                          counts["timeout"], counts["failed"]),
                         (2, 1, 1, 0))
        kinds = [e["kind"] for e in engine.record()["events"]]
        self.assertIn("result_timeout", kinds)
        self.assertIn("result_denied", kinds)

    def test_old_four_key_counts_still_readable(self):
        record = {"state": "FAILED", "calls": 2, "events": [],
                  "started": 100.0, "ended": 101.0,
                  "counts": {"admitted": 2, "ok": 1, "failed": 0,
                             "denied": 1}}
        self.assertIsNotNone(task_history.clean_record(record))
        bad = dict(record, counts={"admitted": 1, "ok": 1, "failed": 0,
                                   "denied": 1, "blocked": 0, "timeout": 0})
        bad["calls"] = 1
        self.assertIsNone(task_history.clean_record(bad))

    def test_append_failure_is_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = task_history.TaskHistory(tmp)
            with self.assertRaises(ValueError):
                history.append({"state": "RUNNING", "calls": 0,
                                "events": []})
            self.assertIn("invalid task record", history.error)


class UpdaterTagBindingTests(unittest.TestCase):
    def payload(self, version="9.9.9", asset_version="0.5.1",
                page_version=None):
        body = b"old-exe"
        return {
            "tag_name": "v" + version, "name": "x", "body": "",
            "draft": False, "prerelease": False,
            "html_url": ("https://github.com/zihengyin5/LocalAgent-Desktop"
                         f"/releases/tag/v{page_version or version}"),
            "assets": [{
                "name": "LocalAgent.exe", "size": len(body),
                "browser_download_url": (
                    "https://github.com/zihengyin5/LocalAgent-Desktop"
                    f"/releases/download/v{asset_version}/LocalAgent.exe"),
                "digest": "sha256:" + hashlib.sha256(body).hexdigest(),
            }],
        }

    def test_old_asset_under_new_tag_rejected(self):
        release = updater.parse_release(self.payload())
        self.assertEqual(release.asset_url, "")
        self.assertEqual(release.sha256, "")

    def test_wrong_page_tag_falls_back(self):
        release = updater.parse_release(
            self.payload(asset_version="9.9.9", page_version="0.5.1"))
        self.assertEqual(release.page_url, updater.RELEASES_URL)
        self.assertIn("/download/v9.9.9/", release.asset_url)

    def test_download_rechecks_tag(self):
        release = updater.parse_release(
            self.payload(version="0.5.1", asset_version="0.5.1"))
        forged = updater.Release(
            version="9.9.9", tag="v9.9.9", name="", notes="",
            page_url=release.page_url, asset_name=release.asset_name,
            asset_url=release.asset_url, asset_size=release.asset_size,
            sha256=release.sha256)
        with self.assertRaises(updater.UpdateError):
            updater.download(forged, get=lambda *a, **k: None)


class FinishTests(unittest.TestCase):
    def test_verifying_to_interrupted(self):
        engine = running_engine()
        engine.transition("VERIFYING")
        self.assertEqual(engine.finish(interrupted=True), "INTERRUPTED")

    def test_finish_holds_lock(self):
        engine = running_engine()
        seen = []
        original = engine.transition

        def spy(state):
            # Another thread must not be able to take the lock
            # while finish() is walking states.
            probe = threading.Thread(
                target=lambda: seen.append(
                    engine._lock.acquire(timeout=0.2)))
            probe.start()
            probe.join(2)
            if seen and seen[-1]:
                engine._lock.release()
            return original(state)

        engine.transition = spy
        engine.finish()
        self.assertTrue(seen and not any(seen))

    def test_worker_error_finishes_failed_not_cancelled(self):
        isolate_profile(self, main)
        window = main.Window()
        self.addCleanup(window.close)
        engine = running_engine()
        window.task_engine = engine
        window.task_recorded = False
        window.task_started_at = time.time()
        worker = workers.ToolWorker(
            [("calculate", {"expression": "1"})], [], 0, None, None,
            engine=engine)
        worker.error = "boom"
        window.tool_worker = worker
        window.lock()
        window.tools_done()
        self.assertEqual(engine.state, "FAILED")
        self.assertEqual(window.task_history.records[0]["state"], "FAILED")


class ApprovalPauseTests(unittest.TestCase):
    def test_pause_freezes_approval_wait(self):
        engine = running_engine(deadline_seconds=0.4)
        worker = workers.ToolWorker([], [], 0, None, None, engine=engine)
        result = []
        thread = threading.Thread(
            target=lambda: result.append(worker.ask("run?", None)))
        thread.start()
        deadline = time.monotonic() + 2
        while engine.state != "WAITING_APPROVAL" \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(engine.pause())
        time.sleep(0.6)  # past the unpaused deadline
        self.assertTrue(thread.is_alive())  # not auto-denied
        self.assertFalse(worker.approval_timed_out)
        engine.resume()
        worker.approved = True
        worker.decision.set()
        thread.join(2)
        self.assertEqual(result, [True])

    def test_timeout_flag_set_on_deadline(self):
        engine = running_engine(deadline_seconds=0.05)
        worker = workers.ToolWorker([], [], 0, None, None, engine=engine)
        self.assertFalse(worker.ask("run?", None))
        self.assertTrue(worker.approval_timed_out)

    def test_user_refusal_is_not_timeout(self):
        engine = running_engine()
        worker = workers.ToolWorker([], [], 0, None, None, engine=engine)
        worker.needs.connect(lambda *a: worker.decision.set())
        self.assertFalse(worker.ask("run?", None))
        self.assertFalse(worker.approval_timed_out)


class PrivacyAndMigrationTests(unittest.TestCase):
    def test_profile_files_include_setup_and_lock(self):
        self.assertIn("setup.json", privacy.PROFILE_FILES)
        self.assertIn("app.lock", privacy.PROFILE_FILES)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "setup.json").write_text("{}")
            report = privacy.inventory(tmp)
            names = {f["name"]: f["size"] for f in report["files"]}
            self.assertEqual(names["setup.json"], 2)
            self.assertIn("app.lock", names)

    def test_privacy_hint_mentions_plaintext_elsewhere(self):
        for lang in ("English", "中文", "日本語"):
            hint = panels.labels(lang)["privacy_hint"]
            self.assertIn("DPAPI", hint)
            self.assertTrue(any(word in hint for word in
                                ("plain JSON", "明文 JSON", "平文 JSON")))

    def test_v1_envelope_migrates_to_v2_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.json"
            plain = json.dumps({"a": 1}).encode()
            envelope = {"__localagent_dpapi_v1__":
                        base64.b64encode(b"cipher:" + plain).decode()}
            path.write_text(json.dumps(envelope))

            def fake_dpapi(data, protect):
                if protect:
                    return b"cipher:" + data
                assert data.startswith(b"cipher:")
                return data[len(b"cipher:"):]

            with patch.object(storage, "_WINDOWS", True), \
                    patch.object(storage, "_dpapi", fake_dpapi):
                store = storage.JsonFile(path, {}, lambda d: isinstance(d, dict))
                self.assertEqual(store.data, {"a": 1})
                self.assertEqual(store.error, "")
            on_disk = json.loads(path.read_text())
            self.assertIn("__localagent_dpapi_v2__", on_disk)


class UiTailTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)
        self.window = main.Window()
        self.addCleanup(self.window.close)

    def test_status_accessible_name_follows_text(self):
        self.window.setStatus("hello status", "warning")
        self.assertEqual(self.window.status.accessibleName(), "hello status")
        self.window.setStatus("next", "warning")  # same level path
        self.assertEqual(self.window.status.accessibleName(), "next")

    def test_compact_button_tooltips(self):
        for button in (self.window.desktopButton, self.window.mcpButton,
                       self.window.tasksButton, self.window.privacyButton,
                       self.window.catalogButton, self.window.install,
                       self.window.check, self.window.updateButton):
            self.assertTrue(button.toolTip(), button)

    def test_compare_outputs_accessible_names(self):
        panel = panels.ComparePanel(
            self.window, ["qwen2.5:7b", "llama3.1:8b"])
        self.addCleanup(panel.close)
        for output in panel.outputs:
            self.assertTrue(output.accessibleName())

    def test_catalog_hint_japanese_ram_vram(self):
        hint = panels.labels("日本語")["catalog_hint"]
        self.assertIn("RAM + VRAM", hint)


class TruncationFlagTests(unittest.TestCase):
    def test_fetch_marks_truncation_inside_cap(self):
        body = ("x" * (web.MAX_TEXT + 5000)).encode()
        resolver = lambda *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 443))]
        _url, _title, text = web.fetch(
            "https://example.com/", resolver,
            connector=lambda *a: (200, {"content-type": "text/plain"},
                                  body))
        self.assertLessEqual(len(text), web.MAX_TEXT)
        self.assertIn("[truncated:", text)

    def test_format_results_marks_truncation(self):
        results = [{"title": "t" * 200, "url": "https://example.com/",
                    "snippet": "s" * 400} for _ in range(40)]
        text = web.format_results("q", results)
        self.assertLessEqual(len(text), web.MAX_TEXT)
        self.assertIn("[truncated:", text)

    def test_trim_overflow(self):
        messages = [{"role": "system", "content": "s"},
                    {"role": "user", "content": "x" * 30000}]
        self.assertTrue(core.trim_overflow(messages))
        self.assertFalse(core.trim_overflow(messages[:1] + [
            {"role": "user", "content": "hi"}]))


class KnowledgeFlagTests(unittest.TestCase):
    def test_rebuild_counts_unreadable_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "docs"
            (root / "sub").mkdir(parents=True)
            (root / "a.txt").write_text("hello world")
            (root / "sub" / "b.txt").write_text("secret plans")
            index = knowledge.KnowledgeIndex(Path(tmp) / "profile")
            real_scandir = os.scandir

            def guarded(path):
                if str(path).endswith("sub"):
                    raise PermissionError("denied")
                return real_scandir(path)

            with patch.object(knowledge.os, "scandir", guarded):
                stats = index.rebuild(str(root))
            self.assertGreaterEqual(stats["errors"], 1)
            self.assertGreaterEqual(stats["skipped"], 1)

    def test_scope_all_broken_library_counts_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "docs"
            root.mkdir()
            (root / "a.txt").write_text("hello world")
            index = knowledge.KnowledgeIndex(Path(tmp) / "profile")
            index.rebuild(str(root))
            other = index.create_library("other")
            index.select_library(other)
            index.rebuild(str(root))
            # Break the first library's root, search all from second.
            libraries = index.file.data["libraries"]
            libraries[0]["root"] = str(Path(tmp) / "gone")
            index.file.data["libraries"] = libraries
            hits = index.search("hello", scope="all")
            self.assertTrue(hits)
            self.assertGreaterEqual(index.last_search_skipped, 1)


class McpWarningTests(unittest.TestCase):
    def manager_with_tools(self, tool_names, truncated=False):
        config = MagicMock()
        config.enabled_servers.return_value = {
            "srv": {"command": "srv", "args": [], "env": {},
                    "cwd": "", "enabled": True}}
        manager = mcp.McpManager(config)
        client = MagicMock()
        client.name = "srv"
        client.cfg = config.enabled_servers()["srv"]
        client.tools = [{"name": n} for n in tool_names]
        client.tools_truncated = truncated
        return manager, client

    def test_name_collision_warns(self):
        # "a.b" and "a_b" both clean to a_b.
        manager, client = self.manager_with_tools(["a.b", "a_b", "ok"])
        specs = manager.refresh([client])
        self.assertEqual(len(specs), 2)
        self.assertEqual(manager.dropped_tools, 1)
        self.assertIn("srv", manager.warnings)

    def test_cap_and_truncation_warn(self):
        manager, client = self.manager_with_tools(
            [f"tool{i}" for i in range(130)], truncated=True)
        specs = manager.refresh([client])
        self.assertEqual(len(specs), 128)
        self.assertGreaterEqual(manager.dropped_tools, 3)
        self.assertIn("128", manager.warnings["srv"])

    def test_suspended_launch_order_and_resume_failure_kills(self):
        client = mcp.McpClient("srv", {"command": "srv", "args": [],
                                       "env": {}, "cwd": ""})
        launch = MagicMock()
        launch.command = "/bin/srv"
        launch.args = ()
        launch.cwd = "/tmp"
        launch.env = ()
        client._reviewed = launch
        proc = MagicMock()
        proc.pid = 4242
        order = []
        with patch.object(mcp, "_launch_details", return_value=launch), \
                patch.object(mcp.os, "name", "nt"), \
                patch.object(mcp.subprocess, "Popen",
                             return_value=proc) as popen, \
                patch.object(mcp, "_apply_job_limits",
                             side_effect=lambda p: order.append("job") or 7), \
                patch.object(mcp, "_resume_suspended",
                             side_effect=lambda p: order.append("resume")
                             or False), \
                patch.object(client, "close",
                             side_effect=lambda: order.append("close")):
            with self.assertRaises(mcp.McpError):
                client.start()
        flags = popen.call_args.kwargs["creationflags"]
        self.assertTrue(flags & mcp.CREATE_SUSPENDED)
        self.assertEqual(order, ["job", "resume", "close"])


class QuarantineTests(unittest.TestCase):
    def test_corrupt_chat_quarantined_and_fresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.json"
            path.write_text("{not json")
            states = []
            chats, recovery = core.load_recovering(path, states)
            self.assertEqual(chats, [[]])
            self.assertIn("chat.json.corrupt-", recovery)
            self.assertFalse(path.exists())
            backups = list(Path(tmp).glob("chat.json.corrupt-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(), "{not json")
            core.save(path, chats, states)  # fresh file writable
            self.assertTrue(path.exists())

    def test_corrupt_setup_marker_reset_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "setup.json"
            path.write_text("garbage{")
            recovery = []
            self.assertEqual(bootstrap.load_marker(path, recovery), {})
            self.assertEqual(len(recovery), 1)
            bootstrap.save_marker(path, setup_declined=True)
            self.assertTrue(bootstrap.load_marker(path)["setup_declined"])
            self.assertEqual(len(list(Path(tmp).glob("setup.json.corrupt-*"))), 1)

    def test_quarantine_refuses_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "real.json"
            target.write_text("{}")
            link = Path(tmp) / "chat.json"
            try:
                link.symlink_to(target)
            except OSError:
                self.skipTest("symlinks unavailable")
            self.assertIsNone(storage.quarantine(link))
            self.assertTrue(target.exists())


class BootstrapModelTests(unittest.TestCase):
    def test_default_model_by_hardware(self):
        small = {"ram": 4, "available": 3, "vram": 0, "free_vram": 0}
        big = {"ram": 64, "available": 60, "vram": 24, "free_vram": 24}
        self.assertNotEqual(bootstrap.default_model(small), "qwen2.5:7b")
        self.assertEqual(bootstrap.default_model(big), "qwen2.5:14b")

    def test_disk_precheck(self):
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.check_disk_space("qwen2.5:7b", free_bytes=1024)
        self.assertIsNotNone(bootstrap.check_disk_space(
            "qwen2.5:7b", free_bytes=100 * 1024**3))
        self.assertIsNone(bootstrap.check_disk_space(
            "unknown:1b", free_bytes=0))

    def test_pull_model_checks_disk_before_stream(self):
        with patch.object(bootstrap.core, "stream") as stream:
            with self.assertRaises(bootstrap.BootstrapError):
                with patch.object(bootstrap, "check_disk_space",
                                  side_effect=bootstrap.BootstrapError("no")):
                    bootstrap.pull_model("qwen2.5:7b")
            stream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
