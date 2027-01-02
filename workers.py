"""Background QThread workers, extracted from main.py/panels.py.

Every worker runs off the UI thread and reports back through Qt
signals or plain attributes the UI reads after ``finished``.  No
worker touches widgets.  ``main`` and ``panels`` re-export these
names so existing call sites and tests keep working.
"""
import sys
import threading
import time

import requests
from PySide6.QtCore import QThread, Signal

import bootstrap
import core
import generation
import model_center
import model_client
import task_engine
import tools as toolreg
import updater


class Worker(QThread):
    chunk = Signal()
    failed = Signal(str)
    result = Signal(list)
    plan_ready = Signal()

    def __init__(self, kind, data, prepare=None, deadline_provider=None):
        super().__init__()
        self.prepare = prepare
        self.deadline_provider = deadline_provider
        self.kind = kind
        self.data = data
        self.calls = []
        self.pending = []
        self.pending_thinking = []
        self.thinking = []
        self.buffer_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.metrics = generation.GenerationMetrics(time.monotonic())

    def cancel(self):
        self.cancel_event.set()

    def take_chunks(self):
        with self.buffer_lock:
            pending, self.pending = self.pending, []
        return "".join(pending)

    def take_thinking(self):
        with self.buffer_lock:
            pending, self.pending_thinking = self.pending_thinking, []
        return "".join(pending)

    def run(self):
        try:
            if self.kind == "chat":
                # Measured from request start (prepare included): the
                # first-token time is what the user actually waited.
                self.metrics = generation.GenerationMetrics(time.monotonic())
                if self.prepare:
                    self.prepare(self.cancel_event)
                if self.cancel_event.is_set():
                    raise core.StreamCancelled
                total = 0
                # Generation inherits the task engine's remaining
                # budget (working deadline and hard cap), evaluated
                # after prepare/plan approval; it must not reset to
                # a fresh 600s every tool round.
                deadline = (self.deadline_provider()
                            if self.deadline_provider else None)
                if deadline is not None and deadline <= 0:
                    raise RuntimeError("Ollama response timed out")
                for x in model_client.select_client().stream_chat(
                        self.data, cancel=self.cancel_event,
                        deadline=deadline):
                    self.metrics.note_event(x)
                    message = x.get("message", {})
                    if not isinstance(message, dict):
                        raise ValueError("Invalid message")
                    calls = message.get("tool_calls")
                    if calls is not None:
                        if not isinstance(calls, list) or len(self.calls) + len(calls) > 4:
                            raise ValueError("Unexpected tool calls")
                        self.calls.extend(calls)
                    content = message.get("content", "")
                    thinking = message.get("thinking", "")
                    if not isinstance(content, str) or not isinstance(thinking, str):
                        raise ValueError("Invalid message content")
                    if thinking:
                        self.metrics.note_text(thinking, time.monotonic())
                        # Reasoning models (gpt-oss, qwen3, deepseek-r1)
                        # may think for a long time before any answer
                        # token.  Thinking is counted for metrics and
                        # shown only as a "thinking" status, never as
                        # chat text: gpt-oss reasoning leaked into the
                        # transcript as an assistant message before a
                        # tool call.  Only final content is displayed
                        # or saved.
                        thinking.encode("utf8")
                        total += len(thinking)
                        if total > 1024 * 1024:
                            raise ValueError("Oversized reply")
                        self.thinking.append(thinking)
                        with self.buffer_lock:
                            wake = not self.pending and not self.pending_thinking
                            self.pending_thinking.append(thinking)
                        if wake:
                            self.chunk.emit()
                    total += len(content)
                    if total > 1024 * 1024:
                        raise ValueError("Oversized reply")
                    if content:
                        self.metrics.note_text(content, time.monotonic())
                        content.encode("utf8")
                        # At most one outstanding wake-up while the UI batches tokens.
                        with self.buffer_lock:
                            wake = not self.pending
                            self.pending.append(content)
                        if wake:
                            self.chunk.emit()
            elif self.kind == "delete":
                model_client.select_client().delete_model(self.data)
            elif self.kind == "refresh":
                names = model_client.select_client().list_models()
                # Probe capabilities here, off the UI thread, so the
                # result handler can tell a custom embedding model
                # (unknown name, embedding-only) from a chat model.
                core.chat_models(names)
                self.result.emit(names)
        except core.StreamCancelled:
            self.failed.emit("cancelled")
        except TimeoutError:
            self.failed.emit("cancelled" if self.cancel_event.is_set()
                             else "timeout")
        except core.LocalModelError:
            self.failed.emit("local_model")
        except requests.ConnectionError:
            self.failed.emit("offline")
        except Exception as e:
            self.failed.emit("cancelled" if self.cancel_event.is_set() else str(e)[:400])
        finally:
            self.metrics.finish(time.monotonic())

class ToolWorker(QThread):
    """Executes user-approved tool calls off the UI thread."""

    needs = Signal(str, object)
    progress = Signal(str, str)  # tool name, begin/ok/fail

    def __init__(self, calls, offered, rounds, manager, computer, engine=None):
        super().__init__()
        self.calls = calls
        self.offered = offered
        self.rounds = rounds
        self.manager = manager
        self.computer = computer
        self.engine = engine or task_engine.TaskEngine()
        self.cancel_event = threading.Event()
        self.decision = threading.Event()
        self.approved = False
        self.results = []
        self.error = ""
        # Sequence of the approval currently awaiting a decision.
        # A dialog left open past the deadline is stale: its late
        # answer must never leak into the next ask().
        self._ask_seq = 0
        self._pending_seq = None
        # True when the last ask() ended by deadline, not by the
        # user answering no; dispatch records it as a timeout.
        self.approval_timed_out = False

    def cancel(self):
        self.cancel_event.set()
        self.decision.set()

    def ask(self, text, preview):
        self.decision.clear()
        self.approved = False
        self.approval_timed_out = False
        if self.cancel_event.is_set():
            return False
        if self.engine.expired():
            self.approval_timed_out = True
            return False
        try:
            self.engine.transition("WAITING_APPROVAL")
        except task_engine.TaskError:
            pass
        self._ask_seq += 1
        self._pending_seq = self._ask_seq
        self.needs.emit(text, preview)
        # Approval waiting counts against the task deadline: an
        # approval that arrives after it must not execute the tool.
        # Pausing freezes that deadline, so the wait must freeze
        # too -- a wall-clock wait auto-denied approvals that were
        # merely paused.  The hard cap still applies while paused
        # (engine.expired()).
        while not self.decision.is_set() and not self.cancel_event.is_set():
            if self.engine.expired():
                self.approval_timed_out = True
                break
            if not self.engine.pause_event.is_set():
                self.decision.wait(0.05)
                continue
            self.decision.wait(min(0.05, max(0.0,
                                              self.engine.remaining())))
        self._pending_seq = None  # consumed; late dialog answers are stale
        if self.engine.expired():
            if not self.decision.is_set() or self.approved:
                # No answer by the deadline, or an approval that
                # only arrived after it: both are timeouts.  A
                # refusal the dialog reported (approval_timed_out
                # already set by the dialog timer, or a plain no
                # clicked before expiry) keeps its classification.
                self.approval_timed_out = True
            self.approved = False
        try:
            if self.engine.state == "WAITING_APPROVAL":
                self.engine.transition("RUNNING")
        except task_engine.TaskError:
            pass
        if self.approved and self.engine.state == "PAUSED":
            # Paused during the approval dialog: do not execute
            # until resumed (or cancelled).
            if not self.engine.wait_if_paused(self.cancel_event):
                if self.engine.expired() and not self.cancel_event.is_set():
                    self.approval_timed_out = True
                return False
        if self.approved and self.engine.expired():
            self.approval_timed_out = True
            return False
        return self.approved and not self.cancel_event.is_set()

    def run(self):
        try:
            if self.engine.state == "QUEUED":
                self.engine.transition("RUNNING")
            self.results = toolreg.dispatch(
                self.calls, self.offered, self.rounds, self.ask,
                self.cancel_event, self.manager, self.computer,
                engine=self.engine,
                on_event=lambda name, phase: self.progress.emit(name, phase))
        except toolreg.ToolError:
            self.cancel_event.set()
        except Exception as exc:
            # An unexpected dispatch failure is a task failure, not
            # a user cancellation; tools_done reports it as such.
            self.error = str(exc)[:400] or type(exc).__name__

class UpdateWorker(QThread):
    """GitHub Release check / verified download+stage, off the UI thread."""

    done = Signal(object, str)
    progress = Signal(int)

    def __init__(self, release=None, install_dir=None):
        super().__init__()
        self.release = release  # None = check only
        self.install_dir = install_dir
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            if self.release is None:
                self.done.emit(updater.fetch_latest(), "")
            else:
                prepared = updater.prepare_update(
                    self.release, self.install_dir,
                    progress=self.progress.emit,
                    cancel=self.cancel_event)
                self.done.emit(prepared, "")
        except Exception as exc:
            self.done.emit(None, str(exc)[:300])

class BootstrapWorker(QThread):
    """First-run setup: check, wait for the user's confirmation, then
    provision Ollama + the default model (see bootstrap.py)."""

    progress = Signal(str, int, str)
    needs = Signal(str)

    def __init__(self):
        super().__init__()
        self.cancel_event = threading.Event()
        self.decision = threading.Event()
        self.approved = False
        self.outcome = (False, "cancelled", "")
        self.models = []
        self.executable = None
        # Decided before the confirmation prompt so the model the
        # user approves is exactly the model that gets downloaded.
        self.model = ""

    def approve(self, value):
        self.approved = value
        self.decision.set()

    def cancel(self):
        self.cancel_event.set()
        self.decision.set()

    def run(self):
        try:
            reason = bootstrap.needs_setup(self.models)
            if self.cancel_event.is_set():
                return
            if not reason:
                models = self.models
                chat = [n for n in models if not core.known_non_chat(n)]
                preferred = bootstrap.default_model()
                model = preferred if preferred in chat else chat[0]
                self.outcome = (True, "", model)
                return
            if reason == "start" and sys.platform == "win32":
                self.executable = bootstrap.find_ollama()
                if self.executable is None:
                    raise bootstrap.BootstrapError("Ollama path changed. Retry setup.")
            self.model = bootstrap.default_model()
            self.needs.emit(reason)
            self.decision.wait()
            if self.cancel_event.is_set():
                self.outcome = (False, "cancelled", "")
                return
            if not self.approved:
                self.outcome = (False, "declined", "")
                return
            model = bootstrap.ensure_ready(
                progress=lambda stage, percent, detail="": self.progress.emit(
                    stage, percent, detail
                ),
                cancel=self.cancel_event,
                model=self.model,
                expected_executable=self.executable,
            )
            self.outcome = (True, "", model)
        except (bootstrap.BootstrapCancelled, core.StreamCancelled):
            self.outcome = (False, "cancelled", "")
        except Exception as e:
            self.outcome = (False, str(e), "")

class IndexWorker(QThread):
    progress = Signal(int, int)

    def __init__(self, index, folder=None, query=None, scope="current"):
        super().__init__()
        self.index = index
        self.folder = folder
        self.query = query
        self.scope = scope
        self.results = []
        self.error = ""
        self.cancelled = False
        self.skipped = 0

    def run(self):
        try:
            if self.query is None:
                result = self.index.rebuild(
                    self.folder, self.isInterruptionRequested,
                    progress=lambda done, total: self.progress.emit(done, total))
                self.cancelled = result is None
            else:
                self.results = self.index.search(
                    self.query, self.isInterruptionRequested, self.scope)
                self.skipped = getattr(self.index, "last_search_skipped", 0)
                self.cancelled = self.isInterruptionRequested()
        except Exception as exc:
            # Any failure must surface as an error, never as
            # "no results" (the old narrow except let other types
            # kill the thread silently).
            self.error = str(exc) or type(exc).__name__

class McpTestWorker(QThread):
    def __init__(self, client):
        super().__init__()
        self.client = client
        self.error = ""
        self.tools = []
        self.cancel = threading.Event()

    def run(self):
        try:
            self.client.start(self.cancel)
            self.tools = [t["name"] for t in self.client.tools]
        except Exception as exc:
            # Never report "OK · 0 tools" for a crashed test: any
            # exception type becomes a visible failure.
            self.error = str(exc) or type(exc).__name__
            self.tools = []
        finally:
            self.client.close()

class CompareWorker(QThread):
    """Sequential same-prompt runs on two installed local models.

    chat_once has no mid-request cancel, so cancellation is checked
    between models and a result that lands after cancel is reported
    as cancelled, never shown as a fresh answer. The manually
    selected chat model is untouched: models run by name only.
    """

    progress = Signal(str)
    done = Signal(list)

    def __init__(self, models, prompt):
        super().__init__()
        self.models = models
        self.prompt = prompt
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        results = []
        for model in self.models:
            if self.cancel_event.is_set():
                results.append({"model": model, "status": "cancelled"})
                continue
            self.progress.emit(model)
            started = time.monotonic()
            try:
                text = model_client.select_client().chat_once(
                    model, [{"role": "user", "content": self.prompt}],
                    timeout=(2, 120))
            except Exception as exc:
                status = "cancelled" if self.cancel_event.is_set() else "error"
                results.append({"model": model, "status": status,
                                "error": str(exc)[:400],
                                "elapsed": time.monotonic() - started})
                continue
            if self.cancel_event.is_set():
                results.append({"model": model, "status": "cancelled",
                                "elapsed": time.monotonic() - started})
            else:
                results.append({"model": model, "status": "ok", "text": text,
                                "elapsed": time.monotonic() - started})
        try:
            rows = model_center.compare_rows(results)
        except Exception:
            rows = [{"model": r["model"], "status": "error",
                     "error": "result formatting failed"} for r in results]
        self.done.emit(rows)
