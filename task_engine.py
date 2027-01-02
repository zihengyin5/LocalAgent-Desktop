"""Unified agent task engine: state machine, event log and hard limits.

Pure logic, no Qt and no I/O, so it is unit-testable everywhere.
The UI/model never decide permissions here; this module only tracks
lifecycle, deduplicates identical tool calls, enforces a total
deadline / call budget and records a capped, redacted event log.
"""
import hashlib
import json
import threading
import time

STATES = ("QUEUED", "PLANNING", "RUNNING", "WAITING_APPROVAL", "PAUSED",
          "CANCELLING", "VERIFYING", "COMPLETED", "PARTIAL", "FAILED",
          "CANCELLED", "INTERRUPTED")
TERMINAL = frozenset({"COMPLETED", "PARTIAL", "FAILED", "CANCELLED",
                      "INTERRUPTED"})
_TRANSITIONS = {
    "QUEUED": {"PLANNING", "RUNNING", "CANCELLING", "FAILED"},
    "PLANNING": {"RUNNING", "WAITING_APPROVAL", "PAUSED", "CANCELLING",
                 "VERIFYING", "FAILED"},
    "RUNNING": {"WAITING_APPROVAL", "PAUSED", "VERIFYING", "CANCELLING",
                "COMPLETED", "PARTIAL", "FAILED", "INTERRUPTED"},
    "WAITING_APPROVAL": {"RUNNING", "PAUSED", "CANCELLING", "FAILED",
                         "INTERRUPTED"},
    "PAUSED": {"RUNNING", "CANCELLING", "FAILED", "INTERRUPTED"},
    "CANCELLING": {"CANCELLED", "PARTIAL", "FAILED"},
    "VERIFYING": {"COMPLETED", "PARTIAL", "FAILED", "CANCELLING",
                  "INTERRUPTED"},
}
MAX_EVENTS = 200
MAX_CALLS = 20
# Wall-clock ceiling from creation, pause included.  Pausing
# freezes the working deadline, but a task left paused for hours
# must not resume with a fresh budget as if no time had passed.
HARD_CAP_SECONDS = 3600
# Only side-effect-free tools may be retried automatically, once.
RETRYABLE = frozenset({"calculate", "web_search"})


class TaskError(ValueError):
    pass


def fingerprint(name, args):
    """Stable identity of a tool call; never stores the raw arguments."""
    try:
        payload = json.dumps(args, ensure_ascii=False, sort_keys=True,
                             allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        payload = repr(type(args))
    return hashlib.sha256((name + "\0" + payload).encode("utf8")).hexdigest()


class TaskEngine:
    def __init__(self, deadline_seconds=600, max_calls=MAX_CALLS, clock=None):
        if not 0 < deadline_seconds <= 3600:
            raise TaskError("Invalid deadline")
        if not 1 <= max_calls <= MAX_CALLS:
            raise TaskError("Invalid call budget")
        self._clock = clock or time.monotonic
        self._started = self._clock()
        self._deadline_seconds = deadline_seconds
        self._deadline = self._started + deadline_seconds
        self.max_calls = max_calls
        self.state = "QUEUED"
        self.events = []
        self.calls_made = 0
        self.failures = 0
        self.successes = 0
        self.denied = 0
        self.blocked = 0   # rejected before admission (never admitted)
        self.timeouts = 0  # admitted, approval wait timed out
        self._seen = {}
        self._lock = threading.RLock()
        self._paused_at = None
        self.pause_event = threading.Event()
        self.pause_event.set()  # set = running, clear = paused
        self._log("created", "")

    def _log(self, kind, detail):
        # Detail is a tool name / state only: never arguments or results,
        # so the log is safe to persist and show in a privacy centre.
        self.events.append({"t": round(self._clock() - self._started, 3),
                            "kind": kind, "detail": str(detail)[:80]})
        del self.events[:-MAX_EVENTS]

    def transition(self, state):
        with self._lock:
            if state == self.state:
                return self.state
            if state not in _TRANSITIONS.get(self.state, set()):
                raise TaskError(f"Invalid transition {self.state}->{state}")
            self.state = state
            self._log("state", state)
            return state

    def pause(self):
        with self._lock:
            if self.expired():
                return False  # no pausing past the deadline/hard cap
            if self.state not in ("RUNNING", "PLANNING", "WAITING_APPROVAL"):
                return False
            self.pause_event.clear()
            self._paused_at = self._clock()
            self.transition("PAUSED")
            return True

    def resume(self):
        with self._lock:
            if self._clock() - self._started >= HARD_CAP_SECONDS:
                # Hard cap passed while paused: wake waiters so they
                # exit as expired; never re-enter RUNNING.
                self.pause_event.set()
                return False
            if self._paused_at is not None:
                # Paused time does not consume the task deadline:
                # shift it by the paused duration on resume, but
                # never past the wall-clock hard cap.
                self._deadline = min(
                    self._deadline + self._clock() - self._paused_at,
                    self._started + HARD_CAP_SECONDS)
                self._paused_at = None
            self.pause_event.set()
            if self.state == "PAUSED":
                self.transition("RUNNING")
            return True

    def hard_remaining(self):
        return max(0.0, self._started + HARD_CAP_SECONDS - self._clock())

    def wait_if_paused(self, cancel=None, timeout=0.2):
        """Cooperative pause: block between steps until resumed,
        cancelled, or expired.  The hard cap is a wake-up condition,
        not just a predicate checked at entry points: a task paused
        past 3600s must release its waiting thread (callers classify
        the False return via expired() as timeout, not denial)."""
        while True:
            if cancel is not None and cancel.is_set():
                return False
            if self.expired():
                return False
            wait = min(timeout, 0.2, max(0.01, self.hard_remaining()))
            if self.pause_event.wait(wait):
                if cancel is not None and cancel.is_set():
                    return False
                return not self.expired()

    def expired(self):
        if self._clock() - self._started >= HARD_CAP_SECONDS:
            return True  # hard cap applies even while paused
        if self._paused_at is not None:
            return False  # working deadline is frozen while paused
        return self._clock() >= self._deadline

    def remaining(self):
        now = self._paused_at if self._paused_at is not None else self._clock()
        # Clamp to the total budget: (started + budget) - now can
        # round a hair above budget when now is still ~started.
        return max(0.0, min(self._deadline_seconds,
                            self._deadline - now,
                            self._started + HARD_CAP_SECONDS
                            - self._clock()))

    def admit(self, name, args):
        """Gate one tool call. Returns (allowed, reason, fingerprint)."""
        fp = fingerprint(name, args)
        with self._lock:
            if self.state in TERMINAL:
                return False, "task finished", fp
            if self.state != "RUNNING":
                # QUEUED/PLANNING/WAITING_APPROVAL/PAUSED must not
                # admit work: approval-wait or pause is not execution.
                return False, "task not running", fp
            if self.expired():
                self._log("deadline", name)
                return False, "task deadline exceeded", fp
            if fp in self._seen:
                self._log("duplicate", name)
                return False, "duplicate tool call blocked", fp
            if self.calls_made >= self.max_calls:
                self._log("budget", name)
                return False, "tool call budget exceeded", fp
            self._seen[fp] = name
            self.calls_made += 1
            self._log("call", name)
            return True, "", fp

    def admit_retry(self, name):
        """Gate an automatic retry: same deadline and call budget as a
        fresh call (the fingerprint is already seen, so admit() would
        reject it as a duplicate). Returns (allowed, reason)."""
        with self._lock:
            if self.state in TERMINAL:
                return False, "task finished"
            if self.state != "RUNNING":
                return False, "task not running"
            if self.expired():
                self._log("deadline", name)
                return False, "task deadline exceeded"
            if self.calls_made >= self.max_calls:
                self._log("budget", name)
                return False, "tool call budget exceeded"
            self.calls_made += 1
            self._log("retry", name)
            return True, ""

    def note(self, kind, detail=""):
        with self._lock:
            self._log(kind, detail)

    def note_blocked(self, name):
        """A call rejected before admission (unavailable, duplicate,
        over budget, deadline).  It was never admitted, so it must
        not inflate denied/failed past the admitted count -- that
        inconsistency made task_history reject the whole record.
        It still bars a COMPLETED finish via finish()."""
        with self._lock:
            if self.state in TERMINAL:
                return
            self.blocked += 1
            self._log("result_blocked", name)

    def note_result(self, name, status):
        """Record a tool outcome; failures bar a COMPLETED finish."""
        with self._lock:
            if self.state in TERMINAL:
                return  # late results never rewrite a finished task
            if status == "ok":
                self.successes += 1
            elif status == "timeout":
                # Approval wait expired: distinct from the user
                # actively refusing, in counts and in the timeline.
                self.timeouts += 1
                self.failures += 1
            elif status == "denied":
                # A refusal is not a tool failure; keep it separate
                # so history can tell "user said no" from "it broke".
                # It still bars a COMPLETED finish via finish().
                self.denied += 1
                self.failures += 1
            else:
                self.failures += 1
            self._log("result_" + str(status)[:20], name)

    def finish(self, ok=True, partial=False, cancelled=False, interrupted=False):
        # Whole finish under the lock: a concurrent note_result /
        # transition from the worker thread must not interleave
        # with the state walk below (RLock: helpers re-enter).
        with self._lock:
            if ok and (self.failures or self.blocked):
                # A denied/failed/timed-out tool is never COMPLETED, even
                # if the model later produced a final answer.
                partial = bool(self.successes)
                ok = bool(self.successes)
            target = "PARTIAL" if partial else "COMPLETED" if ok else "FAILED"
            if interrupted:
                target = "INTERRUPTED"
            elif cancelled:
                target = "PARTIAL" if partial and self.successes else "CANCELLED"
            if self.state in TERMINAL:
                return self.state
            if self.state in ("QUEUED", "PLANNING"):
                self.transition("RUNNING")
            if self.state == "PAUSED":
                if self.expired():
                    # Settle without resume(): transition via
                    # CANCELLING so PARTIAL/FAILED is reachable and
                    # waiters are woken.
                    self.pause_event.set()
                    self._paused_at = None
                    self.transition("CANCELLING")
                    if target == "COMPLETED":
                        target = "PARTIAL" if self.successes else "FAILED"
                    if target not in ("PARTIAL", "CANCELLED", "FAILED"):
                        target = "PARTIAL" if self.successes else "FAILED"
                else:
                    self.resume()
            if self.state == "WAITING_APPROVAL":
                self.transition("RUNNING")
            if self.expired() and target == "COMPLETED":
                target = "PARTIAL" if self.successes else "FAILED"
            if self.state == "CANCELLING" and target not in ("PARTIAL", "CANCELLED", "FAILED"):
                target = "PARTIAL" if partial else "CANCELLED"
            if target in ("CANCELLED", "PARTIAL") and cancelled and self.state not in ("CANCELLING",):
                self.transition("CANCELLING")
            # INTERRUPTED from QUEUED/PLANNING already routed via
            # RUNNING above, so no special case is needed here.
            return self.transition(target)

    def record(self):
        """Persistable summary: counts/states only, no arguments/results."""
        with self._lock:
            return {"state": self.state, "calls": self.calls_made,
                    # admitted >= ok+failed+denied+timeout: an
                    # admitted call may end withheld/cancelled with
                    # no result.  blocked counts pre-admission
                    # rejections separately, so it can exceed the
                    # admitted count without breaking the invariant.
                    "counts": {"admitted": self.calls_made,
                               "ok": self.successes,
                               "failed": self.failures - self.denied
                               - self.timeouts,
                               "denied": self.denied,
                               "blocked": min(self.blocked, 10000),
                               "timeout": self.timeouts},
                    "events": list(self.events[-MAX_EVENTS:])}
