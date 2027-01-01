import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import core
import generation
import memory


def turn(text):
    return [dict(role="user", content=text),
            dict(role="assistant", content="OK")]


class PinExpiryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = memory.MemoryStore(self.path)

    def expire_now(self, entry):
        past = datetime.now(timezone.utc) - timedelta(days=1)
        entry["expires"] = past.isoformat()
        self.store._save(self.store.entries)

    def test_pinned_match_ranks_before_stronger_match(self):
        self.store.remember("darjeeling tea", "a")
        self.store.remember("tea", "b")
        weak = self.store.entries[1]
        self.store.set_pinned(weak["id"], True)
        got = self.store.retrieve("darjeeling tea", k=2)
        self.assertEqual([e["text"] for e in got], ["tea", "darjeeling tea"])
        # Unpinning restores relevance order and drops the field.
        self.store.set_pinned(weak["id"], False)
        self.assertNotIn("pinned", self.store.entries[1])
        got = self.store.retrieve("darjeeling tea", k=2)
        self.assertEqual(got[0]["text"], "darjeeling tea")

    def test_pinned_unmatched_fills_leftover_slots_only(self):
        self.store.remember("I like darjeeling", "a")
        self.store.remember("I live in Oslo", "b")
        self.store.set_pinned(self.store.entries[1]["id"], True)
        got = self.store.retrieve("darjeeling", k=5)
        self.assertEqual([e["text"] for e in got],
                         ["I like darjeeling", "I live in Oslo"])
        # No relevant memory and no query tokens: pinned still recalled.
        got = self.store.retrieve("🎉", k=5)
        self.assertEqual([e["text"] for e in got], ["I live in Oslo"])

    def test_expired_never_injected_and_purge_tombstones(self):
        self.store.complete(turn("I like darjeeling"), "a")
        entry, = self.store.entries
        self.expire_now(entry)
        self.assertTrue(memory.expired(self.store.entries[0]))
        self.assertEqual(self.store.retrieve("darjeeling"), [])
        self.assertEqual(self.store.context("darjeeling"), "")
        self.assertEqual(self.store.purge_expired(), 1)
        self.assertEqual(self.store.entries, [])
        # Re-extraction of the same turn must not resurrect it.
        self.store.complete(turn("I like darjeeling"), "a")
        self.assertEqual(self.store.entries, [])
        self.assertEqual(self.store.purge_expired(), 0)

    def test_restating_or_editing_revives_expired(self):
        self.store.remember("I like darjeeling", "a")
        entry = self.store.entries[0]
        self.expire_now(entry)
        self.store.remember("I like darjeeling", "b")
        revived, = self.store.entries
        self.assertEqual(revived["id"], entry["id"])
        self.assertNotIn("expires", revived)
        self.expire_now(revived)
        self.store.edit(revived["id"], "I like assam")
        self.assertNotIn("expires", self.store.entries[0])
        self.assertIn("assam", self.store.context("assam"))

    def test_set_expiry_validation_and_clear(self):
        self.store.remember("I like tea", "a")
        entry_id = self.store.entries[0]["id"]
        for bad in (-1, 3651, "7", True, 1.5):
            with self.assertRaises(ValueError):
                self.store.set_expiry(entry_id, bad)
        self.store.set_expiry(entry_id, 30)
        expires = memory.parse_time(self.store.entries[0]["expires"])
        self.assertGreater(expires, datetime.now(timezone.utc)
                           + timedelta(days=29))
        self.store.set_expiry(entry_id, None)
        self.assertNotIn("expires", self.store.entries[0])
        # Persisted across reopen, pin included.
        self.store.set_pinned(entry_id, True)
        self.store.set_expiry(entry_id, 7)
        reopened = memory.MemoryStore(self.path)
        self.assertTrue(memory.pinned(reopened.entries[0]))
        self.assertIn("expires", reopened.entries[0])

    def test_valid_entries_accepts_legacy_rejects_bad_pin_expiry(self):
        base = dict(id="x", text="tea", kind="fact", created="2027-01-01",
                    updated="2027-01-01", source="a", tags=[])
        self.assertTrue(memory.valid_entries([base]))
        self.assertTrue(memory.valid_entries(
            [dict(base, pinned=True,
                  expires="2027-02-01T00:00:00+00:00")]))
        self.assertFalse(memory.valid_entries([dict(base, pinned="yes")]))
        self.assertFalse(memory.valid_entries([dict(base, expires="soon")]))
        self.assertFalse(memory.valid_entries([dict(base, expires=7)]))

    def test_eviction_keeps_pinned_last(self):
        with patch.object(memory, "LIMIT", 2):
            self.store.remember("pinned fact", "a")
            self.store.set_pinned(self.store.entries[0]["id"], True)
            self.store.remember("second fact", "a")
            self.store.remember("third fact", "a")
            self.assertEqual([e["text"] for e in self.store.entries],
                             ["pinned fact", "third fact"])


WORDS = {
    "metric_ttft": "first {value:.2f}s",
    "metric_speed_tok": "{value:.1f} tok/s",
    "metric_speed_char": "≈{value:.0f} chars/s (local)",
    "metric_tokens": "{value} tok",
    "metric_chars": "{value} chars",
    "metric_context": "ctx {value} tok",
}


class GenerationMetricsTests(unittest.TestCase):
    def test_ollama_counters_drive_speed_tokens_context(self):
        m = generation.GenerationMetrics(100.0)
        m.note_text("hello", 100.5)
        m.note_text(" world", 101.0)
        m.note_event({"done": False, "eval_count": 999})
        self.assertIsNone(m.eval_count)
        m.note_event({"done": True, "eval_count": 50,
                      "eval_duration": 2_000_000_000,
                      "prompt_eval_count": 120})
        m.finish(102.0)
        snap = m.snapshot(999.0)
        self.assertEqual(snap["ttft_s"], 0.5)
        self.assertEqual(snap["tokens"], 50)
        self.assertEqual(snap["speed"], ("tok", 25.0))
        self.assertEqual(snap["context_tokens"], 170)
        text = generation.format_metrics(snap, WORDS)
        self.assertEqual(text, "first 0.50s · 25.0 tok/s · 50 tok · ctx 170 tok")

    def test_local_timing_fallback_is_labelled_chars(self):
        m = generation.GenerationMetrics(0.0)
        m.note_text("x" * 40, 1.0)
        snap = m.snapshot(3.0)
        self.assertEqual(snap["speed"], ("char", 20.0))
        self.assertIsNone(snap["tokens"])
        self.assertIsNone(snap["context_tokens"])
        text = generation.format_metrics(snap, WORDS)
        self.assertIn("chars/s (local)", text)
        self.assertIn("40 chars", text)
        self.assertNotIn("tok", text.replace("chars", ""))

    def test_missing_or_invalid_metrics_are_omitted_not_faked(self):
        m = generation.GenerationMetrics(0.0)
        self.assertEqual(generation.format_metrics(m.snapshot(5.0), WORDS), "")
        m.note_event({"done": True, "eval_count": "50",
                      "eval_duration": -1, "prompt_eval_count": True})
        snap = m.snapshot(5.0)
        self.assertIsNone(snap["tokens"])
        self.assertIsNone(snap["speed"])
        self.assertIsNone(snap["context_tokens"])
        # Prompt count alone does not understate context usage.
        m.note_event({"done": True, "prompt_eval_count": 120})
        self.assertIsNone(m.snapshot(5.0)["context_tokens"])


class DebounceTests(unittest.TestCase):
    def test_debounce_window_and_immediate_clear(self):
        self.assertTrue(150 <= core.SEARCH_DEBOUNCE_MS <= 250)
        self.assertTrue(core.debounce_immediate(""))
        self.assertFalse(core.debounce_immediate("q"))
        self.assertFalse(core.debounce_immediate(" "))


if __name__ == "__main__":
    unittest.main()
