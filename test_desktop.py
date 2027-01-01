import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import isolate_profile, require_qt
require_qt()
import threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch
import main, core, rendering

app = main.QApplication.instance() or main.QApplication([])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        if self.path == "/api/tags":
            self.wfile.write(b'{"models":[{"name":"demo:latest"},'
                             b'{"name":"alias:latest","remote_model":"hosted"}]}')
            return
        self.wfile.write(getattr(self.server, "version_body", b'{"version":"1.0"}'))

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/show":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"capabilities":["completion","tools"]}')
            return
        if self.server.mode == "redirect":
            self.send_response(307)
            self.send_header("Location", "/blocked")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"layer","total":20,"completed":5}\n')
        self.wfile.flush()
        if self.server.mode == "wait":
            self.server.streaming.set()
            if not self.server.release.wait(4):
                self.server.timed_out = True
        elif self.server.mode == "ok":
            self.wfile.write(b'{"status":"success"}')


class NetworkTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.release = threading.Event()
        self.server.streaming = threading.Event()
        self.server.timed_out = False
        threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        ).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.release.set)
        base = patch.object(core, "BASE", f"http://127.0.0.1:{self.server.server_port}")
        base.start()
        self.addCleanup(base.stop)
        with patch.object(core, "load", return_value=[[]]):
            self.w = main.Window()
        self.addCleanup(self.w.close)
        self.w.confirm = lambda text: True

    def until(self, condition):
        end = time.monotonic() + 6
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_detect(self):
        self.w.services.probe()
        self.until(lambda: self.w.connected is True and self.w.install.isHidden())

    def test_invalid_probe_version_is_offline(self):
        self.server.version_body = b'{"version": ["not a string"]}'
        self.w.services.probe()
        self.until(lambda: self.w.connected is False)

    def test_oversized_probe_is_offline(self):
        self.server.version_body = b'{"version":"1"}' + b" " * 70000
        self.w.services.probe()
        self.until(lambda: self.w.services.probing is None)
        self.assertIs(self.w.connected, False)

    def test_stalled_stream_times_out_even_without_cancel_handle(self):
        self.server.mode = "wait"
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            list(core.stream("/api/chat", {"model": "demo"}, deadline=0.4))
        self.assertLess(time.monotonic() - started, 3)
        self.assertFalse(self.server.timed_out)

    def test_cancel_retry(self):
        self.server.mode = "wait"
        self.w.model.setCurrentText("demo")
        self.w.pull()
        self.until(lambda: self.w.transfer.value() == 25)
        self.w.cancel.click()
        self.until(lambda: self.w.services.pull is None)
        self.assertFalse(self.w.retry.isHidden())
        self.server.mode = "ok"
        self.w.retry.click()
        self.until(lambda: self.w.services.pull is None)
        self.assertEqual(self.w.status.text(), self.w.extra["download_complete"])
        self.assertTrue(self.w.model.isEnabled())

    def test_pull_success_requires_local_metadata_before_selection(self):
        self.server.mode = "ok"
        self.w.model.setCurrentText("alias")
        self.w.pull()
        self.until(lambda: self.w.services.pull is None)
        self.assertEqual(self.w.status.text(), self.w.words["local_model"])
        self.assertEqual(self.w.model.findText("alias"), -1)
        self.assertTrue(self.w.model.isEnabled())

    def test_recover(self):
        for mode in ("redirect", "truncated"):
            self.server.mode = mode
            self.w.pull()
            self.until(lambda: self.w.services.pull is None)
            self.assertFalse(self.w.retry.isHidden())
            self.w.prompt.setPlainText("hello")
            self.assertTrue(self.w.buttons[-1].isEnabled())

    def test_close_cancels_download_and_stops_background_work(self):
        self.server.mode = "wait"
        services = self.w.services
        services.start()
        self.w.setup_timer.start(60000)
        self.w.pull()
        self.until(lambda: self.w.transfer.value() == 25)
        self.w.close()
        self.until(lambda: services.pull is None)
        self.assertIsNone(services.probing)
        for timer in (services.timer, services.check, self.w.setup_timer):
            self.assertFalse(timer.isActive())

    def test_stop_interrupts_stalled_stream_before_server_closes(self):
        self.server.mode = "wait"
        self.w.model.setCurrentText("demo")
        self.w.save = Mock(return_value=True)
        self.w.prompt.setPlainText("question")
        self.w.send()
        self.until(self.server.streaming.is_set)
        self.w.stopGeneration()
        self.until(lambda: self.w.worker is None)
        self.assertFalse(self.server.timed_out)
        self.assertEqual(self.w.prompt.toPlainText(), "question")
        self.assertEqual(self.w.status.text(), self.w.extra["generation_stopped"])


class DesktopTests(unittest.TestCase):
    def test_cloud_pull_never_posts(self):
        services = main.Services(None)
        with patch.object(services.net, "post") as post:
            services.download("demo:cloud")
            services.download("demo:7b-cloud")
            post.assert_not_called()
        self.assertIsNone(services.pull)

    def test_oversized_complete_pull_record_is_rejected(self):
        services = main.Services(None)
        with patch.object(services.net, "post", return_value=Mock()) as post:
            services.download("test")
        reply = post.return_value
        reply.readAll.return_value = b'{"status":"success","detail":"' + b"x" * 65536 + b'"}\n'
        services.read()
        self.assertIn("Oversized", services.error)
        self.assertFalse(services.success)
        reply.abort.assert_called_once()

    def test_plain_text_preserves_indentation_and_escapes_markup(self):
        text = "    a  b\n\t<img src='file:///tmp/a'>"
        widget = rendering.Conversation()
        for role in ("user", "tool"):
            markup = rendering.transcript([dict(role=role, content=text)], {role: role})
            self.assertNotIn("<img", markup)
            widget.setHtml(markup)
            self.assertTrue(widget.toPlainText().endswith(text))

    def test_capacity(self):
        h = dict(ram=32, available=2, vram=24, free_vram=1)
        self.assertEqual(core.recommend(h), "qwen2.5:0.5b")
        self.assertEqual(core.recommend(dict(h, free_vram=9)), "qwen2.5:7b")

    def test_invalid_gpu_memory_cannot_poison_recommendation(self):
        with patch("core.subprocess.check_output", return_value="GPU, nan, inf, 40"), \
                patch("core.shutil.which", return_value="/usr/bin/nvidia-smi"):
            h = core.hardware()
        self.assertEqual(h["vram"], 0)
        self.assertIsNone(h["free_vram"])

    def test_gpu(self):
        with patch(
            "core.subprocess.check_output", return_value="Example, 8192, 4096, 42"
        ), patch("core.shutil.which", return_value="/usr/bin/nvidia-smi"):
            h = core.hardware()
            self.assertEqual((h["free_vram"], h["gpu_percent"]), (4, 42))

    def test_markdown(self):
        markup = rendering.MD.render(
            '**hello**\n\n![alt](file:///tmp/a) <img src="https://example.com">\n\n```python\nreturn 42\n```'
        )
        self.assertIn("<strong>hello</strong>", markup)
        self.assertIn("<span", markup)
        self.assertNotIn("<img", markup)
        widget = rendering.Conversation()
        widget.setHtml(markup)
        self.assertIn("return 42", widget.toPlainText())
