"""P0 stability regressions: save thread, pending memory queue,
knowledge legacy migration, DPAPI purpose binding, stream deadline."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import knowledge
import storage


class KnowledgeLegacyTests(unittest.TestCase):
    def test_legacy_empty_root_is_valid(self):
        self.assertTrue(knowledge.valid_index(
            {"root": "", "files": {}, "mtimes": {}, "limited": False}))

    def test_legacy_empty_root_with_files_is_invalid(self):
        self.assertFalse(knowledge.valid_index(
            {"root": "", "files": {"a.md": 1},
             "mtimes": {"a.md": 0}, "limited": False}))


class StoragePurposeTests(unittest.TestCase):
    def setUp(self):
        self._orig = storage._dpapi
        storage._dpapi = lambda d, protect: d[::-1]

    def tearDown(self):
        storage._dpapi = self._orig

    def test_envelope_bound_to_file_purpose(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "memory.json", Path(d) / "mcp.json"
            storage.write_json(a, {"k": "secret"}, encrypt=True)
            self.assertEqual(storage.read_json(a), {"k": "secret"})
            b.write_bytes(a.read_bytes())  # transplanted envelope
            with self.assertRaises(ValueError):
                storage.read_json(b)

    def test_write_limit_above_max_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                storage.write_json(Path(d) / "x.json", {},
                                   limit=storage.MAX_JSON + 1)

    def test_jsonfile_commit_deepcopy_failure_keeps_disk(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.json"
            f = storage.JsonFile(path, {}, lambda v: isinstance(v, dict))
            f.commit({"a": 1})
            before = path.read_bytes()
            with patch.object(storage.copy, "deepcopy",
                              side_effect=MemoryError):
                with self.assertRaises(MemoryError):
                    f.commit({"a": 2})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(f.data, {"a": 1})


if __name__ == "__main__":
    unittest.main()
