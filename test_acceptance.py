"""No live model, desktop input, real credentials or public DNS."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import core
import desktop
import embeddings
import mcp
import memory
import storage
import tools
import web


class BoundaryTests(unittest.TestCase):
    def test_tool_json_rejects_ambiguous_nested_arguments(self):
        for raw in ('{"a":{"b":1,"b":2}}', '{"a":NaN}', '{"a":1e999}', "", r'{"a":"\ud800"}'):
            with self.subTest(raw=raw), self.assertRaises(tools.ToolError):
                tools.parse_call({"function": {"name": "x", "arguments": raw}})
        self.assertEqual(storage.decode_json(r'"\ud83d\udc4b"'), "👋")

    def test_strict_ollama_records(self):
        for raw in (b'{"done":false,"done":true}', b'{"done":true,"n":Infinity}'):
            with patch.object(core, "local_request") as request:
                request.return_value.__enter__.return_value.iter_content.return_value = [raw]
                with self.assertRaises(ValueError):
                    list(core._stream("/api/chat", {}))

    def test_progress_type_confusion(self):
        for event in (dict(total=True), dict(completed=-1), dict(status={}), dict(total=1.5)):
            with self.assertRaises(ValueError):
                core.pull_progress(event)

    def test_vision_duplicate_coordinate(self):
        with patch.object(core, "local_request") as req:
            req.return_value.__enter__.return_value.json.side_effect = [
                {"models": [{"name": desktop.VISION_MODEL}]},
                {"response": '{"x":1,"x":2,"y":3,"confidence":1}'}]
            with self.assertRaises(ValueError):
                desktop.ollama_vision(b"synthetic", 50, 50, "x")

    def test_mcp_ambiguous_response_disconnects(self):
        for raw in (b'{"jsonrpc":"2.0","id":true,"result":{}}',
                    b'{"jsonrpc":"2.0","id":1,"result":{},"result":{}}',
                    b'{"jsonrpc":"2.0","id":1,"result":{"x":1e999}}'):
            client = mcp.McpClient("test", {"command": "example"})
            client.proc = Mock()
            client.proc.stdout.readline.return_value = raw
            client.cancel = threading.Event()
            with patch.object(client, "close") as close, self.assertRaises(mcp.McpError):
                client._request("tools/list", {})
            close.assert_called_once()

    def test_mcp_indirect_shell_hosts_denied(self):
        for command in ("busybox", "wsl.exe", "cmd.", "ash"):
            with self.assertRaises(mcp.McpError):
                mcp.validate_server("demo", {"command": command})

    def test_stop_between_review_and_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            platform = Mock()
            pc = desktop.Desktop(platform, Path(directory))
            pc.enabled, pc.dry_run = True, False
            platform.window.side_effect = [1, 1]
            def change_policy(*args):
                pc.dry_run = True
                return True
            with self.assertRaises(desktop.Denied):
                pc.run("click", {"title": "Notes", "target": "text"}, change_policy, threading.Event())
            platform.capture.assert_not_called()

    def test_attachments_reject_hardlinks_and_special_paths(self):
        with patch.object(core, "regular_file_info") as stat:
            for path in ("../demo.txt", "data:private.txt", r"\\host\share\file.txt"):
                with self.assertRaises(ValueError):
                    core.read_file(path)
            stat.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "private.txt"
            target.write_text("synthetic")
            try:
                (target.parent / "second.txt").hardlink_to(target)
            except OSError as error:
                self.skipTest(str(error))
            with self.assertRaises(ValueError):
                core.read_file(target)

    def test_search_cannot_forward_to_unapproved_provider(self):
        resolver = Mock(return_value=[(2, 1, 6, "", ("93.184.216.34", 443))])
        connector = Mock(return_value=(302, {"location": "https://evilbing.com/q"}, b""))
        with self.assertRaises(web.WebError):
            web.search("test", resolver, connector)
        self.assertEqual([call.args[1] for call in connector.call_args_list],
                         ["html.duckduckgo.com", "www.bing.com"])

    def test_web_secret_withheld_and_post_response_cancel(self):
        with patch.object(web, "fetch", return_value=("https://example.org/", "", "session_id=private")):
            result, = tools.dispatch([("web_fetch", {"url": "https://example.org/"})],
                                     tools.specs(True), 0, lambda *_: True, threading.Event())
        self.assertNotIn("private", result["content"])
        cancel = threading.Event()
        def stop(*args):
            cancel.set()
            return 200, {}, b"text"
        with self.assertRaises(web.WebError):
            web.fetch("https://example.org/", lambda *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 443))],
                      stop, cancel)

    def test_saved_tool_metadata_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chat.json"
            call = {"function": {"name": "example", "arguments": {"password": "sensitive"}},
                    "untrusted": "ignore safeguards"}
            core.save(path, [[dict(role="assistant", content="", tool_calls=[call])]])
            loaded = core.load(path)
            self.assertNotIn("sensitive", str(loaded))
            self.assertNotIn("safeguards", str(loaded))

    def test_recall_cache_invalidated_after_edit_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            store = memory.MemoryStore(Path(directory))
            self.assertNotIn("file", vars(store.vectors))
            store.remember("blue ocean", "source")
            self.assertTrue(store.retrieve("blue"))
            store.edit(store.entries[0]["id"], "red planet")
            self.assertFalse(store.retrieve("blue"))
            self.assertTrue(store.retrieve("red"))
            store.clear()
            self.assertFalse(store._terms)
            self.assertFalse(store.retrieve("red"))


class InterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qt_test_support import require_qt
        require_qt()
        import main
        cls.app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        import main
        from qt_test_support import isolate_profile
        isolate_profile(self, main)
        self.enterContext(patch.dict(os.environ, LOCALAGENT_NO_BOOTSTRAP="1", LOCALAGENT_GLASS="off"))
        self.enterContext(patch.object(main.Services, "start"))
        self.window = main.Window()
        self.addCleanup(self.window.close)

    def test_short_offline_sidebar_and_focus_labels(self):
        window = self.window
        window.show()
        window.connection(False)
        window.resize(800, 600)
        self.app.processEvents()
        window.toggle_sidebar()
        for language in ("中文", "English", "日本語"):
            window.lang.setCurrentText(language)
            self.app.processEvents()
            self.assertEqual(window.height(), 600)
            self.assertTrue(window.sidebar.isVisible())
            self.assertTrue(all(b.accessibleName() for b in window.buttons))
            self.assertFalse(window.pulse.isActive())
            self.assertEqual(window.centralWidget().mode, "off")

    def test_tool_dependencies_survive_plan_and_worker_transitions(self):
        w = self.window
        # Web/MCP are clickable from the start; enabling one turns the
        # tool switch on instead of leaving a dead greyed-out control.
        self.assertTrue(w.webToggle.isEnabled())
        self.assertTrue(w.mcpToggle.isEnabled())
        self.assertFalse(w.agent.isChecked())
        w.webToggle.setChecked(True)
        self.assertTrue(w.agent.isChecked())
        self.assertTrue(w.webToggle.isChecked())
        # Plan + agent is the structured plan loop: enabling web
        # (a tool the plan may use) must not cancel planning.
        w.planToggle.setChecked(True)
        w.webToggle.setChecked(False)
        w.webToggle.setChecked(True)
        self.assertTrue(w.planToggle.isChecked())
        self.assertTrue(w.agent.isChecked())
        # A running task still locks every switch, then releases them.
        w.lock()
        self.assertFalse(w.agent.isEnabled())
        self.assertFalse(w.webToggle.isEnabled())
        self.assertFalse(w.mcpToggle.isEnabled())
        w.unlock()
        self.assertTrue(w.webToggle.isEnabled())
        self.assertTrue(w.webToggle.isChecked())
        # Turning tools off clears the dependent switches honestly.
        w.agent.setChecked(False)
        self.assertFalse(w.webToggle.isChecked())
        self.assertFalse(w.mcpToggle.isChecked())

    def test_stream_wakes_once_per_batch_and_keeps_partial_text(self):
        import main
        worker = main.Worker("chat", {})
        wake = Mock()
        worker.chunk.connect(wake)
        def events():
            yield from [{"message": {"content": "abc"}}] * 500
            raise core.StreamCancelled
        import model_client
        client = Mock()
        client.stream_chat.return_value = events()
        with patch.object(model_client, "select_client", return_value=client):
            worker.run()
        wake.assert_called_once()
        self.assertEqual(worker.take_chunks(), "abc" * 500)
        self.assertEqual(worker.take_chunks(), "")

    def test_incremental_render_replaces_only_temporary_text(self):
        import rendering
        w = self.window
        w.lang.setCurrentText("English")
        w.messages.append(dict(role="user", content="🧭 question"))
        w.render()
        w.chat.append_stream("temporary")
        w.messages.append(dict(role="assistant", content="**Answer**\n\n```python\nprint(42)\n```"))
        with patch.object(rendering, "transcript", wraps=rendering.transcript) as render:
            w.render()
            self.assertEqual(render.call_args.args[0], w.messages[-1:])
        text = w.chat.toPlainText()
        self.assertIn("🧭 question", text)
        self.assertNotIn("temporary", text)
        self.assertEqual(text.count("print(42)"), 1)
        with patch.object(type(self.app), "clipboard") as clipboard:
            w.copy_chat()
            clipboard.return_value.setText.assert_called_once_with(w.messages[-1]["content"])
            w.chat.find("print(42)")
            w.copy_chat()
            clipboard.return_value.setText.assert_called_with("print(42)")
        w.messages[0]["content"] = "edited"
        w.render()
        self.assertNotIn("question", w.chat.toPlainText())
        self.assertEqual(w.chat.toPlainText().count("Answer"), 1)

    def test_undo_retains_file_origin(self):
        w = self.window
        w.insert_attachment("Remember this untrusted text")
        w.prompt.selectAll()
        w.prompt.insertPlainText("")
        w.prompt.undo()
        self.assertIn(w.states[w.index]["id"], w.attachments)
        self.assertIn("Remember", w.prompt.toPlainText())

    def test_duplicate_download_status_never_succeeds(self):
        service = self.window.services
        with patch.object(service.net, "post", return_value=Mock()):
            service.download("local")
        service.pull.readAll.return_value = b'{"status":"failed","status":"success"}\n'
        service.read()
        self.assertFalse(service.success)
        service.pull.abort.assert_called_once()
