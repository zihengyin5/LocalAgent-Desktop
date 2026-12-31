"""Best-effort filters for common secrets, never a substitute for user review."""
import re
from urllib.parse import unquote_plus

SECRET = re.compile(
    r"""(?ix)
    (?:password|passwd|api[_\s-]?key|secret|access[_\s-]?token|refresh[_\s-]?token|
       token|bearer|authorization|密码|パスワード|x-amz-signature)
       ["']?\s*(?::|=|\bis\b|\s+|是|は)
    |-----BEGIN\ [^-\n]*PRIVATE\ KEY|(?:sk-|gh[pousr]_|github_pat_)[\w-]{12,}
    |https?://[^/\s@]+:[^/\s@]+@
    """
)


def sensitive(value):
    return bool(SECRET.search(value) or SECRET.search(unquote_plus(value)))
