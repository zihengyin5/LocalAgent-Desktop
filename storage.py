"""Shared, standard-library-only JSON persistence for the local profile."""
import json
import os
import tempfile
from pathlib import Path

PROFILE = Path.home() / ".localagent-desktop"


def write_json(path, data):
    """Publish the new file only after the complete document was written."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf8", delete=False
    )
    tmp = Path(handle.name)
    try:
        with handle:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def valid_text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    try:
        value.encode("utf8")
    except UnicodeError:
        return False
    return True


class JsonFile:
    """Unreadable or malformed files stay untouched until repaired and reopened."""

    def __init__(self, path, default, validate):
        self.path = Path(path)
        self.data = default
        self.error = ""
        try:
            if self.path.stat().st_size > 32 * 1024 * 1024:
                raise ValueError("File too large")
            data = json.loads(self.path.read_text(encoding="utf8"))
            if not validate(data):
                raise ValueError("Invalid data")
            self.data = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError) as exc:
            self.error = f"{self.path.name}: {exc}"

    def commit(self, data):
        if self.error:
            raise ValueError(self.error)
        write_json(self.path, data)
        self.data = data
