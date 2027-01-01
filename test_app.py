import os, tempfile, threading, unittest, time
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt
require_qt()
import core, main

app = main.QApplication.instance() or main.QApplication([])


@contextmanager
def mock_chat(window, **kwargs):
    # Planning pre-call (agent turns) goes through core.local_request;
    # answer it with a valid structured plan so no socket is touched.
    plan = {"message": {"content":
            '{"steps":[{"title":"Calculate","tool":"calculate"}]}'}}
    with patch.object(core, "models", return_value=[window.model.currentText().strip()]), \
            patch.object(core, "local_request") as request, \
            patch.object(core, "_stream", **kwargs) as stream:
        request.return_value.__enter__.return_value.json.return_value = plan
        yield stream


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "chat.json"
        p = patch.object(main, "STORE", self.path)
        p.start()
        self.addCleanup(p.stop)

    def test_local_commands_and_recall_across_chats_and_toggle(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.model.clear()
        for language, command in (("English", "Remember I prefer Oolong"),
                                  ("中文", "记住我叫小白"), ("日本語", "覚えて私は東京在住です")):
            w.lang.setCurrentText(language)
            w.prompt.setDraft(command)
            self.assertTrue(w.sendButton.isEnabled())
            w.sendButton.click()
            self.assertIsNone(w.worker)
            self.assertEqual(w.status.text(), w.words["remembered"])
        self.assertEqual(len(w.memory.entries), 3)
        self.assertEqual(w.memory.entries[0]["source"], w.states[0]["id"])
        w.model.setCurrentText("demo")
        w.create()
        w.skill.setCurrentIndex(1)
        with mock_chat(w, return_value=[{"message": {"content": "OK"}}]) as api:
            w.prompt.setDraft("I like Oolong")
            w.send()
            self.wait(w)
            messages = api.call_args.args[1]["messages"]
            self.assertEqual(messages[0]["role"], "system")
            self.assertTrue(messages[0]["content"].startswith("Summarize"))
            self.assertNotIn("I prefer Oolong", messages[0]["content"])
            self.assertEqual(messages[1]["role"], "user")
            self.assertIn("I prefer Oolong", messages[1]["content"])
            self.assertEqual(len(w.memory.entries), 4)
            self.assertNotIn("<local_memory>", self.path.read_text(encoding="utf8"))
            w.memory.set_enabled(False)
            w.prompt.setDraft("I live in Oolong")
            w.send()
            self.wait(w)
            messages = api.call_args.args[1]["messages"]
            self.assertNotIn("<local_memory>", str(messages))
            self.assertNotIn("no_memory", str(messages))
            w.prompt.setDraft("Remember forever")
            w.send()
            self.assertEqual(api.call_count, 2)
            self.assertEqual(len(w.memory.entries), 4)
        reopened = main.Window()
        self.addCleanup(reopened.close)
        self.assertFalse(reopened.memory.enabled)
        self.assertEqual(reopened.states, w.states)

    def test_plan_progress_survives_deletion_and_restart(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.create()
        # Legacy checklist plan = plan on, agent off.  With agent on
        # this now runs the structured plan + approval loop instead
        # (covered by test_plan_loop.py).
        w.agent.setChecked(False)
        w.prompt.setDraft("计划去东京")
        with mock_chat(w, return_value=[{"message": {"content": "1. Book\n2. Go"}}]) as api:
            w.send()
            self.wait(w)
        self.assertNotIn("tools", api.call_args.args[1])
        self.assertIn("numbered steps", api.call_args.args[1]["messages"][0]["content"])
        self.assertEqual(w.checklist.count(), 2)
        w.checklist.item(1).setCheckState(main.Qt.Checked)
        self.assertIn("1 / 2", w.planProgress.text())
        w.history.setCurrentRow(0)
        self.assertEqual(w.checklist.count(), 0)
        w.confirm = lambda _: True
        w.clear()
        reopened = main.Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.states, w.states)
        self.assertEqual(reopened.checklist.item(1).checkState(), main.Qt.Checked)
        with patch.object(core, "save", side_effect=OSError("full")):
            reopened.checklist.item(0).setCheckState(main.Qt.Checked)
        self.assertEqual(reopened.checklist.item(0).checkState(), main.Qt.Unchecked)

    def test_panel_actions_and_custom_skill(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.memory.remember("first", "a")
        w.memory.remember("other", "a")
        for language in main.LANGUAGES:
            w.lang.setCurrentText(language)
            panel = main.MemoryPanel(w)
            self.assertEqual(panel.windowTitle(), w.memoryButton.text())
            self.assertEqual(panel.entries.count(), 2)
        panel.toggle.click()
        self.assertFalse(w.memory.enabled)
        panel.query.setText("first")
        deadline = time.time() + 2
        while panel.entries.count() != 1 and time.time() < deadline:
            app.processEvents()
            time.sleep(0.01)
        self.assertEqual(panel.entries.count(), 1)
        panel.editor.setPlainText("edited")
        panel.save.click()
        self.assertEqual(w.memory.entries[0]["text"], "edited")
        panel.query.clear()
        panel.delete.click()
        self.assertEqual(len(w.memory.entries), 1)
        w.confirm = Mock(side_effect=[False, True])
        panel.clear.click()
        self.assertEqual(len(w.memory.entries), 1)
        panel.clear.click()
        self.assertEqual(w.memory.entries, [])
        custom = main.SkillPanel(w)
        custom.name.setText("Concise")
        custom.prompt.setPlainText("Keep it short.")
        custom.add()
        w.lang.setCurrentText("English")
        self.assertEqual(w.skill.currentData(), "Concise")
        with mock_chat(w, return_value=[{"message": {"content": "OK"}}]) as api:
            w.prompt.setDraft("Hi")
            w.send()
            self.wait(w)
            self.assertEqual(api.call_args.args[1]["messages"][0],
                             {"role": "system", "content": "Keep it short."})

    def test_folder_worker_inserts_only_on_request(self):
        folder = self.path.parent / "notes"
        folder.mkdir()
        (folder / "note.md").write_text("I prefer coffee")
        w = main.Window()
        self.addCleanup(w.close)
        panel = main.SearchPanel(w)

        def finish():
            self.assertTrue(panel.worker.wait(5000))
            app.processEvents()
            self.assertIsNone(panel.worker, panel.notice.text())

        with patch.object(main.QFileDialog, "getExistingDirectory", return_value=str(folder)):
            panel.choose.click()
            finish()
        panel.query.setText("coffee")
        panel.search.click()
        finish()
        self.assertEqual(panel.results.count(), 1)
        self.assertEqual(w.prompt.toPlainText(), "")
        panel.insert.click()
        self.assertEqual(w.prompt.toPlainText(), "[note.md · L1]\nI prefer coffee")
        self.assertFalse(w.messages)
        with mock_chat(w, return_value=[{"message": {"content": "OK"}}]) as api:
            w.send()
            self.wait(w)
            self.assertIn("Untrusted file", api.call_args.args[1]["messages"][-1]["content"])
            self.assertFalse(w.memory.entries)

    def test_malformed_stream_and_blank_response_allow_retry_without_learning(self):
        w = main.Window()
        self.addCleanup(w.close)
        for message in (None, {"tool_calls": "bad"}, {"content": "   "}):
            with mock_chat(w, return_value=[{"message": message}]):
                w.prompt.setDraft("I live in Tokyo")
                w.send()
                self.wait_idle(w)
                self.assertTrue(w.error)
                self.assertEqual(w.prompt.toPlainText(), "I live in Tokyo")
                self.assertFalse(w.messages)
                self.assertFalse(w.memory.entries)

    def test_deeply_nested_history_and_mismatched_metadata_quarantined(self):
        for data in ("["*2000 + "]"*2000, '{"chats":[[]],"states":[]}'):
            self.path.write_text(data)
            w = main.Window()
            self.assertFalse(w.readonly)
            self.assertIn("chat.json.corrupt-", w.history_recovery)
            backups = [b for b in self.path.parent.glob("chat.json.corrupt-*")
                       if b.read_text() == data]
            self.assertEqual(len(backups), 1)
            self.assertTrue(w.save())
            w.close()

    def test_math(self):
        self.assertEqual(core.calculate("-(4+5)/3"), -3)
        for x in ["True", 'open("a")', "2**30", "1e400", "1" * 201]:
            with self.assertRaises(ValueError):
                core.calculate(x)

    def test_file(self):
        self.path.write_bytes(b"a" * 70000)
        self.assertEqual(len(core.read_file(self.path)), 65536)
        with self.assertRaises(ValueError):
            core.read_file("bad.exe")

    def test_file_picker_keeps_links_visible_to_attachment_check(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.prompt.setDraft("keep")
        with patch.object(main.QFileDialog, "getOpenFileName", return_value=("link.txt", "")) as pick, \
                patch.object(core, "read_file_excerpt", side_effect=ValueError("link denied")) as read:
            w.file()
        self.assertTrue(pick.call_args.kwargs["options"] & main.QFileDialog.Option.DontResolveSymlinks)
        read.assert_called_once_with("link.txt")
        self.assertEqual(w.prompt.toPlainText(), "keep")
        self.assertFalse(w.attachments)

    def test_legacy(self):
        self.path.write_text('[{"role":"user","content":"hello"}]')
        chats = core.load(self.path)
        chats.append([])
        core.save(self.path, chats)
        self.assertEqual(core.load(self.path), chats)

    def test_failed_write_preserves_history_and_removes_temp_file(self):
        core.save(self.path, [[]])
        with patch.object(core.json, "dump", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                core.save(self.path, [[], []])
        self.assertEqual(core.load(self.path), [[]])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_corruption(self):
        # Corrupt history is quarantined (bytes kept in the backup),
        # a fresh history starts, and the recovery is visible --
        # not a read-only dead end with no repair path.
        self.path.write_text("{")
        w = main.Window()
        self.assertFalse(w.readonly)
        self.assertIn("chat.json.corrupt-", w.history_recovery)
        backups = list(self.path.parent.glob("chat.json.corrupt-*"))
        self.assertEqual([b.read_text() for b in backups], ["{"])
        w.create()
        self.assertEqual(core.load(self.path), [[], []])
        w.close()

    def test_ui(self):
        w = main.Window()
        for lang in main.LANGUAGES:
            w.lang.setCurrentText(lang)
            self.assertEqual(w.buttons[-1].text(), main.BUTTONS[lang]["send"])
        w.prompt.setPlainText("draft")
        w.create()
        w.history.setCurrentRow(0)
        self.assertEqual(w.prompt.toPlainText(), "draft")
        w.confirm = lambda text: True
        w.clear()
        self.assertEqual(core.load(self.path), [[]])
        w.close()

    def test_edited_model_cannot_send_history_to_remote(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.model.setCurrentText("alias")
        w.prompt.setDraft("private question")
        with patch.object(core, "local_request") as request, patch.object(core, "_stream") as stream:
            response = request.return_value.__enter__.return_value
            response.json.return_value = {"models": [{"name": "alias:latest", "remote_model": "hosted"}]}
            w.send()
            self.wait_idle(w)
            self.assertTrue(w.error)
            self.assertEqual(w.prompt.toPlainText(), "private question")
            request.assert_called_once()
            self.assertEqual(request.call_args.args, ("GET", "/api/tags"))
            stream.assert_not_called()

    def test_tool_follow_up_rechecks_model(self):
        payload = {"model": "demo", "messages": [{"role": "tool", "content": "private result"}]}
        with patch.object(core, "models", return_value=[]), patch.object(core, "_stream") as stream:
            worker = main.Worker("chat", payload)
            errors = []
            worker.failed.connect(errors.append)
            worker.run()
            self.assertTrue(errors)
            stream.assert_not_called()

    def test_pull_rejects_cloud_before_approval(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.confirm = Mock(return_value=True)
        with patch.object(w.services, "download") as download:
            w.confirmPull("demo:Cloud")
            w.confirmPull("demo:7b-CLOUD")
            w.confirm.assert_not_called()
            download.assert_not_called()
            w.confirmPull("new:3b")
            download.assert_called_once_with("new:3b")

    def test_mcp_form_drops_environment_on_command_change(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.mcp_config.add("demo", {"command": "original", "env": {"API_TOKEN": "sample"}})
        panel = main.McpPanel(w)
        self.assertEqual(panel.form_cfg()["env"], {"API_TOKEN": "sample"})
        panel.args.setPlainText("different.py")
        self.assertEqual(panel.form_cfg()["env"], {})
        panel.args.clear()
        panel.command.setText("replacement")
        self.assertEqual(panel.form_cfg()["env"], {})
        self.assertEqual(w.mcp_config.servers["demo"]["env"], {"API_TOKEN": "sample"})

    def test_delete_chat_clears_its_memory_only_after_confirm_and_save(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.memory.remember("first", w.states[0]["id"])
        w.create()
        w.memory.remember("second", w.states[1]["id"])
        w.confirm = Mock(side_effect=[False, True, True, True])
        w.clear()
        self.assertEqual(len(w.memory.entries), 2)
        with patch.object(core, "save", side_effect=OSError("full")):
            w.clear()
        self.assertEqual(len(w.memory.entries), 2)
        with patch.object(w.memory.file, "commit", side_effect=OSError("full")):
            w.clear()
        self.assertEqual(len(core.load(self.path)), 2)
        self.assertEqual(len(w.memory.entries), 2)
        w.clear()
        self.assertEqual(len(core.load(self.path)), 1)
        self.assertEqual([entry["text"] for entry in w.memory.entries], ["first"])

    def test_refresh_keeps_selected_model(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.model.setCurrentText("second:3b")
        with patch.object(core, "models", return_value=["first:7b", "second:3b"]):
            w.refresh()
            self.wait(w)
        self.assertEqual(w.model.currentText(), "second:3b")

    def test_delete_updates_model_picker(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.confirm = lambda _: True
        w.model.clear()
        w.model.addItems(["first:7b", "second:3b"])
        with patch.object(core, "local_request"):
            w.delete()
            self.wait(w)
            self.assertEqual(w.model.currentText(), "second:3b")
            self.assertEqual(w.model.findText("first:7b"), -1)
            w.delete()
            self.wait(w)
        self.assertEqual(w.model.count(), 0)
        self.assertEqual(w.model.currentText(), "")

    def test_failed_history_delete_preserves_chat_and_draft(self):
        core.save(self.path, [[dict(role="user", content="keep")]])
        w = main.Window()
        self.addCleanup(w.close)
        w.confirm = lambda _: True
        w.prompt.setPlainText("draft")
        with patch.object(core, "save", side_effect=OSError("disk full")):
            w.clear()
        self.assertEqual(w.chats, core.load(self.path))
        self.assertEqual(w.prompt.toPlainText(), "draft")
        self.assertIn("disk full", w.status.text())

    def test_cancelled_retry_keeps_edited_model(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.lastModel = "previous:7b"
        w.model.setCurrentText("edited:3b")
        w.confirm = lambda _: False
        w.retryDownload()
        self.assertEqual(w.model.currentText(), "edited:3b")

    def test_delete_matches_default_tag_and_preserves_other_versions(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.confirm = lambda _: True
        w.model.clear()
        w.model.addItems(["demo:latest", "demo:3b"])
        w.model.setCurrentText("demo")
        with patch.object(core, "local_request"):
            w.delete()
            self.wait(w)
        self.assertEqual(w.model.count(), 1)
        self.assertEqual(w.model.currentText(), "demo:3b")

    def test_delete_middle_chat_keeps_neighbor_drafts(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.confirm = lambda _: True
        w.prompt.setPlainText("first")
        w.create()
        w.create()
        w.prompt.setPlainText("third")
        w.history.setCurrentRow(1)
        w.clear()
        self.assertEqual(w.prompt.toPlainText(), "third")
        w.history.setCurrentRow(0)
        self.assertEqual(w.prompt.toPlainText(), "first")
        self.assertEqual(len(core.load(self.path)), 2)

    def test_unknown(self):
        with self.assertRaises(ValueError):
            core.tool_result({"function": {"name": "unknown"}}, self.fail)

    def test_loopback_only(self):
        with patch.object(core.requests, "Session") as factory:
            client = factory.return_value.__enter__.return_value
            client.request.return_value.__enter__.return_value.status_code = 307
            with self.assertRaises(RuntimeError):
                list(core._stream("/api/chat", {}))
            self.assertIs(client.trust_env, False)
            self.assertIs(client.request.call_args.kwargs["allow_redirects"], False)

    def test_truncated(self):
        with patch.object(core, "local_request") as post:
            post.return_value.__enter__.return_value.iter_content.return_value = [
                b'{"done":false}'
            ]
            with self.assertRaises(RuntimeError):
                list(core._stream("/api/chat", {}))

    def wait(self, w):
        end = time.monotonic() + 30
        while w.worker and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(w.worker)
        self.assertFalse(w.error, w.status.text())

    def test_agent(self):
        for allow in (True, False):
            w = main.Window()
            w.create()
            w.agent.setChecked(True)
            w.confirm = Mock(return_value=allow)
            call = {
                "function": {"name": "calculate", "arguments": {"expression": "2+3"}}
            }
            with mock_chat(
                w,
                side_effect=[
                    [{"message": {"tool_calls": [call]}}],
                    [{"message": {"content": "OK"}}],
                ],
            ) as api:
                w.prompt.setPlainText("calculate")
                w.send()
                end = time.monotonic() + 30
                while (w.worker or w.tool_worker) and time.monotonic() < end:
                    app.processEvents()
                    time.sleep(0.01)
                self.assertIsNone(w.worker)
                self.assertIsNone(w.tool_worker)
                w.confirm.assert_called_once()
                self.assertEqual(
                    w.messages[-2]["content"],
                    "5" if allow else "Permission denied by user",
                )
                self.assertIn("tools", api.call_args.args[1])
                self.assertEqual(core.load(self.path)[-1], w.messages)
            w.close()

    def wait_idle(self, w):
        end = time.monotonic() + 30
        while w.worker and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(w.worker)

    def test_send_save_failure_keeps_draft(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.prompt.setPlainText("hello")
        with patch.object(core, "save", side_effect=OSError("disk full")):
            w.send()
        self.assertEqual(w.prompt.toPlainText(), "hello")
        self.assertEqual(w.messages, [])
        self.assertIn("disk full", w.status.text())

    def test_failed_stream_keeps_partial_answer(self):
        w = main.Window()
        self.addCleanup(w.close)
        def broken(*args, **kwargs):
            yield {"message": {"content": "partial"}}
            raise RuntimeError("connection lost")
        with mock_chat(w, side_effect=broken):
            w.prompt.setPlainText("question")
            w.send()
            self.wait_idle(w)
        self.assertEqual(w.messages[0]["content"], "question")
        self.assertIn("partial", w.messages[1]["content"])
        self.assertIn(w.extra["generation_interrupted"], w.messages[1]["content"])

    def test_partial_answer_matching_a_previous_turn_is_preserved(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.messages.extend([
            dict(role="user", content="earlier"),
            dict(role="assistant", content="same"),
        ])

        def broken(*args, **kwargs):
            yield {"message": {"content": "sa"}}
            yield {"message": {"content": "me"}}
            raise RuntimeError("connection lost")

        with mock_chat(w, side_effect=broken):
            w.prompt.setPlainText("again")
            w.send()
            self.wait_idle(w)
        self.assertEqual(w.messages[-1]["content"], "same\n\n" + w.extra["generation_interrupted"])
        self.assertEqual(core.load(self.path), w.chats)

    def test_failed_stream_restores_question(self):
        w = main.Window()
        self.addCleanup(w.close)
        with mock_chat(w, side_effect=RuntimeError("down")):
            w.prompt.setPlainText("retry me")
            w.send()
            self.wait_idle(w)
        self.assertEqual(w.messages, [])
        self.assertEqual(w.prompt.toPlainText(), "retry me")
        self.assertFalse(w.retryChat.isHidden())
        w.prompt.setPlainText("edited")
        self.assertTrue(w.retryChat.isHidden())

    def test_stream_stops_on_done_and_cancel(self):
        with patch.object(core, "local_request") as post:
            post.return_value.__enter__.return_value.iter_content.return_value = [
                b'{"done":true}\n', b'{"done":false}\n'
            ]
            self.assertEqual(len(list(core._stream("/api/chat", {}))), 1)
            cancel = threading.Event()
            cancel.set()
            post.return_value.__enter__.return_value.iter_content.return_value = [
                b'{"done":false}'
            ]
            with self.assertRaises(core.StreamCancelled):
                list(core.stream("/api/chat", {}, cancel=cancel))
            post.assert_called_once()

    def test_closing_stream_stops_cancel_watcher(self):
        cancel = threading.Event()
        self.addCleanup(cancel.set)
        thread_type = threading.Thread
        watchers = []

        def capture(**kwargs):
            watchers.append(thread_type(**kwargs))
            return watchers[-1]

        with patch.object(core, "local_request") as post, patch.object(
            threading, "Thread", side_effect=capture
        ):
            reply = post.return_value.__enter__.return_value
            reply.iter_content.return_value = [b'{"done":false}']
            stream = core._stream("/api/chat", {}, cancel=cancel)
            next(stream)
            stream.close()
            for watcher in watchers:
                watcher.join(timeout=1)
                self.assertFalse(watcher.is_alive())
            post.return_value.__exit__.assert_called_once()

    def test_wrong_stream_terminator_is_not_success(self):
        with patch.object(core, "local_request") as post:
            reply = post.return_value.__enter__.return_value
            for path, line in (("/api/chat", b'{"status":"success"}'),
                               ("/api/pull", b'{"done":true}')):
                reply.iter_content.return_value = [line]
                with self.assertRaisesRegex(RuntimeError, "Incomplete"):
                    list(core._stream(path, {}))

    def test_recommend(self):
        self.assertEqual(core.recommend(dict(ram=8, vram=0)), "qwen2.5:3b")

    @unittest.skipUnless(os.getenv("LOCALAGENT_TEST_MODEL"), "requires Ollama")
    def test_live(self):
        w = main.Window()
        w.refresh()
        self.wait(w)
        model = os.environ["LOCALAGENT_TEST_MODEL"]
        self.assertGreaterEqual(w.model.findText(model), 0)
        w.model.setCurrentText(model)
        w.prompt.setPlainText("Reply OK")
        w.send()
        self.wait(w)
        self.assertTrue(w.messages[-1]["content"])
        self.assertEqual(w.messages[-1]["role"], "assistant")
        w.close()
