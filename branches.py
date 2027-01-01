"""Conversation branches: edit / regenerate without losing the old tail.

Model: state["branches"] is a list of branch points. Each point sits at
message index ``at`` (relative to its container) and holds variants of
the conversation tail starting there::

    {"at": int, "active": int,
     "variants": [{"messages": [...tail...], "branches": [points]}]}

The chat list itself always holds the active materialisation. Editing
or regenerating inside an active variant nests the new point inside
that variant, and creating a point before existing points captures
those points into the preserved old variant (shifted), so switching
any point restores exactly the tail that was there — including its
own nested branches. Generation appends to the chat list only; every
branch operation first syncs the active tails back into the variants,
so appended replies are captured before a switch.

Branches are auxiliary data: a malformed branches value on load is
dropped by the caller, never a reason to reject the whole history.
"""
import copy

MAX_DEPTH = 8
MAX_POINTS = 50
MAX_VARIANTS = 20
MAX_MESSAGES = 10000


class BranchError(ValueError):
    pass


def valid_message(message):
    if not isinstance(message, dict):
        return False
    if message.get("role") not in ("user", "assistant", "tool"):
        return False
    if not isinstance(message.get("content"), str):
        return False
    try:
        message["content"].encode("utf8")
    except UnicodeError:
        return False
    if any(type(message.get(key, False)) is not bool
           for key in ("attachment", "no_memory")):
        return False
    if "tool_name" in message and not (
            isinstance(message["tool_name"], str)
            and message["tool_name"].strip()
            and len(message["tool_name"]) <= 128):
        return False
    if "tool_calls" in message:
        calls = message["tool_calls"]
        if (message["role"] != "assistant" or not isinstance(calls, list)
                or len(calls) > 4
                or not all(isinstance(call, dict) for call in calls)):
            return False
    return True


def valid_branches(points, depth=0):
    """Structural validation only; positions are checked leniently so a
    chat shortened by a failed turn (last user message popped back to
    the draft) still loads with its branches intact."""
    if depth > MAX_DEPTH or not isinstance(points, list) \
            or len(points) > MAX_POINTS:
        return False
    previous = -1
    for point in points:
        if not isinstance(point, dict) \
                or not set(point) <= {"at", "active", "variants"}:
            return False
        at, active, variants = (point.get("at"), point.get("active"),
                                point.get("variants"))
        if type(at) is not int or at <= previous or at > MAX_MESSAGES:
            return False
        previous = at
        if not isinstance(variants, list) \
                or not 2 <= len(variants) <= MAX_VARIANTS:
            return False
        if type(active) is not int or not 0 <= active < len(variants):
            return False
        for variant in variants:
            if not isinstance(variant, dict) \
                    or not set(variant) <= {"messages", "branches"}:
                return False
            messages = variant.get("messages")
            if not isinstance(messages, list) \
                    or len(messages) > MAX_MESSAGES \
                    or not all(valid_message(m) for m in messages):
                return False
            nested = variant.get("branches", [])
            if not valid_branches(nested, depth + 1):
                return False
            # A nested point must sit inside its variant's tail; an
            # empty variant (fresh regenerate) has no nested points.
            if nested and (not messages
                           or nested[-1]["at"] >= len(messages)):
                return False
    return True


def sanitize(state):
    """Drop malformed branch data in place; return True when kept."""
    points = state.get("branches") if isinstance(state, dict) else None
    if points is None:
        return False
    if valid_branches(points):
        return True
    del state["branches"]
    return False


def _points(state):
    points = state.get("branches")
    if not isinstance(points, list):
        points = state["branches"] = []
    return points


def _sync(points, chat, offset, end):
    """Write the active tails from ``chat`` back into the variants.

    Sibling points own disjoint segments: a point's segment ends where
    the next sibling starts, or at the container end. Appended replies
    therefore land in the last active variant on the path."""
    ordered = sorted(points, key=lambda p: p["at"])
    for index, point in enumerate(ordered):
        start = offset + point["at"]
        stop = offset + ordered[index + 1]["at"] \
            if index + 1 < len(ordered) else end
        variant = point["variants"][point["active"]]
        segment = chat[start:stop]
        # A failed turn pops the last user message back to the draft,
        # truncating the chat to the branch start. Keep the preserved
        # variant then, so switching away and back restores it; a
        # retry appends at the same spot and the next sync captures it.
        if segment or not variant["messages"]:
            variant["messages"] = copy.deepcopy(segment)
        _sync(variant.setdefault("branches", []), chat, start, stop)


def sync(chat, state):
    points = state.get("branches")
    if points:
        _sync(points, chat, 0, len(chat))


def _container(points, chat, index, offset=0, end=None, path=()):
    """Deepest (points, offset, end, path) whose container owns index.

    Descends into a point's active variant when index lies strictly
    inside its segment; index == a point's start stays in that level
    so re-editing the same message appends a variant to the same
    point instead of nesting a duplicate."""
    if end is None:
        end = len(chat)
    ordered = sorted(enumerate(points), key=lambda pair: pair[1]["at"])
    for position, (slot, point) in enumerate(ordered):
        start = offset + point["at"]
        stop = offset + ordered[position + 1][1]["at"] \
            if position + 1 < len(ordered) else end
        if start < index < stop or (start < index == stop == len(chat)
                                    and index > start):
            variant = point["variants"][point["active"]]
            return _container(variant.setdefault("branches", []), chat,
                              index, start, stop, path + (slot,))
    return points, offset, end, path


def _fork(chat, state, index, new_tail):
    """Create/extend the branch point at index; activate new_tail.

    The candidate tree is validated before committing: creating a
    point deeper than MAX_DEPTH (or past any structural cap) is
    refused and rolled back here, instead of being saved happily and
    then silently dropped by load-time validation on next start."""
    if not 0 <= index < len(chat):
        raise BranchError("No such message")
    chat_before = copy.deepcopy(chat)
    state_before = copy.deepcopy(state)
    try:
        return _fork_inner(chat, state, index, new_tail)
    except BranchError:
        chat[:] = chat_before
        state.clear()
        state.update(state_before)
        raise


def _fork_inner(chat, state, index, new_tail):
    sync(chat, state)
    points, offset, _end, _path = _container(_points(state), chat, index)
    relative = index - offset
    for point in points:
        if point["at"] == relative:
            if len(point["variants"]) >= MAX_VARIANTS:
                raise BranchError("Too many versions of this message")
            point["variants"].append(
                {"messages": copy.deepcopy(new_tail), "branches": []})
            point["active"] = len(point["variants"]) - 1
            chat[index:] = copy.deepcopy(new_tail)
            if not valid_branches(state.get("branches", [])):
                raise BranchError("Branch limit reached")
            return point
    if len(points) >= MAX_POINTS:
        raise BranchError("Too many branch points")
    # Existing points at/after index belong to the preserved tail:
    # capture them into the old variant, shifted to its coordinates.
    captured = []
    kept = []
    for point in points:
        if point["at"] >= relative:
            moved = copy.deepcopy(point)
            moved["at"] -= relative
            captured.append(moved)
        else:
            kept.append(point)
    point = {"at": relative, "active": 1, "variants": [
        {"messages": copy.deepcopy(chat[index:]), "branches": captured},
        {"messages": copy.deepcopy(new_tail), "branches": []},
    ]}
    kept.append(point)
    kept.sort(key=lambda p: p["at"])
    points[:] = kept
    chat[index:] = copy.deepcopy(new_tail)
    if not valid_branches(state.get("branches", [])):
        raise BranchError("Branch limit reached")
    return point


def edit_user(chat, state, index, text):
    """Replace a user message with edited text on a new branch.

    The old tail (message + everything after it) stays switchable.
    Attachment / no-memory flags carry over: editing the text does
    not change where it came from."""
    if not 0 <= index < len(chat) or chat[index].get("role") != "user":
        raise BranchError("Only a user message can be edited")
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise BranchError("Message is empty")
    message = {"role": "user", "content": text}
    for flag in ("attachment", "no_memory"):
        if chat[index].get(flag):
            message[flag] = True
    return _fork(chat, state, index, [message])


def regenerate(chat, state, index):
    """Truncate at an assistant message on a new branch.

    The old answer (and any later turns) stays switchable; the new
    variant starts empty and generation appends the fresh answer."""
    if not 0 <= index < len(chat) \
            or chat[index].get("role") != "assistant":
        raise BranchError("Only an assistant message can be regenerated")
    if not any(m.get("role") == "user" for m in chat[:index]):
        raise BranchError("Nothing to regenerate from")
    return _fork(chat, state, index, [])


def points_info(state):
    """Active-path branch points: [{at, active, count, path}] by at.

    ``path`` is the tuple of list slots from the top level down, the
    stable handle switch() accepts. No sync: positions and counts do
    not depend on tail lengths."""
    found = []

    def walk(points, offset, path):
        for slot, point in enumerate(points):
            at = offset + point["at"]
            found.append({"at": at, "active": point["active"],
                          "count": len(point["variants"]),
                          "path": path + (slot,)})
            variant = point["variants"][point["active"]]
            walk(variant.get("branches", []), at, path + (slot,))

    walk(state.get("branches") or [], 0, ())
    return sorted(found, key=lambda info: (info["at"], len(info["path"])))


def _locate(chat, state, path):
    """(point, absolute_at, segment_end) for a points_info path."""
    points = state.get("branches") or []
    offset, end, point = 0, len(chat), None
    for depth, slot in enumerate(path):
        if not isinstance(slot, int) or not 0 <= slot < len(points):
            raise BranchError("No such branch")
        point = points[slot]
        start = offset + point["at"]
        later = [offset + p["at"] for p in points if p["at"] > point["at"]]
        end = min(later) if later else end
        if depth == len(path) - 1:
            return point, start, end
        variant = point["variants"][point["active"]]
        points = variant.get("branches", [])
        offset = start
    raise BranchError("No such branch")


def _materialize(variant):
    """A variant's tail with its nested active branches applied."""
    points = variant.get("branches", [])
    messages = variant["messages"]
    if not points:
        return copy.deepcopy(messages)
    out = []
    cursor = 0
    for point in sorted(points, key=lambda p: p["at"]):
        out.extend(copy.deepcopy(messages[cursor:point["at"]]))
        chosen = point["variants"][point["active"]]
        out.extend(_materialize(chosen))
        cursor = point["at"] + len(
            point["variants"][point["active"]]["messages"])
    out.extend(copy.deepcopy(messages[cursor:]))
    return out


def switch(chat, state, path, delta=None, index=None):
    """Activate another variant of one branch point, in place.

    Exactly one of delta (relative, wraps) or index (absolute) picks
    the variant. The current tail is synced first, so replies added
    since the fork are kept in the variant being left. A sync that
    would push the tree past its structural caps is rolled back
    instead of saved into a state load-time validation would drop."""
    chat_before = copy.deepcopy(chat)
    state_before = copy.deepcopy(state)
    try:
        return _switch_inner(chat, state, path, delta, index)
    except BranchError:
        chat[:] = chat_before
        state.clear()
        state.update(state_before)
        raise


def _switch_inner(chat, state, path, delta, index):
    sync(chat, state)
    point, start, end = _locate(chat, state, path)
    count = len(point["variants"])
    if index is not None:
        target = index
    elif delta is not None:
        target = (point["active"] + delta) % count
    else:
        raise BranchError("No variant chosen")
    if type(target) is not int or not 0 <= target < count:
        raise BranchError("No such version")
    point["active"] = target
    chat[start:end] = _materialize(point["variants"][target])
    if not valid_branches(state.get("branches", [])):
        raise BranchError("Branch limit reached")
    return target


def variant_texts(state):
    """Every preserved variant's message texts (for search)."""
    texts = []

    def walk(points):
        for point in points:
            for variant in point["variants"]:
                texts.extend(m["content"] for m in variant["messages"])
                walk(variant.get("branches", []))

    walk(state.get("branches") or [])
    return texts


def sanitize_tool_calls(state, convert):
    """Rewrite preserved tool_calls through the caller's converter
    (core passes tools.history_call(parse_call(...)) so unreviewed
    metadata is dropped exactly like the active history). Returns
    False when a preserved call cannot be parsed."""
    def walk(points):
        for point in points:
            for variant in point["variants"]:
                for message in variant["messages"]:
                    if "tool_calls" in message:
                        message["tool_calls"] = [
                            convert(call) for call in message["tool_calls"]]
                walk(variant.get("branches", []))

    try:
        walk(state.get("branches") or [])
    except (ValueError, TypeError, RecursionError):
        return False
    return True
