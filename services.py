"""Nonblocking local service discovery, download and telemetry."""

import json
from PySide6.QtCore import QObject, Signal, QUrl, QTimer, QRunnable, QThreadPool
from PySide6.QtNetwork import QNetworkRequest, QNetworkProxy, QNetworkAccessManager
import core


class Sample(QRunnable):
    def __init__(self, signal):
        super().__init__()
        self.signal = signal

    def run(self):
        self.signal.emit(core.hardware())


class Services(QObject):
    sampled = Signal(dict)
    online = Signal(bool)
    progress = Signal(str, int)
    finished = Signal(str, bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.net = QNetworkAccessManager(self)
        self.net.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        self.pull = None
        self.probing = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sample)
        self.check = QTimer(self)
        self.check.timeout.connect(self.probe)

    def start(self):
        self.sample()
        self.probe()
        self.timer.start(2000)
        self.check.start(10000)

    def sample(self):
        if self.pool.activeThreadCount() == 0:
            self.pool.start(Sample(self.sampled))

    def request(self, path, timeout):
        req = QNetworkRequest(QUrl(core.BASE + path))
        req.setAttribute(
            QNetworkRequest.RedirectPolicyAttribute,
            QNetworkRequest.ManualRedirectPolicy,
        )
        req.setTransferTimeout(timeout)
        return req

    def probe(self):
        if self.probing:
            return
        self.probing = True
        reply = self.net.get(self.request("/api/version", 2500))

        def complete():
            self.probing = False
            try:
                data = json.loads(bytes(reply.readAll()))
                ok = (
                    reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200
                    and isinstance(data, dict)
                    and bool(data.get("version"))
                )
            except (ValueError, TypeError):
                ok = False
            reply.deleteLater()
            self.online.emit(ok)

        reply.finished.connect(complete)

    def download(self, model):
        if self.pull is not None:
            return
        self.buffer = b""
        self.error = ""
        self.cancelled = self.success = False
        req = self.request("/api/pull", 60000)
        req.setHeader(QNetworkRequest.ContentTypeHeader, "application/json")
        self.pull = self.net.post(
            req, json.dumps({"model": model, "stream": True}).encode()
        )
        self.pull.readyRead.connect(self.read)
        self.pull.finished.connect(self.done)

    def cancel(self):
        if self.pull is not None:
            self.cancelled = True
            self.pull.abort()

    def read(self, final=False):
        if self.cancelled or self.error:
            return
        self.buffer += bytes(self.pull.readAll())
        lines = self.buffer.split(b"\n")
        self.buffer = b"" if final else lines.pop()
        try:
            if len(self.buffer) > 65536:
                raise ValueError("Oversized progress record")
            for line in lines:
                if not line.strip():
                    continue
                data = json.loads(line)
                if not isinstance(data, dict):
                    raise ValueError("Invalid pull response")
                if data.get("error"):
                    raise ValueError(str(data["error"]))
                status = str(data.get("status", ""))
                self.success = status == "success"
                total = int(data.get("total") or 0)
                count = int(data.get("completed") or 0)
                percent = max(0, min(100, count * 100 // total)) if total > 0 else -1
                self.progress.emit(status[:160], percent)
        except (ValueError, TypeError, OverflowError) as exc:
            self.error = str(exc)[:240]
            if not final and self.pull.isRunning():
                self.pull.abort()

    def done(self):
        reply = self.pull
        self.read(True)
        if not self.error and reply.error() != reply.NetworkError.NoError:
            self.error = reply.errorString()
        if not self.error and (
            not self.success
            or reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200
        ):
            self.error = "Incomplete Ollama response"
        self.pull = None
        reply.deleteLater()
        self.finished.emit(self.error if not self.cancelled else "", self.cancelled)
