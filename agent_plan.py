"""Structured agent plans: strict parsing and honest progress tracking.

Pure logic, no Qt and no I/O. A plan is advisory only: it never grants
permission, never executes anything and never marks a step done by
itself. Progress advances only when the host reports a real tool call
beginning/finishing, so the UI cannot present a fabricated plan as
executed work. An invalid model plan degrades to direct execution and
the caller records the reason category (never the plan text).
"""
import json
import re

MAX_STEPS = 8
MAX_TITLE = 120
MAX_PLAN_CHARS = 8000
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
# Reason categories are safe to persist in the task timeline.
REASONS = ("empty", "not_json", "bad_shape", "too_many_steps",
           "bad_title", "unknown_tool", "unavailable", "no_tools")


class PlanError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason if reason in REASONS else "bad_shape"


def plan_prompt(tools):
    """Instruction for the planning call; tool names come from the registry."""
    names = ", ".join(sorted(tools)) or "(none)"
    return (
        "Plan how to answer the user request using only these tools: "
        + names + ". Reply with ONLY a JSON object, no prose, shaped "
        '{"steps":[{"title":"short step","tool":"tool_name_or_null"}]}. '
        f"Use 1 to {MAX_STEPS} steps. Set tool to null for a step that "
        "needs no tool. Do not invent tool names. Do not execute anything."
    )


def parse_plan(text, allowed_tools):
    """Strictly validate a model plan. Returns [{title, tool}, ...].

    Raises PlanError with a persistable reason category on any defect:
    oversized/non-JSON output, wrong shape, too many steps, an empty or
    unprintable title, or a tool outside the offered registry.
    """
    if not isinstance(text, str) or not text.strip():
        raise PlanError("empty")
    if len(text) > MAX_PLAN_CHARS:
        raise PlanError("bad_shape")
    body = text.strip()
    if body.startswith("```"):
        lines = body.splitlines()
        if len(lines) < 3 or lines[-1].strip() != "```":
            raise PlanError("not_json")
        body = "\n".join(lines[1:-1]).strip()
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise PlanError("not_json")
    if not isinstance(data, dict) or set(data) != {"steps"}:
        raise PlanError("bad_shape")
    steps = data["steps"]
    if not isinstance(steps, list) or not steps:
        raise PlanError("bad_shape")
    if len(steps) > MAX_STEPS:
        raise PlanError("too_many_steps")
    allowed = set(allowed_tools)
    parsed = []
    for step in steps:
        if not isinstance(step, dict) or not set(step) <= {"title", "tool"} \
                or "title" not in step:
            raise PlanError("bad_shape")
        title = step["title"]
        if not isinstance(title, str) or not title.strip() \
                or len(title.strip()) > MAX_TITLE \
                or not title.strip().isprintable():
            raise PlanError("bad_title")
        tool = step.get("tool")
        if tool is not None and (not isinstance(tool, str)
                                 or not _TOOL_NAME.match(tool)
                                 or tool not in allowed):
            raise PlanError("unknown_tool")
        parsed.append({"title": title.strip(), "tool": tool})
    return parsed


class PlanTracker:
    """Live progress for one turn's plan; titles stay in memory only."""

    def __init__(self, steps, chat_id=None):
        self.steps = [dict(step, state="pending") for step in steps]
        self.chat_id = chat_id

    @property
    def total(self):
        return len(self.steps)

    @property
    def done(self):
        return sum(step["state"] == "done" for step in self.steps)

    @property
    def active(self):
        for index, step in enumerate(self.steps):
            if step["state"] == "active":
                return index
        return None

    def begin(self, tool):
        """Mark the first pending step for this tool active; return index."""
        for index, step in enumerate(self.steps):
            if step["state"] == "pending" and step["tool"] == tool:
                step["state"] = "active"
                return index
        return None

    def complete(self, tool, ok):
        """Finish the active step for this tool from the real result.

        A denied/failed call returns its step to pending: the plan must
        not claim progress that did not happen.
        """
        for index, step in enumerate(self.steps):
            if step["state"] == "active" and step["tool"] == tool:
                step["state"] = "done" if ok else "pending"
                return index
        return None

    def abandon(self):
        """Return active steps to pending (cancelled/interrupted run):
        a step that never finished must not stay 'in progress'."""
        for step in self.steps:
            if step["state"] == "active":
                step["state"] = "pending"

    def progress(self):
        """(done, total, current_title_or_empty) for status display."""
        index = self.active
        if index is None:
            index = next((i for i, s in enumerate(self.steps)
                          if s["state"] == "pending"), None)
        title = self.steps[index]["title"] if index is not None else ""
        return self.done, self.total, title

    def event_detail(self):
        """Timeline-safe detail: counts only, never titles."""
        return f"{self.done}of{self.total}"
