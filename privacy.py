"""Best-effort filters for common secrets, never a substitute for user review.

Also hosts the privacy-centre inventory: file names, sizes, counts and
switch states only. It stats profile files but never opens them, so no
chat, memory or credential content can leak into the aggregate."""
import os
import re
import stat
import unicodedata
from pathlib import Path
from urllib.parse import unquote_plus

# Strong keywords name a credential by themselves, so a following value is
# enough ("password hunter2"). Weak keywords are ordinary words too
# ("token economy", "secret recipe", "authorization required"), so they
# only count with an explicit assignment or, for bearer, a following value.
SECRET = re.compile(
    r"""(?ix)
    (?:password|passwd|api[_\s-]?key|access[_\s-]?token|refresh[_\s-]?token|
       client[_-]?secret|session[_-]?id|private[_-]?key|
       密码|密碼|パスワード|密钥|密鑰|令牌|私钥|私鑰|口令|
       x-amz-signature|x-goog-signature)
       ["']?\s*(?::|=|\bis\b|\s+|是|は)
    |(?:secret|token|authorization)["']?\s*(?::|=|\bis\b|是|は)
    |bearer\s+\S|authorization["']?\s*[:=]?\s*basic\s+\S
    |(?:set-)?cookie["']?\s*[:=]
    |-----BEGIN\ [^-\n]*PRIVATE\ KEY
    |(?:sk-|gh[pousr]_|github_pat_|glpat-|npm_|pypi-|xai-|gsk_)[\w-]{12,}
    |AIza[\w-]{35}
    |eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}
    |(?:AKIA|ASIA)[A-Z0-9]{16}\b|xox[baprs]-[\w-]{10,}
    |hooks\.slack\.com/services/[\w/]+
    |https?://[^/\s@]+:[^/\s@]+@
    """
)

# Zero-width / bidi format characters can split a keyword past the regex
# ("pass\u200bword") or visually reorder approval text (Trojan Source).
_FORMAT = dict.fromkeys(
    [0x00AD, 0x061C, 0x180E, 0xFEFF] + list(range(0x200B, 0x2010))
    + list(range(0x202A, 0x202F)) + list(range(0x2060, 0x2065)))


def _normalized(value):
    # NFKC folds full-width lookalikes (ｐａｓｓｗｏｒｄ) to ASCII.
    return unicodedata.normalize("NFKC", value).translate(_FORMAT)


def sensitive(value):
    if not isinstance(value, str):
        return False
    text = _normalized(value)
    # Bounded repeated decoding catches double-encoded credentials
    # ("%2520password%253D...") without unbounded work on hostile input.
    for _ in range(3):
        if SECRET.search(text):
            return True
        decoded = _normalized(unquote_plus(text))
        if decoded == text:
            break
        text = decoded
    return bool(SECRET.search(text))


def visible(text):
    """Approval-dialog text with control/format chars shown as escapes.

    JSON encoding alone leaves bidi overrides and zero-width characters
    intact, so a crafted argument could visually reorder or hide parts
    of what the user is approving.
    """
    return "".join(
        "\\u%04x" % ord(c)
        if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") and c not in "\n\t"
        else c
        for c in text)


# Every file the app keeps in the local profile directory. The privacy
# centre lists exactly these; unknown files are not probed or shown.
PROFILE_FILES = (
    "chat.json", "memory.json", "settings.json", "embeddings.json",
    "knowledge.json", "skills.json", "mcp.json", "desktop-log.json",
    "tasks.json", "update.json", "setup.json", "app.lock",
)


def _clean_counts(values):
    result = {}
    for key, value in (values or {}).items():
        if (isinstance(key, str) and 0 < len(key) <= 64
                and type(value) is int and value >= 0):
            result[key] = value
    return result


def _clean_switches(values):
    return {key: value for key, value in (values or {}).items()
            if isinstance(key, str) and 0 < len(key) <= 64
            and type(value) is bool}


def inventory(directory, counts=None, switches=None):
    """Aggregate local-storage facts without reading any file content.

    Returns {"files": [{"name", "size"}], "total_bytes", "counts",
    "switches"} where size is None for a missing file or anything that
    is not a plain regular file (links are never followed). Counts and
    switches are sanitised to plain ints/bools, so callers cannot smuggle
    text content into the report through them."""
    directory = Path(directory)
    files = []
    total = 0
    for name in PROFILE_FILES:
        size = None
        try:
            info = os.lstat(directory / name)
        except OSError:
            info = None
        if info is not None and stat.S_ISREG(info.st_mode):
            size = info.st_size
            total += size
        files.append({"name": name, "size": size})
    return {"files": files, "total_bytes": total,
            "counts": _clean_counts(counts),
            "switches": _clean_switches(switches)}


def format_bytes(size):
    """Human size for the privacy centre; None (missing) stays explicit."""
    if size is None:
        return "—"
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
