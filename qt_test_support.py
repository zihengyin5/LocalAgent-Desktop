"""Only skip unavailable Qt runtimes. Application import failures must surface."""
import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch


def isolate_profile(case, main):
    temp = tempfile.TemporaryDirectory()
    case.addCleanup(temp.cleanup)
    profile = patch.object(main, "STORE", Path(temp.name) / "chat.json")
    profile.start()
    case.addCleanup(profile.stop)


def require_qt():
    try:
        from PySide6 import QtWidgets
    except (ImportError, OSError) as exc:
        raise unittest.SkipTest(f"Qt runtime unavailable: {exc}") from exc
