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
        self.probing = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sample)
        self.check = QTimer(self)
        self.check.timeout.connect(self.probe)

    def start(self):
        self.sample()
        self.probe()
        self.timer.start(2000)
        self.check.start(10000)

    def stop(self):
        self.timer.stop()
        self.check.stop()
        if self.probing is not None:
            reply, self.probing = self.probing, None
            reply.abort()
        self.cancel()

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
        if self.probing is not None:
            return
        self.probing = reply = self.net.get(self.request("/api/version", 2500))

        def complete():
            reply.deleteLater()
            if self.probing is not reply:
                return
            self.probing = None
            try:
                data = json.loads(bytes(reply.readAll()))
                ok = (
                    reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200
                    and isinstance(data, dict)
                    and reply.error() == reply.NetworkError.NoError
                    and isinstance(data.get("version"), str)
                    and bool(data["version"].strip())
                )
            except (ValueError, TypeError, RecursionError):
                ok = False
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
        reply = self.pull
        reply.readyRead.connect(lambda: self.read() if self.pull is reply else None)
        reply.finished.connect(lambda: self.done() if self.pull is reply else None)

    def cancel(self):
        if self.pull is not None:
            self.cancelled = True
            self.pull.abort()

    def read(self, final=False):
        if self.cancelled or self.error:
            return
        reply = self.pull
        self.buffer += bytes(reply.readAll())
        lines = self.buffer.split(b"\n")
        self.buffer = b"" if final else lines.pop()
        try:
            if len(self.buffer) > 65536:
                raise ValueError("Oversized progress record")
            for line in lines:
                if len(line) > 65536:
                    raise ValueError("Oversized progress record")
                if not line.strip():
                    continue
                status, percent = core.pull_progress(json.loads(line))
                self.success = status == "success"
                self.progress.emit(status, percent)
                # A progress slot can abort this reply and start a retry.
                if self.pull is not reply or self.cancelled:
                    return
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            self.error = str(exc)[:240]
            if not final and self.pull.isRunning():
                self.pull.abort()

    def done(self):
        reply = self.pull
        self.read(True)
        if self.pull is not reply:
            return
        if not self.error and reply.error() != reply.NetworkError.NoError:
            self.error = reply.errorString()
        if not self.error and (
            not self.success
            or reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200
        ):
            self.error = "Incomplete Ollama response"
        self.pull = None
        self.buffer = b""
        reply.deleteLater()
        self.finished.emit(self.error if not self.cancelled else "", self.cancelled)
