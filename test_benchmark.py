"""Benchmark baseline comparison logic (no timing assertions)."""
import json
import tempfile
import unittest
from pathlib import Path

import benchmark


def rows(*pairs):
    return [{"name": name, "median_ms": ms} for name, ms in pairs]


class CompareResultsTests(unittest.TestCase):
    def test_regression_beyond_tolerance_and_floor(self):
        found = benchmark.compare_results(
            rows(("a", 10.0)), rows(("a", 20.0)), tolerance_percent=25)
        self.assertEqual(found, [("a", 10.0, 20.0, 100.0)])

    def test_within_tolerance_is_not_a_regression(self):
        self.assertEqual(benchmark.compare_results(
            rows(("a", 10.0)), rows(("a", 12.0)), tolerance_percent=25), [])

    def test_sub_millisecond_noise_never_fails(self):
        # +100% relative, but only +0.4 ms absolute.
        self.assertEqual(benchmark.compare_results(
            rows(("a", 0.4)), rows(("a", 0.8)), tolerance_percent=25), [])

    def test_improvement_and_unknown_names_are_ignored(self):
        self.assertEqual(benchmark.compare_results(
            rows(("a", 10.0)), rows(("a", 5.0), ("new", 99.0))), [])

    def test_load_baseline_accepts_summary_and_bare_list(self):
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / "summary.json"
            summary.write_text(json.dumps(
                {"environment": {}, "results": rows(("a", 1.0))}),
                encoding="utf8")
            self.assertEqual(benchmark.load_baseline(summary), rows(("a", 1.0)))
            bare = Path(folder) / "bare.json"
            bare.write_text(json.dumps(rows(("b", 2.0))), encoding="utf8")
            self.assertEqual(benchmark.load_baseline(bare), rows(("b", 2.0)))
            bad = Path(folder) / "bad.json"
            bad.write_text(json.dumps({"results": [{"name": "a"}]}),
                           encoding="utf8")
            with self.assertRaises(ValueError):
                benchmark.load_baseline(bad)


if __name__ == "__main__":
    unittest.main()
