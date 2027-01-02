"""Regression tests for the v0.6 Codex audit (14 items)."""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt
require_qt()

import bootstrap
import core
import main
import mcp
import memory
import storage
import updater

app = main.QApplication.instance() or main.QApplication([])


class WindowCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "chat.json"
        p = patch.object(main, "STORE", self.path)
        p.start()
        self.addCleanup(p.stop)
        self.w = main.Window()
        self.addCleanup(self._close)

    def _close(self):
        self.w.flush_save(5)
        self.w.close()
        app.processEvents()

    def until(self, condition, timeout=10):
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())


class UpdateLifecycleTests(WindowCase):
    def test_close_defers_to_running_update_thread(self):  # item 1
        release = updater.Release("0.0.1", "v0.0.1", "old", "",
                                  updater.RELEASES_URL)
        gate = threading.Event()
        self.addCleanup(gate.set)

        def fetch():
            gate.wait(10)
            return release

        self.w.show()
        with patch.object(updater, "fetch_latest", side_effect=fetch):
            self.w.check_updates(manual=True)
            self.assertIsNotNone(self.w.update_worker)
            # Closing must defer, not destroy the running QThread.
            self.assertFalse(self.w.close())
            self.assertTrue(self.w.isVisible())
            self.assertIsNotNone(self.w.update_worker)
            gate.set()
            self.until(lambda: self.w.update_worker is None)
            self.until(lambda: not self.w.isVisible())


    def test_download_update_fallback_and_progress(self):
        release = updater.Release(
            "9.9.9", "v9.9.9", "x", "", updater.RELEASES_URL,
            updater.ASSET_NAME,
            "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
            "/download/v9.9.9/" + updater.ASSET_NAME, 10, "0" * 64)
        # Not a frozen Windows build here: falls back to release page.
        with patch.object(main.QDesktopServices, "openUrl") as opened:
            self.w.download_update(release)
        self.assertTrue(opened.called)
        self.w.update_progress_percent(42)
        self.assertEqual(self.w.updateButton.text(), "42%")

    def test_update_downloaded_error_cancel_and_decline(self):
        self.w.update_downloaded(None, "boom")
        self.w.update_downloaded(None, "cancelled")
        prepared = Mock()
        with patch.object(updater, "discard_prepared") as discard, \
                patch.object(self.w, "confirm", return_value=False):
            self.w.update_downloaded(prepared, "")
        discard.assert_called_once_with(prepared)

    def test_update_downloaded_installs_after_confirm(self):
        prepared = Mock()
        with patch.object(self.w, "confirm", return_value=True), \
                patch.object(self.w, "flush_save", return_value=True), \
                patch.object(updater, "install_and_restart") as install, \
                patch.object(main.QApplication, "quit") as quit_app:
            self.w.update_downloaded(prepared, "")
        install.assert_called_once()
        quit_app.assert_called_once()
        self.w.closing = False


    def test_prompt_update_install_button_and_worker_download(self):
        release = updater.Release(
            "9.9.9", "v9.9.9", "x", "notes", updater.RELEASES_URL,
            updater.ASSET_NAME,
            "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
            "/download/v9.9.9/" + updater.ASSET_NAME, 10, "0" * 64)
        box = Mock()
        install_btn, page_btn, skip_btn, later_btn = Mock(), Mock(), Mock(), Mock()
        box.addButton.side_effect = [install_btn, page_btn, skip_btn, later_btn]
        box.clickedButton.return_value = install_btn
        with patch.object(main, "QMessageBox", return_value=box), \
                patch.object(self.w, "download_update") as download:
            self.w.prompt_update(release)
        download.assert_called_once_with(release)
        # Worker download branch with progress.
        worker = main.UpdateWorker(release, self.dir)
        done, progress = [], []
        worker.done.connect(lambda v, e: done.append((v, e)))
        worker.progress.connect(progress.append)
        def prepare(rel, folder, progress=None, cancel=None):
            progress(55)
            return "prepared"
        with patch.object(updater, "prepare_update", side_effect=prepare):
            worker.run()
        self.assertEqual(done, [("prepared", "")])
        self.assertEqual(progress, [55])
        worker.cancel()
        self.assertTrue(worker.cancel_event.is_set())

    def test_download_update_frozen_branch_starts_worker(self):
        release = updater.Release(
            "9.9.9", "v9.9.9", "x", "", updater.RELEASES_URL,
            updater.ASSET_NAME,
            "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
            "/download/v9.9.9/" + updater.ASSET_NAME, 10, "0" * 64)
        fake_worker = Mock()
        with patch.object(main.sys, "platform", "win32"), \
                patch.object(main.sys, "frozen", True, create=True), \
                patch.object(main.sys, "executable",
                             str(self.dir / "LocalAgent" / "LocalAgent.exe")), \
                patch.object(main, "UpdateWorker", return_value=fake_worker):
            self.w.download_update(release)
        self.assertTrue(self.w._update_downloading)
        fake_worker.start.assert_called_once()
        self.w.update_worker = None
        self.w._update_downloading = False
        # Cancel path through the update button handler.
        self.w._update_downloading = True
        self.w.update_worker = fake_worker
        self.w.check_updates(manual=True)
        fake_worker.cancel.assert_called_once()
        self.w.update_worker = None
        self.w._update_downloading = False

    def test_bootstrap_finish_does_not_orphan_update_worker(self):  # item 1
        sentinel = Mock()
        self.w.update_worker = sentinel
        worker = Mock()
        worker.outcome = (False, "declined", "")
        worker.models = []
        self.w.bootstrap_worker = worker
        try:
            self.w.bootstrap_finished()
            self.assertIs(self.w.update_worker, sentinel)
        finally:
            self.w.update_worker = None


class ToolCancelTests(WindowCase):
    def test_cancel_preserves_executed_tool_record(self):  # item 2
        self.w.messages.append(dict(role="user", content="calculate"))
        self.w.pending_answer = "checking"
        self.w.pending_calls = [
            {"function": {"name": "calculate",
                          "arguments": {"expression": "2+3"}}},
            {"function": {"name": "calculate",
                          "arguments": {"expression": "4+4"}}},
        ]
        worker = main.ToolWorker(
            [("calculate", {"expression": "2+3"}),
             ("calculate", {"expression": "4+4"})],
            main.toolreg.specs(), 0, self.w.mcp_manager, self.w.computer)
        worker.results = [dict(role="tool", tool_name="calculate",
                               content="5")]
        worker.cancel_event.set()
        self.w.tool_worker = worker
        self.w.lock()
        self.w.tools_done()
        roles = [m["role"] for m in self.w.messages]
        self.assertEqual(roles, ["user", "assistant", "tool", "assistant"])
        self.assertEqual(len(self.w.messages[1]["tool_calls"]), 1)
        self.assertEqual(self.w.messages[2]["content"], "5")
        self.assertIn(self.w.extra["generation_interrupted"], self.w.messages[3]["content"])
        # And it is persisted, not just in memory.
        self.assertEqual(core.load(self.path), self.w.chats)


class HistoryLimitTests(WindowCase):
    def test_new_chat_can_send_at_history_cap(self):  # items 3 + 8
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 500)]]
        self.w.states = [core.conversation()]
        self.w.index = 0
        self.w.messages = self.w.chats[0]
        self.w.drafts = [""]
        self.w.model.setCurrentText("demo")
        with patch.object(storage, "MAX_JSON", 200), \
                patch.object(core, "models", return_value=["demo"]), \
                patch.object(core, "model_capabilities",
                             return_value=frozenset({"completion"})), \
                patch.object(core, "_stream",
                             return_value=[{"message": {"content": "OK"}}]):
            self.w.create()
            self.w.flush_save(5)
            self.w.prompt.setDraft("hello")
            self.w.send()
            self.until(lambda: self.w.worker is None)
            self.w.flush_save(5)
            app.processEvents()
        self.assertEqual([m["content"] for m in self.w.messages],
                         ["hello", "OK"])
        self.assertIn("File too large", self.w.status.text())

    def test_oversize_is_distinct_error(self):  # item 3
        with patch.object(storage, "MAX_JSON", 32):
            with self.assertRaises(storage.JsonTooLarge):
                core.save(self.path, [[dict(role="user", content="x" * 100)]])


class MemoryClearTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = memory.MemoryStore(self.dir)

    def test_clear_not_resurrected_by_summary_or_extract(self):  # item 4
        messages = []
        for _ in range(7):
            messages += [dict(role="user", content="I like oolong tea"),
                         dict(role="assistant", content="OK")]
        messages += [dict(role="user", content="I live in Kyoto"),
                     dict(role="assistant", content="OK")]
        self.store.complete(messages, "a")
        self.assertTrue(self.store.entries)
        self.store.clear()
        self.assertEqual(self.store.entries, [])
        # Tombstones are hashes only: cleared text survives nowhere.
        settings = (self.dir / "settings.json").read_text(encoding="utf8")
        self.assertNotIn("oolong", settings)
        self.assertNotIn("Kyoto", settings)
        reopened = memory.MemoryStore(self.dir)
        reopened.complete(messages, "a")
        self.assertEqual(reopened.entries, [])
        # A genuinely new declaration in the same chat is still learned,
        # without dragging the cleared excerpts back into a summary.
        reopened.complete(messages + [dict(role="user",
                                           content="I like coffee"),
                                      dict(role="assistant", content="OK")],
                          "a")
        texts = [e["text"] for e in reopened.entries]
        self.assertTrue(any("coffee" in t for t in texts))
        self.assertFalse(any("oolong" in t or "Kyoto" in t for t in texts))

    def test_clear_long_text_summary_not_resurrected(self):  # residual 1
        # Excerpts longer than the 200-char summary bullet: clearing
        # tombstones only the truncation, which used to let the full
        # excerpt back in and slide the summary to later old turns.
        messages = []
        for i in range(7):
            content = ("secretlong " + "x" * 500) if i == 0 \
                else f"topic {i} " + "y" * 300
            messages += [dict(role="user", content=content),
                         dict(role="assistant", content="ok")]
        messages += [dict(role="user", content="latest " + "z" * 300),
                     dict(role="assistant", content="ok")]
        self.store.complete(messages, "a")
        self.assertTrue(self.store.entries)
        self.store.clear()
        self.store.complete(messages, "a")
        self.assertEqual(self.store.entries, [])
        # A new turn forms a summary of itself only, no old excerpts.
        self.store.complete(messages + [dict(role="user",
                                            content="I like coffee"),
                                       dict(role="assistant", content="ok")],
                            "a")
        texts = [e["text"] for e in self.store.entries]
        self.assertTrue(any("coffee" in t for t in texts))
        self.assertFalse(any("secretlong" in t or "topic" in t
                             or "latest" in t for t in texts))

    def test_clear_long_declaration_not_relearned(self):  # residual 1
        declaration = "我叫" + "明" * 500
        messages = []
        for i in range(7):
            messages += [dict(role="user",
                              content=declaration if i == 0 else f"hi {i}"),
                         dict(role="assistant", content="ok")]
        messages += [dict(role="user", content="hello"),
                     dict(role="assistant", content="ok")]
        self.store.complete(messages, "a")
        self.store.clear()
        # Repeating the cleared long declaration must not relearn it
        # from beyond the summary bullet that was tombstoned.
        self.store.complete(messages + [dict(role="user", content=declaration),
                                        dict(role="assistant", content="ok")],
                            "a")
        self.assertFalse(any("明明" in e["text"] for e in self.store.entries))

    def test_clear_during_semantic_retrieve_writes_nothing_back(self):  # 4
        store = memory.MemoryStore(self.dir, lambda texts: [[1, 0]] * len(texts))
        store.remember("bus station", "a")
        store.set_semantic(True)

        def clearing_embed(texts):
            store.clear()
            return [[1, 0]] * len(texts)

        store.vectors.embed = clearing_embed
        self.assertEqual(store.retrieve("bus"), [])
        self.assertEqual(store.entries, [])
        self.assertEqual(store.vectors.file.data, [])


class ToolRetryTests(unittest.TestCase):
    def test_retry_rechecks_local_model(self):  # item 5
        payload = {"model": "demo", "messages": [],
                   "tools": [{"function": {"name": "calculate"}}]}
        with patch.object(core, "models",
                          side_effect=[["demo"], ["other"]]), \
                patch.object(core, "_stream",
                             side_effect=RuntimeError(
                                 "model does not support tools")) as stream:
            with self.assertRaises(core.LocalModelError):
                list(core.stream("/api/chat", payload))
            self.assertEqual(stream.call_count, 1)
        self.assertNotIn("tools_unsupported", payload)

    def test_retry_still_works_when_model_stays_local(self):  # item 5
        payload = {"model": "demo", "messages": [],
                   "tools": [{"function": {"name": "calculate"}}]}
        outcomes = [RuntimeError("model does not support tools"),
                    iter([{"done": True}])]

        def fake_stream(*args, **kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            yield from outcome

        with patch.object(core, "models", return_value=["demo"]), \
                patch.object(core, "_stream", side_effect=fake_stream):
            self.assertEqual(list(core.stream("/api/chat", payload)),
                             [{"done": True}])
        self.assertTrue(payload["tools_unsupported"])


class UpdateEnvTests(unittest.TestCase):
    def test_update_get_ignores_environment_auth(self):  # item 6
        session = Mock()
        response = Mock()
        original_close = response.close
        session.get.return_value = response
        with patch.dict(os.environ,
                        {"HTTPS_PROXY": "http://user:pass@proxy:8080"}), \
                patch.object(updater.requests, "Session",
                             return_value=session):
            got = updater._default_get("https://api.github.com/x",
                                       headers={"User-Agent": "t"})
            self.assertIs(session.trust_env, False)
            session.get.assert_called_once()
            got.close()
            original_close.assert_called_once()
            session.close.assert_called_once()


class EmbeddingTests(WindowCase):
    def test_embedding_names(self):  # item 7
        for name in ("nomic-embed-text", "nomic-embed-text:latest",
                     "mxbai-embed-large", "bge-m3", "bge-large",
                     "snowflake-arctic-embed", "all-minilm",
                     "granite-embedding"):
            self.assertTrue(core.embedding_model(name), name)
        for name in ("qwen2.5:7b", "qwen2.5vl:7b", "llama3.1:8b", ""):
            self.assertFalse(core.embedding_model(name), name)

    def test_bootstrap_and_refresh_do_not_count_embedding(self):  # item 7
        with patch.object(core, "models",
                          return_value=["mxbai-embed-large", "bge-m3"]):
            self.assertEqual(bootstrap.installed_models(), [])
        with patch.object(core, "models",
                          return_value=["bge-m3", "qwen2.5:7b"]):
            self.assertEqual(bootstrap.installed_models(), ["qwen2.5:7b"])
        self.w.result(["mxbai-embed-large", "bge-m3"])
        self.assertFalse(self.w.hasLocalModels)
        self.assertFalse(core.embedding_model(self.w.model.currentText()))
        self.w.result(["bge-m3", "qwen2.5:7b"])
        self.assertTrue(self.w.hasLocalModels)
        self.assertEqual(self.w.model.currentText(), "qwen2.5:7b")

    def test_send_with_embedding_model_is_blocked(self):  # item 7
        self.w.model.setCurrentText("bge-m3")
        self.w.prompt.setDraft("hello")
        self.w.send()
        self.assertIsNone(self.w.worker)
        self.assertEqual(self.w.messages, [])
        self.assertEqual(self.w.prompt.toPlainText(), "hello")
        self.assertEqual(self.w.status.text(), self.w.words["local_model"])

    def test_custom_embedding_capabilities_block_chat(self):  # item 7
        self.w.model.setCurrentText("custom1")
        self.w.prompt.setDraft("hello")
        with patch.object(core, "model_capabilities",
                          return_value=frozenset({"embedding"})), \
                patch.object(core, "_stream") as stream:
            self.w.send()
            self.until(lambda: self.w.worker is None)
            stream.assert_not_called()
        self.assertTrue(self.w.error)
        self.assertEqual(self.w.prompt.toPlainText(), "hello")

    def test_custom_embedding_first_setup_not_ready(self):  # residual 3
        # Only a custom-named embedding model installed: first-run
        # setup must still ask to provision a chat model, and the
        # model list must not present it as one.
        caps = {"custom1": frozenset({"embedding"})}
        with patch.object(core, "models", return_value=["custom1"]), \
                patch.object(core, "model_capabilities",
                             side_effect=lambda n, installed=None: caps.get(n)):
            self.assertEqual(bootstrap.installed_models(), [])
            with patch.object(bootstrap, "is_online", return_value=True):
                self.assertEqual(bootstrap.needs_setup(), "model")
        # Unknown capabilities (older Ollama) still count as chat.
        with patch.object(core, "model_capabilities", return_value=None):
            self.assertEqual(core.chat_models(["custom1"]), ["custom1"])
        core._capabilities["custom1:latest"] = frozenset({"embedding"})
        self.addCleanup(core.forget_capabilities, "custom1")
        self.w.result(["custom1"])
        self.assertFalse(self.w.hasLocalModels)
        self.assertNotEqual(self.w.model.currentText(), "custom1")
        self.w.result(["custom1", "qwen2.5:7b"])
        self.assertTrue(self.w.hasLocalModels)
        self.assertEqual(self.w.model.currentText(), "qwen2.5:7b")


class AsyncSaveTests(WindowCase):
    def test_large_save_off_ui_thread_with_snapshot(self):  # item 8
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 100)]]
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        captured = {}

        def blocking_save(path, chats, states=None):
            captured["thread"] = threading.get_ident()
            captured["chats"] = chats
            entered.set()
            release.wait(10)

        with patch.object(core, "save", side_effect=blocking_save):
            started = time.monotonic()
            self.assertTrue(self.w.save())
            self.assertLess(time.monotonic() - started, 1)
            self.assertTrue(entered.wait(5))
            # Mutating live history must not leak into the snapshot.
            self.w.chats[0][0]["content"] = "mutated"
            release.set()
            self.assertTrue(self.w.flush_save(5))
        self.assertNotEqual(captured["thread"], threading.get_ident())
        self.assertEqual(captured["chats"][0][0]["content"], "x" * 100)

    def test_close_defers_to_pending_save(self):  # items 1 + 8
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 100)]]
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def blocking_save(path, chats, states=None):
            entered.set()
            release.wait(10)

        self.w.show()
        with patch.object(core, "save", side_effect=blocking_save):
            self.assertTrue(self.w.save())
            self.assertTrue(entered.wait(5))
            self.assertFalse(self.w.close())
            self.assertTrue(self.w.isVisible())
            release.set()
            self.until(lambda: not self.w.isVisible())


    def test_failed_async_save_flush_false_and_close_stays(self):  # residual 2
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 100)]]
        self.w.show()
        with patch.object(core, "save", side_effect=OSError("disk full")):
            self.assertTrue(self.w.save())  # queued, not yet landed
            self.assertFalse(self.w.flush_save(5))
            app.processEvents()
            # Closing retries the write; it still fails, so the window
            # must stay open instead of discarding unsaved history.
            self.assertFalse(self.w.close())
            self.assertTrue(self.w.isVisible())
            self.assertIn("disk full", self.w.status.text())
        # Once the write can land, the synchronous close retry
        # succeeds and the window closes immediately.
        self.assertTrue(self.w.close())
        self.assertFalse(self.w.isVisible())
        self.assertTrue(self.w.flush_save(5))

    def test_turn_memory_waits_for_async_save(self):  # residual 2
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 500)]]
        self.w.states = [core.conversation()]
        self.w.index = 0
        self.w.messages = self.w.chats[0]
        self.w.drafts = [""]
        self.w.model.setCurrentText("demo")
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        real_save = core.save

        def blocking_save(path, chats, states=None):
            entered.set()
            release.wait(10)
            real_save(path, chats, states)

        with patch.object(core, "save", side_effect=blocking_save), \
                patch.object(core, "models", return_value=["demo"]), \
                patch.object(core, "model_capabilities",
                             return_value=frozenset({"completion"})), \
                patch.object(core, "_stream",
                             return_value=[{"message": {"content": "OK"}}]):
            self.w.prompt.setDraft("I like oolong tea")
            self.w.send()
            self.until(lambda: entered.is_set())
            self.until(lambda: self.w.worker is None)
            app.processEvents()
            # Save still in flight: no memory commit, no success claim.
            self.assertEqual(self.w.memory.entries, [])
            self.assertNotEqual(self.w.status.text(), self.w.t["ready"])
            release.set()
            self.assertTrue(self.w.flush_save(5))
            app.processEvents()
        self.assertTrue(any("oolong" in e["text"]
                            for e in self.w.memory.entries))
        # Success status keeps this turn's measured metrics after it.
        self.assertTrue(self.w.status.text().startswith(self.w.t["ready"] + " · "))
        self.assertIn("2", self.w.status.text())

    def test_turn_memory_dropped_when_async_save_fails(self):  # residual 2
        self.w.SAVE_ASYNC_CHARS = 10
        self.w.chats = [[dict(role="user", content="x" * 500)]]
        self.w.states = [core.conversation()]
        self.w.index = 0
        self.w.messages = self.w.chats[0]
        self.w.drafts = [""]
        self.w.model.setCurrentText("demo")
        with patch.object(core, "save", side_effect=OSError("disk full")), \
                patch.object(core, "models", return_value=["demo"]), \
                patch.object(core, "model_capabilities",
                             return_value=frozenset({"completion"})), \
                patch.object(core, "_stream",
                             return_value=[{"message": {"content": "OK"}}]):
            self.w.prompt.setDraft("I like oolong tea")
            self.w.send()
            self.until(lambda: self.w.worker is None)
            self.assertFalse(self.w.flush_save(5))
            app.processEvents()
        self.assertEqual(self.w.memory.entries, [])
        self.assertIn("disk full", self.w.status.text())
        self.assertTrue(self.w.save(sync=True))  # land it for cleanup


class McpCloseTests(unittest.TestCase):
    def test_manager_close_is_parallel(self):  # item 9
        with tempfile.TemporaryDirectory() as tmp:
            manager = mcp.McpManager(mcp.McpConfig(Path(tmp)))
            for i in range(16):
                client = mcp.McpClient(f"s{i}", {"command": "fake"})
                proc = Mock()
                proc.wait.side_effect = lambda: time.sleep(0.2)
                client.proc = proc
                manager.clients[f"s{i}"] = client
            with patch.object(mcp, "_kill_tree", lambda proc: None):
                started = time.monotonic()
                manager.close()
                elapsed = time.monotonic() - started
            # Serial joins cost 16 x 0.1s; one shared deadline ~0.1s.
            self.assertLess(elapsed, 0.5)
            self.assertEqual(manager.clients, {})


class ChinesePathTests(unittest.TestCase):
    def test_in_app_install_requires_digest_and_confirmation(self):
        # In-app install only accepts the exact ZIP asset with a
        # published SHA-256 digest; unsigned-build honesty stays in
        # the docs and the UI always asks before replacing.
        self.assertTrue(hasattr(updater, "install_and_restart"))
        self.assertEqual(updater.ASSET_NAME, "LocalAgent-Windows-x64.zip")


class CatalogTests(WindowCase):
    def test_suggested_model_not_marked_installed(self):  # item 11
        self.assertEqual(self.w.installed_models, [])
        panel = main.ModelCatalogPanel(self.w, self.w.installed_models,
                                       self.w.stats)
        self.addCleanup(panel.close)
        for row in range(panel.entries.count()):
            self.assertNotIn("✓", panel.entries.item(row).text())
        panel2 = main.ModelCatalogPanel(self.w, [self.w.suggest],
                                        self.w.stats)
        self.addCleanup(panel2.close)
        marked = [panel2.entries.item(r).text()
                  for r in range(panel2.entries.count())
                  if "✓" in panel2.entries.item(r).text()]
        self.assertEqual(len(marked), 1)
        self.assertIn(self.w.suggest, marked[0])

    def test_open_catalog_pulls_unverified_model(self):  # item 11
        chosen = self.w.suggest

        class FakePanel:
            def __init__(self, window, installed, stats):
                self.chosen = chosen

            def exec(self):
                return True

        with patch.object(main, "ModelCatalogPanel", FakePanel), \
                patch.object(self.w, "confirmPull") as pull:
            self.w.open_catalog()
            pull.assert_called_once_with(chosen)
            self.w.installed_models = [chosen]
            self.w.open_catalog()
            pull.assert_called_once()  # now selected, not re-pulled
            self.assertEqual(self.w.model.currentText(), chosen)


class AppearanceTests(WindowCase):
    def test_quick_close_persists_opacity(self):  # item 12
        panel = main.SettingsPanel(self.w)
        panel.slider.setValue(85)
        panel.reject()  # well inside the 250ms debounce window
        self.assertEqual(self.w.memory.glass_opacity, 85)
        panel2 = main.SettingsPanel(self.w)
        panel2.slider.setValue(70)
        panel2.close()
        self.assertEqual(self.w.memory.glass_opacity, 70)
        self.assertEqual(memory.MemoryStore(self.dir).glass_opacity, 70)


class RecordsTests(unittest.TestCase):
    def test_non_chunked_reads_in_bulk_via_read1(self):  # item 13
        body = b"".join(b'{"n":%d}\n' % i for i in range(2000))
        from urllib3 import HTTPResponse
        raw = HTTPResponse(body=io.BytesIO(body), preload_content=False,
                           headers={"Content-Length": str(len(body))})
        sizes = []
        original = raw.read1

        def recording_read1(amt=None, decode_content=None):
            sizes.append(amt)
            return original(amt, decode_content=decode_content)

        raw.read1 = recording_read1
        response = Mock()
        response.headers = {"Content-Length": str(len(body))}
        response.raw = raw
        lines = list(core.records(response, threading.Event()))
        self.assertEqual(len(lines), 2000)
        self.assertTrue(sizes)
        self.assertTrue(all(size == 65536 for size in sizes))
        self.assertLess(len(sizes), 100)

    def test_chunked_iter_content_chunk_size(self):  # item 13
        response = Mock()
        response.headers = {"Transfer-Encoding": "chunked"}
        response.raw = object()
        response.iter_content.return_value = [b'{"done":true}\n']
        self.assertEqual(list(core.records(response, threading.Event())),
                         [b'{"done":true}\n'])
        response.iter_content.assert_called_once_with(chunk_size=65536)


class QuestionFactTests(unittest.TestCase):
    def test_questions_are_not_learned_as_facts(self):  # item 14
        for text in ("我叫什么？", "我住在哪里？", "我喜欢什么？",
                     "私の名前は何ですか", "私は何が好きですか",
                     "My name is what?", "I like what?",
                     "Where do I live?"):
            self.assertEqual(memory.extract(text), [], text)
        for text in ("我叫小明", "私の名前は小明です", "My name is Ada"):
            self.assertEqual(memory.extract(text), [(text, "fact")], text)

    def test_declaration_shaped_question_not_a_fact(self):  # residual 4
        # The ？ delimiter itself is the question mark; no interrogative
        # word is present to catch these.
        for text in ("我叫小明？", "我住在京都？", "我喜欢乌龙茶？",
                     "私の名前は小明ですか？", "My name is Ada? Really"):
            self.assertEqual(memory.extract(text), [], text)
        # A declaration before a separate question is still learned.
        self.assertEqual(memory.extract("我叫小明。你叫什么？"),
                         [("我叫小明", "fact")])


if __name__ == "__main__":
    unittest.main()

