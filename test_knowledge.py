import json
from pathlib import Path
import tempfile
import os, unittest
if os.name=='nt': raise unittest.SkipTest('bisect windows CI')
from unittest.mock import patch

import knowledge


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.folder = self.path / "chosen"
        self.folder.mkdir()
        self.index = knowledge.KnowledgeIndex(self.path)

    def test_index_search_reload_rebuild_and_snippet(self):
        for ext in ("txt", "MD", "py", "csv", "json"):
            (self.folder / ("file." + ext)).write_text("a"*500 + " Sample 日本語", encoding="utf8")
        (self.folder / "plain.txt").write_text("Sample")
        self.index.rebuild(self.folder)
        self.assertNotIn("Sample", (self.path / "knowledge.json").read_text())
        reopened = knowledge.KnowledgeIndex(self.path)
        results = reopened.search("SAMPLE 日本語")
        self.assertEqual(len(results), 6)
        self.assertEqual(results[-1], ("plain.txt", "Sample"))
        self.assertIn("日本語", results[0][1])
        self.assertLessEqual(len(results[0][1]), 320)
        (self.folder / "plain.txt").unlink()
        (self.folder / "new.md").write_text("more")
        self.assertEqual(reopened.search("more"), [])
        reopened.rebuild()
        self.assertEqual(reopened.search("more"), [("new.md", "more")])
        self.assertEqual(len(reopened.search("Sample")), 5)
        self.assertEqual(reopened.search(" "), [])

    def test_skip_hidden_binary_oversized_and_unsupported(self):
        (self.folder / ".hidden").mkdir()
        for name in (".hidden/a.py", ".sample.md", "bad.exe", "bad.log"):
            (self.folder / name).write_text("Sample")
        for i, data in enumerate((b"\0", b"\xff", b"x"*knowledge.MAX_FILE)):
            (self.folder / f"test{i}.txt").write_bytes(b"Sample" + data)
        self.index.rebuild(self.folder)
        self.assertEqual(self.index.file.data["files"], {})
        self.assertFalse(self.index.search("Sample"))

    def test_symlink_escape_and_replacement_after_indexing(self):
        outside = self.path / "private"
        outside.mkdir()
        sub = self.folder / "sub"
        sub.mkdir()
        (outside / "same.txt").write_text("secret")
        (sub / "same.txt").write_text("public")
        try:
            (self.folder / "alias.md").symlink_to(outside / "same.txt")
            (self.folder / "link").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.index.rebuild(self.folder)
        self.assertEqual(len(self.index.file.data["files"]), 1)
        (sub / "same.txt").unlink()
        sub.rmdir()
        sub.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.index.search("secret"), [])

    def test_invalid_manifest_never_becomes_an_access_path(self):
        for path in ("../x.txt", str(self.path / "x.txt"), ".hidden/x.txt"):
            metadata = dict(root=str(self.folder), files={path: 3}, limited=False)
            (self.path / "knowledge.json").write_text(json.dumps(metadata))
            index = knowledge.KnowledgeIndex(self.path)
            self.assertTrue(index.file.error)
            self.assertEqual(index.search("abc"), [])

    def test_limits_and_cancel_preserve_previous_index(self):
        for i in range(4):
            (self.folder / f"n{i}.txt").write_text("abc")
        with patch.object(knowledge, "MAX_BYTES", 6):
            self.index.rebuild(self.folder)
        self.assertTrue(self.index.file.data["limited"])
        self.assertEqual(len(self.index.search("abc")), 2)
        self.index.rebuild(cancelled=lambda: True)
        self.assertEqual(len(self.index.search("abc")), 2)
        with patch.object(knowledge, "MAX_FILES", 1):
            self.index.rebuild()
        self.assertEqual(len(self.index.search("abc")), 1)
