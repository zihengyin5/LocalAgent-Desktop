import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import main, core, rendering

app = main.QApplication.instance() or main.QApplication([])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"version":"1.0"}')

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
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
            self.server.release.wait(4)
        elif self.server.mode == "ok":
            self.wfile.write(b'{"status":"success"}')


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.release = threading.Event()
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
        self.until(lambda: self.w.connected is True)
        self.assertTrue(self.w.install.isHidden())

    def test_cancel_retry(self):
        self.server.mode = "wait"
        self.w.pull()
        self.until(lambda: self.w.transfer.value() == 25)
        self.w.cancel.click()
        self.until(lambda: self.w.services.pull is None)
        self.assertFalse(self.w.retry.isHidden())
        self.server.mode = "ok"
        self.w.retry.click()
        self.until(lambda: self.w.services.pull is None)
        self.assertEqual(self.w.status.text(), self.w.extra[8])
        self.assertTrue(self.w.model.isEnabled())

    def test_recover(self):
        for mode in ("redirect", "truncated"):
            self.server.mode = mode
            self.w.pull()
            self.until(lambda: self.w.services.pull is None)
            self.assertFalse(self.w.retry.isHidden())
            self.w.prompt.setPlainText("hello")
            self.assertTrue(self.w.buttons[-1].isEnabled())


class DesktopTests(unittest.TestCase):
    def test_capacity(self):
        h = dict(ram=32, available=2, vram=24, free_vram=1)
        self.assertEqual(core.recommend(h), "qwen2.5:0.5b")
        self.assertEqual(core.recommend(dict(h, free_vram=9)), "qwen2.5:7b")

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
