import tempfile
import unittest
from pathlib import Path

import task_engine
import task_history


def finished_record():
    engine = task_engine.TaskEngine()
    engine.transition("RUNNING")
    engine.admit("calculate", {"expression": "1+1"})
    engine.finish()
    return engine.record()


class CleanRecordTests(unittest.TestCase):
    def test_engine_record_round_trips_without_arguments(self):
        record = finished_record()
        cleaned = task_history.clean_record(record, started=1000, ended=1002)
        self.assertEqual(cleaned["state"], "COMPLETED")
        self.assertEqual(cleaned["calls"], 1)
        self.assertEqual(cleaned["started"], 1000.0)
        self.assertNotIn("1+1", str(cleaned))
        self.assertTrue(task_history.valid_history([cleaned]))

    def test_unknown_keys_are_stripped_not_persisted(self):
        record = finished_record()
        record["prompt"] = "secret chat text"
        record["result"] = "secret result"
        cleaned = task_history.clean_record(record, started=1, ended=2)
        self.assertEqual(set(cleaned),
                         {"state", "calls", "counts", "events",
                          "started", "ended"})
        self.assertNotIn("secret", str(cleaned))

    def test_non_terminal_and_bad_counts_rejected(self):
        record = finished_record()
        for mutate in (
                lambda r: r.update(state="RUNNING"),
                lambda r: r.update(state="NOPE"),
                lambda r: r.update(calls=True),
                lambda r: r.update(calls=task_engine.MAX_CALLS + 1),
                lambda r: r.update(calls=-1)):
            bad = dict(record)
            mutate(bad)
            self.assertIsNone(
                task_history.clean_record(bad, started=1, ended=2))

    def test_smuggled_event_detail_rejected(self):
        record = finished_record()
        record["events"] = [{"t": 0, "kind": "call",
                             "detail": "web_search secret query"}]
        self.assertIsNone(task_history.clean_record(record, 1, 2))
        record["events"] = [{"t": 0, "kind": "note", "detail": "x"}]
        self.assertIsNone(task_history.clean_record(record, 1, 2))
        record["events"] = [{"t": float("inf"), "kind": "call",
                             "detail": "calculate"}]
        self.assertIsNone(task_history.clean_record(record, 1, 2))

    def test_bad_timestamps_rejected(self):
        record = finished_record()
        self.assertIsNone(task_history.clean_record(record, 10, 9))
        self.assertIsNone(task_history.clean_record(record, 0, 90000))
        self.assertIsNone(task_history.clean_record(record, "x", 2))


class StoreTests(unittest.TestCase):
    def test_append_newest_first_cap_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = task_history.TaskHistory(tmp)
            for i in range(task_history.MAX_RECORDS + 5):
                store.append(finished_record(), started=1000 + i,
                             ended=1001 + i)
            self.assertEqual(len(store.records), task_history.MAX_RECORDS)
            self.assertEqual(store.records[0]["started"],
                             1000 + task_history.MAX_RECORDS + 4)
            reopened = task_history.TaskHistory(tmp)
            self.assertEqual(reopened.records, store.records)
            self.assertEqual(reopened.error, "")
            reopened.clear()
            self.assertEqual(task_history.TaskHistory(tmp).records, [])

    def test_corrupt_file_left_untouched_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            path.write_text('[{"state": "RUNNING"}]', encoding="utf8")
            store = task_history.TaskHistory(tmp)
            self.assertTrue(store.error)
            with self.assertRaises(ValueError):
                store.append(finished_record(), started=1, ended=2)
            self.assertEqual(path.read_text(encoding="utf8"),
                             '[{"state": "RUNNING"}]')


if __name__ == "__main__":
    unittest.main()
