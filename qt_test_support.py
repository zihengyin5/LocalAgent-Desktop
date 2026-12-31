"""Only skip unavailable Qt runtimes. Application import failures must surface."""
import unittest


def require_qt():
    try:
        from PySide6 import QtWidgets
    except (ImportError, OSError) as exc:
        raise unittest.SkipTest(f"Qt runtime unavailable: {exc}") from exc
