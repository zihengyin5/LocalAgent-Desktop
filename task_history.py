"""Persisted agent task history: redacted records only.

A record keeps the lifecycle state, tool-call count and the capped
event log from task_engine (tool names / states only, never tool
arguments, results or chat content), plus wall-clock start/end so the
timeline can show when a task ran.  Stored through storage.JsonFile,
so on Windows it is DPAPI-encrypted at rest like the rest of the
profile; a malformed file is left untouched and surfaced as an error
instead of being silently overwritten.
"""
import math
import re
import time
from pathlib import Path

import storage
from task_engine import MAX_CALLS, MAX_EVENTS, TERMINAL

MAX_RECORDS = 100
_KINDS = frozenset({"created", "state", "call", "duplicate", "budget",
                    "deadline", "approval", "retry", "plan",
                    "plan_invalid", "plan_step", "result_ok", "result_denied",
                    "result_failed", "result_withheld", "result_blocked",
                    "result_timeout"})
# Event detail is a tool name or a state; anything else is dropped so a
# hand-edited or corrupted record cannot smuggle chat content into the
# timeline (or back out through an export of the profile).
_DETAIL = re.compile(r"[A-Za-z0-9_-]{0,80}\Z")


def _number(value, low, high):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and low <= value <= high)


def clean_event(event):
    if not isinstance(event, dict) or set(event) != {"t", "kind", "detail"}:
        return None
    if event["kind"] not in _KINDS:
        return None
    if not _number(event["t"], 0, 86400):
        return None
    if not isinstance(event["detail"], str) or not _DETAIL.match(event["detail"]):
        return None
    return {"t": round(float(event["t"]), 3), "kind": event["kind"],
            "detail": event["detail"]}


def clean_record(record, started=None, ended=None):
    """Validate/sanitise one engine record; None when unusable.

    Unknown keys are stripped rather than rejected so a record written
    by a newer build still loads, but nothing outside the whitelist
    (state/calls/events/timestamps) can ever be persisted.
    """
    if not isinstance(record, dict):
        return None
    state = record.get("state")
    calls = record.get("calls")
    events = record.get("events")
    if state not in TERMINAL:
        return None
    if not isinstance(calls, int) or isinstance(calls, bool) \
            or not 0 <= calls <= MAX_CALLS:
        return None
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        return None
    cleaned = [clean_event(event) for event in events]
    if any(event is None for event in cleaned):
        return None
    if started is None:
        started = record.get("started")
    if ended is None:
        ended = record.get("ended")
    if not _number(started, 0, 4102444800) or not _number(ended, 0, 4102444800):
        return None
    if ended < started or ended - started > 86400:
        return None
    result = {"state": state, "calls": calls, "events": cleaned,
              "started": round(float(started), 3),
              "ended": round(float(ended), 3)}
    counts = record.get("counts")
    if counts is not None:
        # Optional for records written before counts existed; when
        # present it must be exact, consistent with calls, and
        # carry nothing beyond the tallies.  The original four-key
        # form stays readable; the six-key form adds blocked
        # (pre-admission rejections, may exceed admitted) and
        # timeout (admitted approval waits that expired).
        keys = set(counts) if isinstance(counts, dict) else set()
        if keys not in ({"admitted", "ok", "failed", "denied"},
                        {"admitted", "ok", "failed", "denied",
                         "blocked", "timeout"}) \
                or any(not isinstance(v, int) or isinstance(v, bool)
                       or not 0 <= v <= (10000 if k == "blocked"
                                         else MAX_CALLS)
                       for k, v in counts.items()) \
                or counts["admitted"] != calls \
                or counts["ok"] + counts["failed"] + counts["denied"] \
                + counts.get("timeout", 0) > counts["admitted"]:
            return None
        result["counts"] = dict(counts)
    if state == "COMPLETED":
        # finish() bars COMPLETED after any failed/denied/timed-out/
        # blocked call, in every version that wrote counts or these
        # event kinds; a record claiming both is corrupt or forged.
        # Other terminal states stay permissive: FAILED/CANCELLED
        # with successes and PARTIAL without are all reachable.
        # Pre-counts records are judged by their events alone, and
        # the four-key counts form simply has no blocked/timeout.
        counts = result.get("counts", {})
        if any(counts.get(key, 0) for key in
               ("failed", "denied", "timeout", "blocked")):
            return None
        if any(event["kind"] in ("result_failed", "result_denied",
                                 "result_timeout", "result_blocked",
                                 "result_withheld")
               for event in cleaned):
            return None
    return result


def valid_history(data):
    # clean_record(None) is None, so a bare equality check would let
    # [null] through and crash the panel; require a real record.
    return (isinstance(data, list) and len(data) <= MAX_RECORDS
            and all(isinstance(record, dict)
                    and clean_record(record) == record for record in data))


class TaskHistory:
    """Newest-first task records, capped, encrypted via JsonFile."""

    def __init__(self, directory):
        self.file = storage.JsonFile(
            Path(directory) / "tasks.json", [], valid_history)
        # Last append failure (invalid record / write error).  The
        # caller swallows the exception so the turn outcome stands,
        # but the loss must stay visible in the Tasks panel instead
        # of the record silently never appearing.
        self.append_error = ""

    @property
    def error(self):
        return self.file.error or self.append_error

    @property
    def records(self):
        return list(self.file.data)

    def append(self, record, started=None, ended=None):
        cleaned = clean_record(
            record,
            time.time() if started is None else started,
            time.time() if ended is None else ended)
        if cleaned is None:
            self.append_error = "tasks.json: invalid task record dropped"
            raise ValueError("Invalid task record")
        try:
            self.file.commit([cleaned, *self.file.data][:MAX_RECORDS])
        except (OSError, ValueError) as exc:
            self.append_error = f"tasks.json: {exc}"
            raise
        self.append_error = ""
        return cleaned

    def clear(self):
        self.file.commit([])
