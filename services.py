"""Nonblocking local service discovery, download and telemetry."""

import json
from PySide6.QtCore import QObject, Signal, QUrl, QTimer, QRunnable, QThreadPool
from PySide6.QtNetwork import QNetworkRequest, QNetworkProxy, QNetworkAccessManager
import bootstrap
import core
from storage import decode_json


def limit_reply(reply, limit):
    """These JSON replies are consumed as a whole once finished."""
    reply.setReadBufferSize(limit + 1)

    def check_size():
        if reply.bytesAvailable() > limit and reply.isRunning():
            reply.abort()

    reply.readyRead.connect(check_size)


class Sample(QRunnable):
    def __init__(self, signal):
        super().__init__()
        self.signal = signal

    def run(self):
        try:
            self.signal.emit(core.hardware())
        except (OSError, RuntimeError, core.psutil.Error):
            # Telemetry is optional and the owning QObject can close mid-sample.
            return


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
        # Hardware sampling spawns nvidia-smi; 2.5s is plenty for a meter.
        self.timer.start(2500)
        self.check.start(15000)

    def stop(self):
        self.timer.stop()
        self.check.stop()
        if self.probing is not None:
            reply, self.probing = self.probing, None
            reply.abort()
        self.cancel()

    def _window_hidden(self):
        window = self.parent()
        return (window is not None and hasattr(window, "isMinimized")
                and (window.isMinimized()
                     or (getattr(window, "started", False)
                         and not window.isVisible())))

    def sample(self):
        if self._window_hidden():
            return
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
        if self.probing is not None or self._window_hidden():
            return
        self.probing = reply = self.net.get(self.request("/api/version", 2500))

        def complete():
            reply.deleteLater()
            if self.probing is not reply:
                return
            self.probing = None
            try:
                if reply.error() != reply.NetworkError.NoError or reply.bytesAvailable() > 65536:
                    raise ValueError("Invalid Ollama version response")
                data = decode_json(bytes(reply.readAll()))
                ok = (
                    reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200
                    and isinstance(data, dict)
                    and isinstance(data.get("version"), str)
                    and bool(data["version"].strip())
                )
            except (ValueError, TypeError, RecursionError):
                ok = False
            self.online.emit(ok)

        reply.finished.connect(complete)
        limit_reply(reply, 65536)

    def download(self, model):
        if self.pull is not None:
            return
        if core.cloud_model(model):
            self.finished.emit("Cloud models are not supported", False)
            return
        try:
            # Same disk-space precheck as first-run setup: refuse a
            # multi-GB pull the disk cannot hold, before it starts.
            bootstrap.check_disk_space(model)
        except bootstrap.BootstrapError as exc:
            self.finished.emit(str(exc), False)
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
        reply.setReadBufferSize(65536)
        reply.readyRead.connect(lambda: self.read() if self.pull is reply else None)
        reply.finished.connect(lambda: self.done(model) if self.pull is reply else None)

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
                status, percent = core.pull_progress(decode_json(line))
                self.success = status == "success"
                self.progress.emit(status, percent)
                # A progress slot can abort this reply and start a retry.
                if self.pull is not reply or self.cancelled:
                    return
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            self.error = str(exc)[:240]
            if not final and self.pull.isRunning():
                self.pull.abort()

    def done(self, model):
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
        self.buffer = b""
        reply.deleteLater()
        if not self.error and not self.cancelled:
            # A successful pull can install a remote alias. Keep the transfer
            # cancellable until the local model list confirms the selection.
            self.pull = check = self.net.get(self.request("/api/tags", 5000))
            check.finished.connect(lambda: self.checked(check, model))
            limit_reply(check, core.MAX_REPLY)
            return
        self.pull = None
        self.finished.emit(self.error if not self.cancelled else "", self.cancelled)

    def checked(self, reply, model):
        reply.deleteLater()
        if self.pull is not reply:
            return
        self.pull = None
        if not self.cancelled:
            try:
                if (reply.error() != reply.NetworkError.NoError
                        or reply.bytesAvailable() > core.MAX_REPLY
                        or reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200):
                    raise ValueError("Cannot verify downloaded model")
                names = core.local_model_names(decode_json(bytes(reply.readAll())))
                core.require_local_model(model, names)
            except (ValueError, TypeError, RecursionError):
                self.error = "local_model"
        self.finished.emit(self.error, self.cancelled)
