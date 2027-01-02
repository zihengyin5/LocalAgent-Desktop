"""Onedir packaging + license bundle regressions (LGPL replaceability)."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import build


class BuildLicenseTests(unittest.TestCase):
    def test_build_is_onedir_not_onefile(self):
        source = Path("build.py").read_text(encoding="utf8")
        self.assertIn('"--onedir"', source)
        self.assertNotIn('"--onefile"', source)

    def test_collect_licenses_includes_lgpl_gpl_texts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # One fake distribution per call is enough to prove the
            # repository LGPL/GPL texts are always copied first.
            dist = Mock()
            entry = "pkg-1.0.dist-info/licenses/LICENSE"
            license_file = root / entry
            license_file.parent.mkdir(parents=True, exist_ok=True)
            license_file.write_text("license", encoding="utf8")
            dist.files = [entry]
            dist.locate_file.side_effect = lambda e: root / e
            with patch.object(build.metadata, "distribution",
                              return_value=dist):
                copied = build.collect_licenses(root / "out")
            self.assertIn("LGPL-3.0.txt", copied)
            self.assertIn("GPL-3.0.txt", copied)
            self.assertTrue((root / "out" / "LGPL-3.0.txt").is_file())

    def test_package_onedir_places_notices_beside_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "dist" / "LocalAgent"
            (bundle / "_internal").mkdir(parents=True)
            (bundle / "LocalAgent.exe").write_bytes(b"MZ")
            (bundle / "_internal" / "Qt6Core.dll").write_bytes(b"qt")
            licenses = root / "build" / "licenses"
            licenses.mkdir(parents=True)
            (licenses / "LGPL-3.0.txt").write_text("lgpl")
            (licenses / "GPL-3.0.txt").write_text("gpl")
            # package_onedir reads repo-relative LICENSE/notices and
            # build/licenses, so run it inside the temp tree.
            import os
            old = os.getcwd()
            try:
                os.chdir(root)
                (root / "LICENSE").write_text("mit")
                (root / "THIRD_PARTY_NOTICES.md").write_text("notices")
                archive = build.package_onedir(bundle).resolve()
            finally:
                os.chdir(old)
            names = set(zipfile.ZipFile(archive).namelist())
            self.assertIn("LocalAgent/LocalAgent.exe", names)
            self.assertIn("LocalAgent/_internal/Qt6Core.dll", names)
            self.assertIn("LocalAgent/licenses/LGPL-3.0.txt", names)
            self.assertIn("LocalAgent/THIRD_PARTY_NOTICES.md", names)


if __name__ == "__main__":
    unittest.main()
