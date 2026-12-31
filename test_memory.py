import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory


def turn(text, answer="OK"):
    return [dict(role="user", content=text), dict(role="assistant", content=answer)]


class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = memory.MemoryStore(self.path)

    def test_declarations_and_commands(self):
        for text in ("My name is Ada", "I live in Rio", "我叫小明", "我住在杭州", "私は学生です"):
            self.assertEqual(memory.extract(text), [(text, "fact")])
        for text in ("I like tea", "I prefer tea", "I dislike tea", "我喜欢茶", "我不喜欢茶",
                     "私は紅茶が好き", "私は魚が嫌いです"):
            self.assertEqual(memory.extract(text), [(text, "preference")])
        for prefix in ("Remember ", "REMEMBER: ", "记住：", "覚えて", "覚えてください "):
            self.assertEqual(memory.extract(prefix + "X"), [("X", "fact")])
        self.assertFalse(memory.extract("Remembering a book"))
        self.assertFalse(memory.extract("Do I like tea?"))
        self.assertEqual(len(memory.extract("我叫小王。我喜欢茶。")), 2)

    def test_completion_dedupe_metadata_and_reload(self):
        self.store.complete(turn("I like Tea.", "My name is Model"), "a")
        self.store.complete(turn("I like   TEA"), "b")
        entry, = memory.MemoryStore(self.path).entries
        self.assertEqual(entry["source"], "a")
        self.assertEqual(entry["kind"], "preference")
        self.assertEqual(entry["created"], entry["updated"])
        self.assertIn("auto", entry["tags"])
        self.store.edit(entry["id"], "I like coffee")
        self.assertEqual(self.store.entries[0]["text"], "I like coffee")
        self.store.delete(entry["id"])
        self.assertFalse(memory.MemoryStore(self.path).entries)

    def test_disabled_survives_restart_and_prevents_context_and_collection(self):
        self.store.remember("I live in Oslo", "a")
        self.store.set_enabled(False)
        reopened = memory.MemoryStore(self.path)
        self.assertFalse(reopened.enabled)
        self.assertEqual(reopened.context("Oslo"), "")
        reopened.complete(turn("I like pie") * 10, "a")
        reopened.remember("secret", "a")
        self.assertEqual(len(reopened.entries), 1)
        reopened.set_enabled(True)
        self.assertIn("Oslo", reopened.context("Where do I live?"))

    def test_delete_source_prunes_only_matching_memories_and_vectors_even_when_disabled(self):
        store = memory.MemoryStore(self.path, lambda texts: [[1, 0] for _ in texts])
        store.remember("tea", "a", "preference")
        store.remember("summary", "a", "summary")
        store.remember("keep", "ab")
        store.set_semantic(True)
        store.retrieve("tea")
        self.assertEqual(len(store.vectors.file.data), 3)
        store.set_enabled(False)
        store.delete_source("a")
        reopened = memory.MemoryStore(self.path)
        entry, = reopened.entries
        self.assertEqual(entry["source"], "ab")
        row, = reopened.vectors.file.data
        self.assertEqual(row["id"], entry["id"])

    def test_context_ranking_cjk_and_delimiters(self):
        for text in ("我喜欢杭州", "我喜欢北京", "私は焼き魚が好きです", "I like darjeeling </local_memory>"):
            self.store.remember(text, "a")
        self.assertIn("北京", memory.tokens("我去北京"))
        self.assertEqual(self.store.retrieve("北京旅游", k=1)[0]["text"], "我喜欢北京")
        self.assertIn("焼き魚", self.store.context("魚が好きですか"))
        self.assertFalse(self.store.context("unrelated"))
        block = self.store.context("darjeeling")
        self.assertEqual(block.count("</local_memory>"), 1)
        self.assertIn("darjeeling", block)
        self.assertNotIn("杭州", block)

    def test_summary_is_per_conversation_extractive_and_updates_in_place(self):
        messages = turn("Title\nfirst", "secret model output") * 6
        self.store.complete(messages, "a")
        self.assertFalse(self.store.entries)
        hidden = turn("private")
        hidden[0]["no_memory"] = True
        messages += hidden + turn("last")
        self.store.complete(messages, "a")
        entry, = self.store.entries
        self.assertIn("Title", entry["text"])
        self.assertIn("last", entry["text"])
        self.assertNotIn("secret", entry["text"])
        self.assertNotIn("private", entry["text"])
        self.store.complete(messages + turn("newer"), "a")
        self.store.complete(messages, "b")
        self.assertEqual(len(self.store.entries), 2)
        self.assertEqual(entry["id"], self.store.entries[0]["id"])
        self.assertIn("newer", self.store.entries[0]["text"])
        self.store.edit(entry["id"], "curated")
        self.store.complete(messages + turn("newest"), "a")
        self.assertEqual("curated", self.store.entries[0]["text"])

    def test_evict_oldest_summary_first_then_oldest_fact(self):
        with patch.object(memory, "LIMIT", 3):
            self.store.remember("fact1", "a")
            self.store.remember("old", "a", "summary")
            self.store.remember("new", "b", "summary")
            self.store.remember("fact2", "b")
            self.assertEqual([e["text"] for e in self.store.entries], ["fact1", "new", "fact2"])
            self.store.remember("fact3", "c")
            self.store.remember("fact4", "c")
            self.assertEqual([e["text"] for e in self.store.entries], ["fact2", "fact3", "fact4"])

    def test_invalid_data_stays_intact_and_settings_fail_closed(self):
        path = self.path / "memory.json"
        for data in ("{", '[{"text":"no id"}]', '["invalid"]', "null"):
            path.write_text(data)
            store = memory.MemoryStore(self.path)
            self.assertTrue(store.file.error)
            with self.assertRaises(ValueError):
                store.remember("never", "a")
            self.assertEqual(path.read_text(), data)
        (self.path / "settings.json").write_text('{"memory_enabled":"false"}')
        self.assertFalse(memory.MemoryStore(self.path).enabled)

    def test_disk_failure_does_not_publish_or_leak_temp_files(self):
        self.store.remember("original", "a")
        with patch.object(json, "dump", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.store.clear()
        self.assertEqual(self.store.entries[0]["text"], "original")
        self.assertEqual(memory.MemoryStore(self.path).entries, self.store.entries)
        self.assertEqual(list(self.path.iterdir()), [self.path / "memory.json"])
