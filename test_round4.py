import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock
import core, design, storage

class LegacyChatMigrationTests(unittest.TestCase):
    def test_plaintext_chat_migrates_on_first_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "chat.json"
            path.write_text(json.dumps(
                {"chats": [[{"role": "user", "content": "secret-482"}]]}),
                encoding="utf8")
            with mock.patch.object(storage, "_WINDOWS", True), \
                 mock.patch.object(storage, "_dpapi",
                                   side_effect=lambda data, protect:
                                   data[::-1] if protect else data[::-1]):
                chats = core.load(path)
                raw = path.read_text(encoding="utf8")
                self.assertNotIn("secret-482", raw)
                self.assertIn(storage._ENVELOPE_V2, raw)
                self.assertEqual(core.load(path), chats)
    def test_migration_failure_keeps_original_and_surfaces(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "chat.json"
            original = json.dumps({"chats": [[{"role": "user",
                                                "content": "x"}]]})
            path.write_text(original, encoding="utf8")
            with mock.patch.object(core, "write_json",
                                   side_effect=OSError("disk full")):
                chats = core.load(path)
            self.assertEqual(chats[0][0]["content"], "x")
            self.assertEqual(path.read_text(encoding="utf8"), original)
            self.assertTrue(any("chat.json" in m
                                for m in storage.migration_errors()))
            storage.note_migration(path, "")

class SavedThemeTests(unittest.TestCase):
    def test_encrypted_settings_theme_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            profile = home / ".localagent-desktop"
            profile.mkdir()
            with mock.patch.object(storage, "_dpapi",
                                   side_effect=lambda data, protect:
                                   data[::-1]):
                storage.write_json(profile / "settings.json",
                                   {"theme": "dark"}, encrypt=True)
                with mock.patch.object(design.Path, "home",
                                       return_value=home):
                    self.assertEqual(design._saved_theme(), "dark")

if __name__ == "__main__":
    unittest.main()
