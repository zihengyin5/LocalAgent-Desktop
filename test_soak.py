"""Deterministic profile churn with temporary files and synthetic vectors only."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import embeddings
import knowledge
import memory
import storage


def fake_embed(batch):
    return [[1, 0] if "anchor" in text else [0, 1] for text in batch]


class ProfileSoak(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.profile = self.root / "profile"
        self.profile.mkdir()

    def reopen(self):
        store = memory.MemoryStore(self.profile, fake_embed)
        self.assertFalse(store.file.error or store.settings.error or store.vectors.file.error)
        return store

    def test_memory_churn_evict_search_delete_reload(self):
        # Exercise many complete evictions with small, deterministic working sets.
        store = self.reopen()
        store.set_semantic(True)
        with patch.object(memory, "LIMIT", 12):
            for i in range(80):
                term = f"city{i}"
                store.remember(term, "keep")
                store.remember(term.upper(), "duplicate")
                store.remember(f"anchor {i}", "temporary")
                self.assertEqual(store.retrieve(term, k=1)[0]["text"], term)
                self.assertLessEqual(len(store.entries), memory.LIMIT)
                self.assertEqual(len(store.vectors.file.data), len(store.entries))
                store.delete(store.entries[-1]["id"])
                store = self.reopen()
                self.assertFalse(store.retrieve("anchor"))
                self.assertEqual({r["id"] for r in store.vectors.file.data},
                                 {e["id"] for e in store.entries})
                self.assertLessEqual(len(store.entries), 11)
                self.assertLess(store.file.path.stat().st_size, 8192)
                self.assertLess(store.vectors.file.path.stat().st_size, 8192)
            self.assertEqual(len(store.entries), 11)
            store.delete_source("keep")
            self.assertEqual(self.reopen().entries, [])
            self.assertEqual(self.reopen().vectors.file.data, [])

    def test_rolling_excerpt_excludes_old_attachments_and_stays_bounded(self):
        store = self.reopen()
        messages = [{"role": "user", "content": "I like private notes", "attachment": True}]
        for i in range(70):
            messages.extend([{"role": "user", "content": f"turn {i}."},
                             {"role": "assistant", "content": "reply"}])
            store.complete(messages, "one")
        entry, = self.reopen().entries
        self.assertEqual(entry["kind"], "summary")
        self.assertNotIn("private", entry["text"])
        self.assertIn("turn 69.", entry["text"])
        self.assertNotIn("turn 68.", entry["text"])
        self.assertLessEqual(len(entry["text"]), memory.MAX_TEXT)

    def test_knowledge_churn_switch_folders_and_prune_shared_cache(self):
        store = self.reopen()
        store.set_semantic(True)
        store.remember("anchor", "chat")
        store.retrieve("anchor")
        memory_row, = store.vectors.file.data
        folders = [self.root / "a", self.root / "b"]
        for folder in folders:
            folder.mkdir()
        with patch.dict(embeddings.LIMITS, chunk=3):
            for i in range(40):
                folder = folders[i % 2]
                note = folder / "current.md"
                term = f"revision{i}"
                note.write_text(term + " x" * 1600, encoding="utf8")
                index = knowledge.KnowledgeIndex(self.profile, store.vectors, True)
                index.rebuild(folder)
                self.assertIn(term, index.search(term)[0][1])
                self.assertEqual(len(store.vectors.file.data), 4)
                prefix = embeddings.digest(str(note)) + ":"
                self.assertTrue(all(r == memory_row or r["id"].startswith(prefix)
                                    for r in store.vectors.file.data))
                note.rename(folder / "renamed.md")
                index.rebuild()
                self.assertEqual(store.vectors.file.data, [memory_row])
                self.assertEqual(index.search(term)[0][0], "renamed.md")
                (folder / "renamed.md").unlink()
                index.rebuild()
                self.assertEqual(index.search(term), [])
                self.assertEqual(index.file.data["mtimes"], {})
                self.assertEqual(index.file.data["files"], {})
                store = self.reopen()
                self.assertEqual(store.vectors.file.data, [memory_row])
                self.assertLess(index.file.path.stat().st_size, 8192)

    def test_same_size_edit_and_failed_prune_do_not_return_stale_text(self):
        folder = self.root / "notes"
        folder.mkdir()
        note = folder / "one.md"
        note.write_bytes(b"before")
        stamp = note.stat().st_mtime_ns
        store = self.reopen()
        index = knowledge.KnowledgeIndex(self.profile, store.vectors, True)
        index.rebuild(folder)
        with patch.object(index.file, "commit", side_effect=AssertionError("unnecessary write")):
            index.rebuild()
        index.search("before")
        note.write_bytes(b"edited")
        os.utime(note, ns=(stamp, stamp))
        with patch.object(store.vectors.file, "commit", side_effect=OSError("disk full")):
            self.assertEqual(index.search("edited"), [("one.md", "edited")])
            self.assertEqual(index.mode, "Keywords")
        self.assertEqual(index.search("edited"), [("one.md", "edited")])
        self.assertEqual(store.vectors.file.data[0]["text_hash"], embeddings.digest("edited"))

    def test_atomic_save_reload_and_failure_cleanup(self):
        path = self.profile / "state.json"
        state = storage.JsonFile(path, {}, lambda d: isinstance(d, dict))
        with patch.object(storage, "MAX_JSON", 256):
            for i in range(100):
                value = {"revision": i, "note": "東京" * (1 + i % 12)}
                state.commit(value)
                before = path.read_bytes()
                # MAX_JSON bounds the logical document; a DPAPI
                # envelope on disk is larger (base64 + fixed
                # overhead) but still capped by _disk_limit.
                self.assertLessEqual(
                    len(json.dumps(value, ensure_ascii=False,
                                   separators=(",", ":")).encode("utf8")),
                    storage.MAX_JSON)
                self.assertLessEqual(len(before),
                                     storage._disk_limit(storage.MAX_JSON))
                with self.assertRaises(ValueError):
                    state.commit({"note": "界" * 100})
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(state.data, value)
                state = storage.JsonFile(path, {}, lambda d: isinstance(d, dict))
                self.assertEqual(state.data, value)
                self.assertEqual(list(self.profile.iterdir()), [path])

    def test_corrupt_oversized_and_ambiguous_profile_stays_read_only(self):
        path = self.profile / "settings.json"
        with patch.object(storage, "MAX_JSON", 128):
            for raw in (b"{", b"\xff", b"[]" + b" " * 130, b'{"memory_enabled":1}',
                        b'{"memory_enabled":false,"memory_enabled":true}',
                        b'{"memory_enabled":true,"extra":NaN}',
                        b'{"memory_enabled":true,"extra":1e999}',
                        b'{"memory_enabled":true}' + b" " * 128):
                with self.subTest(raw=raw):
                    path.write_bytes(raw)
                    store = memory.MemoryStore(self.profile, fake_embed)
                    self.assertTrue(store.settings.error)
                    self.assertFalse(store.enabled)
                    with self.assertRaises(ValueError):
                        store.set_enabled(True)
                    self.assertEqual(path.read_bytes(), raw)
        path.write_bytes(b'{"memory_enabled":true}')
        self.assertTrue(self.reopen().enabled)

    def test_corrupt_manifest_and_vectors_are_preserved(self):
        bad = {"root": str(self.root), "files": {}, "limited": False,
               "mtimes": {"stale.md": 1}}
        for name, data in (("knowledge.json", bad), ("embeddings.json", [{"kind": []}])):
            (self.profile / name).write_text(json.dumps(data), encoding="utf8")
        index = knowledge.KnowledgeIndex(self.profile)
        self.assertTrue(index.file.error)
        self.assertTrue(index.vectors.file.error)
        self.assertEqual(index.search("private"), [])
        with self.assertRaises(ValueError):
            index.rebuild(self.root)
        self.assertEqual(storage.read_json(index.file.path), bad)
        self.assertEqual(storage.read_json(index.vectors.file.path), [{"kind": []}])

    def test_corrupt_memory_cannot_erase_the_existing_cache(self):
        store = self.reopen()
        store.set_semantic(True)
        store.remember("anchor", "one")
        store.retrieve("anchor")
        before = store.vectors.file.path.read_bytes()
        store.file.path.write_bytes(b"{")
        broken = memory.MemoryStore(self.profile, fake_embed)
        with self.assertRaises(ValueError):
            broken.clear()
        self.assertEqual(store.vectors.file.path.read_bytes(), before)
        self.assertEqual(store.file.path.read_bytes(), b"{")

    def test_linked_profile_cannot_redirect_reads_or_writes(self):
        target = self.root / "outside.json"
        target.write_bytes(b'{"private":true}')
        link = self.profile / "state.json"
        try:
            link.symlink_to(target)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(str(exc))
        state = storage.JsonFile(link, {}, lambda d: True)
        self.assertTrue(state.error)
        self.assertEqual(state.data, {})
        with self.assertRaises(ValueError):
            storage.write_json(link, {})
        self.assertEqual(target.read_bytes(), b'{"private":true}')
