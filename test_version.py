"""Check release metadata without starting PyInstaller or the application."""
from pathlib import Path
import tempfile
import unittest

import build
from version import __version__
import web


class VersionTests(unittest.TestCase):
    def test_windows_resource_and_user_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            resource = Path(build.windows_version_file(Path(tmp))).read_text(encoding="utf8")
        numeric = tuple(map(int, __version__.split("."))) + (0,)
        self.assertIn(f"filevers={numeric}", resource)
        self.assertIn(f"prodvers={numeric}", resource)
        for key in ("FileVersion", "ProductVersion"):
            self.assertIn(f"StringStruct('{key}', '{__version__}')", resource)
        self.assertIn(f"LocalAgentDesktop/{__version__} ", web.USER_AGENT)
