"""Model-center pure logic: onboarding state, routing suggestions,
two-model comparison assembly. No Qt, no network, no model switching.

Routing here only ever *suggests*: suggest_route() returns a candidate
plus a reason code, and the caller must ask the user before changing
the manually selected model. Candidates come only from models the
caller verified as installed locally, so a suggestion can never send
data to a cloud model or an uninstalled tag.
"""
import re

# Task-type keyword hints (EN/中文/日本語). Deliberately conservative:
# a false "code" label would nag the user with a switch prompt.
_CODE = re.compile(
    r"```|\b(?:code|function|class|bug|debug|python|javascript|typescript|"
    r"java|rust|golang|sql|regex|compile|stack trace)\b"
    r"|代码|程式|程序|函数|报错|调试|コード|関数|バグ|デバッグ", re.I)
_VISION = re.compile(
    r"\b(?:image|photo|picture|screenshot|vision)\b"
    r"|图片|图像|照片|截图|看图|画像|写真|スクリーンショット", re.I)
_REASONING = re.compile(
    r"\b(?:prove|proof|reasoning|logic puzzle|math problem|calculate step)\b"
    r"|证明|推理|数学题|逻辑题|証明|推論|数学の問題", re.I)

LONG_CHARS = 2000
SHORT_CHARS = 200
COMPARE_TEXT_LIMIT = 20000


def onboarding_state(connected, has_models):
    """First-run guidance state from verified signals only.

    ``connected``/``has_models`` are True/False/None (unknown yet).
    Unknown never reads as ready: the UI must not pretend Ollama is
    connected or a model exists before the probe/refresh lands.
    """
    if connected is None:
        return "checking"
    if not connected:
        return "offline"
    if has_models is None:
        return "checking"
    if not has_models:
        return "no_model"
    return "ready"


def classify_task(text):
    """'code' / 'vision' / 'reasoning' / 'general' from keywords."""
    if not isinstance(text, str) or not text.strip():
        return "general"
    if _VISION.search(text):
        return "vision"
    if _CODE.search(text):
        return "code"
    if _REASONING.search(text):
        return "reasoning"
    return "general"


def _key(name):
    tag = name.strip().casefold() if isinstance(name, str) else ""
    return tag if ":" in tag.rsplit("/", 1)[-1] else tag + ":latest"


def _capable(entry, task):
    _tag, _size, _need, category, caps = entry
    if task == "vision":
        return "vision" in caps
    if task == "code":
        return "code" in caps or category == "code"
    if task == "reasoning":
        return "reasoning" in caps or category == "reasoning"
    return "tools" in caps or category == "general"


def suggest_route(text, current, installed, catalog, budget_gib):
    """A switch *suggestion* dict {model, reason, task} or None.

    ``installed`` is the verified local model list, ``catalog`` the
    (tag, size, need, category, caps) tuples, ``budget_gib`` the
    hardware memory budget. Only installed, catalog-known, non-
    embedding models that fit the budget are candidates. The current
    manual selection is returned as-is (None) whenever it already
    suits the task; an unknown/custom current model is only second-
    guessed for a specific task type it cannot be verified for.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    if not isinstance(budget_gib, (int, float)) or budget_gib <= 0:
        return None
    installed_keys = {_key(name) for name in installed or []
                      if isinstance(name, str) and name.strip()}
    entries = {entry[0]: entry for entry in catalog
               if entry[3] != "embedding"
               and _key(entry[0]) in installed_keys
               and entry[2] <= budget_gib}
    if not entries:
        return None
    current_key = _key(current)
    current_entry = next(
        (entry for entry in catalog if _key(entry[0]) == current_key), None)
    task = classify_task(text)

    def pick(pool, largest=False):
        pool = [entry for entry in pool if _key(entry[0]) != current_key]
        if not pool:
            return None
        pool.sort(key=lambda entry: entry[2], reverse=largest)
        return pool[0][0]

    # Current model cannot fit this machine: suggest one that can.
    if current_entry is not None and current_entry[2] > budget_gib:
        model = pick([entry for entry in entries.values()
                      if _capable(entry, task)]) or pick(entries.values())
        return {"model": model, "reason": "fit", "task": task} if model else None
    # Specific task the current model is not known to handle.
    if task != "general" and (
            current_entry is None or not _capable(current_entry, task)):
        model = pick([entry for entry in entries.values()
                      if _capable(entry, task)], largest=True)
        return {"model": model, "reason": task, "task": task} if model else None
    if current_entry is None:
        return None
    # Long prompt on a tiny model, or a one-liner on a huge model.
    if len(text) >= LONG_CHARS and current_entry[2] < 3.0:
        model = pick([entry for entry in entries.values()
                      if entry[2] > current_entry[2]], largest=True)
        return {"model": model, "reason": "long", "task": task} if model else None
    if len(text) <= SHORT_CHARS and current_entry[2] >= 12.0:
        model = pick([entry for entry in entries.values()
                      if entry[2] < current_entry[2]])
        return {"model": model, "reason": "short", "task": task} if model else None
    return None


def validate_compare(models, installed):
    """Exactly two distinct verified-installed models, or ValueError.

    Returns the pair in the caller's spelling. Comparison runs each
    model by name through the local client; it never changes the
    manually selected chat model.
    """
    if not isinstance(models, (list, tuple)) or len(models) != 2:
        raise ValueError("choose two models")
    installed_keys = {_key(name) for name in installed or []
                      if isinstance(name, str) and name.strip()}
    pair = []
    for name in models:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("choose two models")
        if _key(name) not in installed_keys:
            raise ValueError("model not installed: " + name.strip())
        pair.append(name.strip())
    if _key(pair[0]) == _key(pair[1]):
        raise ValueError("choose two different models")
    return tuple(pair)


def compare_rows(results):
    """Normalise sequential comparison outcomes for side-by-side UI.

    Each result is a dict with model/status and optional text, error
    and elapsed seconds. Unknown statuses degrade to 'error', text is
    capped, and a cancelled run keeps whatever finished before it —
    nothing is invented for a model that never answered.
    """
    rows = []
    for result in results or []:
        if not isinstance(result, dict):
            continue
        status = result.get("status")
        if status not in ("ok", "error", "cancelled", "skipped"):
            status = "error"
        text = result.get("text") if status == "ok" else ""
        if not isinstance(text, str):
            text = ""
        error = result.get("error") if status == "error" else ""
        if not isinstance(error, str):
            error = ""
        elapsed = result.get("elapsed")
        if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) \
                or elapsed < 0:
            elapsed = None
        rows.append({
            "model": str(result.get("model") or ""),
            "status": status,
            "text": text[:COMPARE_TEXT_LIMIT],
            "error": error[:400],
            "elapsed": round(elapsed, 1) if elapsed is not None else None,
            "chars": len(text),
        })
    return rows
