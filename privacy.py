"""Best-effort filters for common secrets, never a substitute for user review."""
import re
from urllib.parse import unquote_plus

# Strong keywords name a credential by themselves, so a following value is
# enough ("password hunter2"). Weak keywords are ordinary words too
# ("token economy", "secret recipe", "authorization required"), so they
# only count with an explicit assignment or, for bearer, a following value.
SECRET = re.compile(
    r"""(?ix)
    (?:password|passwd|api[_\s-]?key|access[_\s-]?token|refresh[_\s-]?token|
       client[_-]?secret|session[_-]?id|private[_-]?key|
       密码|密碼|パスワード|x-amz-signature|x-goog-signature)
       ["']?\s*(?::|=|\bis\b|\s+|是|は)
    |(?:secret|token|authorization)["']?\s*(?::|=|\bis\b|是|は)
    |bearer\s+\S
    |(?:set-)?cookie["']?\s*[:=]
    |-----BEGIN\ [^-\n]*PRIVATE\ KEY|(?:sk-|gh[pousr]_|github_pat_)[\w-]{12,}
    |(?:AKIA|ASIA)[A-Z0-9]{16}\b|xox[baprs]-[\w-]{10,}
    |https?://[^/\s@]+:[^/\s@]+@
    """
)


def sensitive(value):
    return bool(SECRET.search(value) or SECRET.search(unquote_plus(value)))
