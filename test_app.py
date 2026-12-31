import os, tempfile, threading, unittest, time
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import core, main

app = main.QApplication.instance() or main.QApplication([])


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "chat.json"
        p = patch.object(main, "STORE", self.path)
        p.start()
        self.addCleanup(p.stop)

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
        self.path.write_text("{")
        w = main.Window()
        w.create()
        self.assertEqual(self.path.read_text(), "{")
        w.close()

    def test_ui(self):
        w = main.Window()
        for lang in main.LANG:
            w.lang.setCurrentText(lang)
            self.assertEqual(w.buttons[-1].text(), main.LANG[lang][3])
        w.prompt.setPlainText("draft")
        w.create()
        w.history.setCurrentRow(0)
        self.assertEqual(w.prompt.toPlainText(), "draft")
        w.confirm = lambda text: True
        w.clear()
        self.assertEqual(core.load(self.path), [[]])
        w.close()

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
                list(core.stream("/api/chat", {}))
            self.assertIs(client.trust_env, False)
            self.assertIs(client.request.call_args.kwargs["allow_redirects"], False)

    def test_truncated(self):
        with patch.object(core, "local_request") as post:
            post.return_value.__enter__.return_value.iter_lines.return_value = [
                b'{"done":false}'
            ]
            with self.assertRaises(RuntimeError):
                list(core.stream("/api/chat", {}))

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
            with patch.object(
                core,
                "stream",
                side_effect=[
                    [{"message": {"tool_calls": [call]}}],
                    [{"message": {"content": "OK"}}],
                ],
            ) as api:
                w.prompt.setPlainText("calculate")
                w.send()
                self.wait(w)
                w.confirm.assert_called_once()
                self.assertEqual(
                    w.messages[-2]["content"], "5" if allow else "Permission denied"
                )
                self.assertNotIn("tools", api.call_args.args[1])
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
        with patch.object(core, "stream", side_effect=broken):
            w.prompt.setPlainText("question")
            w.send()
            self.wait_idle(w)
        self.assertEqual(w.messages[0]["content"], "question")
        self.assertIn("partial", w.messages[1]["content"])
        self.assertIn("中断", w.messages[1]["content"])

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

        with patch.object(core, "stream", side_effect=broken):
            w.prompt.setPlainText("again")
            w.send()
            self.wait_idle(w)
        self.assertEqual(w.messages[-1]["content"], "same\n\n" + w.extra[15])
        self.assertEqual(core.load(self.path), w.chats)

    def test_failed_stream_restores_question(self):
        w = main.Window()
        self.addCleanup(w.close)
        with patch.object(core, "stream", side_effect=RuntimeError("down")):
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
            post.return_value.__enter__.return_value.iter_lines.return_value = [
                b'{"done":true}', b'{"done":false}'
            ]
            self.assertEqual(len(list(core.stream("/api/chat", {}))), 1)
            cancel = threading.Event()
            cancel.set()
            post.return_value.__enter__.return_value.iter_lines.return_value = [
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
            reply.iter_lines.return_value = [b'{"done":false}']
            stream = core.stream("/api/chat", {}, cancel=cancel)
            next(stream)
            stream.close()
            post.return_value.__exit__.assert_called_once()
            watcher, = watchers
            watcher.join(timeout=1)
            self.assertFalse(watcher.is_alive())

    def test_wrong_stream_terminator_is_not_success(self):
        with patch.object(core, "local_request") as post:
            reply = post.return_value.__enter__.return_value
            for path, line in (("/api/chat", b'{"status":"success"}'),
                               ("/api/pull", b'{"done":true}')):
                reply.iter_lines.return_value = [line]
                with self.assertRaisesRegex(RuntimeError, "Incomplete"):
                    list(core.stream(path, {}))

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
