"""Best-effort filters for common secrets, never a substitute for user review."""
import re
import unicodedata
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
