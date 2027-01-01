import json
import tempfile
import unittest
from pathlib import Path

import core
import memory
import privacy


class PrivacyInventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_inventory_sizes_without_content(self):
        secret = "chat-body-secret-12345"
        (self.dir / "chat.json").write_text(secret, encoding="utf-8")
        (self.dir / "memory.json").write_text("x" * 10, encoding="utf-8")
        (self.dir / "unknown.json").write_text(secret, encoding="utf-8")
        report = privacy.inventory(
            self.dir,
            counts={"chats": 3, "memories": 2},
            switches={"web": True, "mcp": False})
        self.assertNotIn(secret, repr(report))
        self.assertNotIn("unknown.json", repr(report))
        sizes = {f["name"]: f["size"] for f in report["files"]}
        self.assertEqual(sizes["chat.json"], len(secret))
        self.assertEqual(sizes["memory.json"], 10)
        self.assertIsNone(sizes["tasks.json"])
        self.assertEqual(report["total_bytes"], len(secret) + 10)
        self.assertEqual(report["counts"], {"chats": 3, "memories": 2})
        self.assertEqual(report["switches"], {"web": True, "mcp": False})
        self.assertEqual([f["name"] for f in report["files"]],
                         list(privacy.PROFILE_FILES))

    def test_inventory_sanitises_counts_and_switches(self):
        report = privacy.inventory(
            self.dir,
            counts={"ok": 1, "text": "secret", "neg": -1, "flag": True,
                    "float": 1.5, "": 2},
            switches={"on": True, "text": "secret", "num": 1})
        self.assertEqual(report["counts"], {"ok": 1})
        self.assertEqual(report["switches"], {"on": True})

    def test_inventory_missing_directory_and_format_bytes(self):
        report = privacy.inventory(self.dir / "nope")
        self.assertTrue(all(f["size"] is None for f in report["files"]))
        self.assertEqual(report["total_bytes"], 0)
        self.assertEqual(privacy.format_bytes(None), "—")
        self.assertEqual(privacy.format_bytes(512), "512 B")
        self.assertEqual(privacy.format_bytes(2048), "2.0 KiB")
        self.assertEqual(privacy.format_bytes(3 * 1024 * 1024), "3.0 MiB")


class ModelFavoriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = memory.MemoryStore(self.dir)

    def test_favorite_round_trip_and_toggle_off(self):
        self.assertEqual(self.store.model_favorites, [])
        self.assertTrue(self.store.toggle_model_favorite("qwen2.5:7b"))
        self.assertTrue(self.store.toggle_model_favorite("gemma3:4b"))
        reopened = memory.MemoryStore(self.dir)
        self.assertEqual(reopened.model_favorites,
                         ["gemma3:4b", "qwen2.5:7b"])
        self.assertFalse(reopened.toggle_model_favorite("qwen2.5:7b"))
        self.assertEqual(memory.MemoryStore(self.dir).model_favorites,
                         ["gemma3:4b"])
        # Other settings survive alongside favorites.
        self.assertTrue(memory.MemoryStore(self.dir).enabled)

    def test_favorite_rejects_bad_tags(self):
        for bad in ("", "  ", None, 7, "x" * 513):
            with self.assertRaises(ValueError):
                self.store.toggle_model_favorite(bad)
        self.assertEqual(self.store.model_favorites, [])

    def test_corrupt_favorites_fail_closed(self):
        (self.dir / "settings.json").write_text(json.dumps(
            {"memory_enabled": True,
             "model_favorites": ["qwen2.5:7b", "qwen2.5:7b"]}),
            encoding="utf-8")
        reopened = memory.MemoryStore(self.dir)
        self.assertTrue(reopened.settings.error)
        self.assertEqual(reopened.model_favorites, [])


CHAT = [{"role": "user", "content": "季度报告 summary"}]


def state(**flags):
    return dict(core.conversation(), **flags)


class ChatViewTests(unittest.TestCase):
    def test_view_membership(self):
        self.assertTrue(core.chat_in_view(state(), "all"))
        self.assertFalse(core.chat_in_view(state(), "favorites"))
        self.assertTrue(core.chat_in_view(state(favorite=True), "favorites"))
        self.assertTrue(core.chat_in_view(
            state(favorite=True, archived=True), "favorites"))
        self.assertTrue(core.chat_in_view(state(archived=True), "archived"))
        self.assertFalse(core.chat_in_view(state(favorite=True), "archived"))

    def test_views_compose_with_search(self):
        fav = state(favorite=True)
        arch = state(archived=True)
        plain = state()
        # Empty needle: all hides archived, explicit views show theirs.
        self.assertTrue(core.chat_matches(CHAT, plain, "", "all"))
        self.assertFalse(core.chat_matches(CHAT, arch, "", "all"))
        self.assertTrue(core.chat_matches(CHAT, arch, "", "archived"))
        self.assertTrue(core.chat_matches(CHAT, fav, "", "favorites"))
        self.assertFalse(core.chat_matches(CHAT, plain, "", "favorites"))
        # Search narrows inside the view; archived still searchable in all.
        self.assertTrue(core.chat_matches(CHAT, fav, "季度", "favorites"))
        self.assertFalse(core.chat_matches(CHAT, fav, "不存在", "favorites"))
        self.assertTrue(core.chat_matches(CHAT, arch, "季度", "all"))
        self.assertFalse(core.chat_matches(CHAT, arch, "季度", "favorites"))
        # Default view keeps pre-v1 behaviour.
        self.assertTrue(core.chat_matches(CHAT, plain, "summary"))


if __name__ == "__main__":
    unittest.main()
