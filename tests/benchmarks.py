"""Exercise the POST report checks against the checked-in measurement matrix."""
import json
from pathlib import Path
import sys
import unittest

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))
from posts_report import validate


class Posts(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((BENCH / "posts.json").read_text())

    def test_complete_report(self):
        self.assertEqual(len(validate(self.data)), 2 * len(self.data["servers"]))

    def test_missing_server(self):
        self.data["servers"].pop()
        with self.assertRaisesRegex(ValueError, "missing or unexpected"):
            validate(self.data)

    def test_incomplete_round(self):
        self.data["trials"].pop()
        with self.assertRaisesRegex(ValueError, "missing"):
            validate(self.data)

    def test_unbalanced_order(self):
        rows = self.data["trials"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            validate(self.data)

    def test_bad_count(self):
        self.data["trials"][0]["count"] += 1
        with self.assertRaisesRegex(ValueError, "request count"):
            validate(self.data)

    def test_bad_latency(self):
        self.data["trials"][0]["p99_us"] = 0
        with self.assertRaisesRegex(ValueError, "latency"):
            validate(self.data)

    def test_stale_summary(self):
        self.data["medians"]["16"]["Axum"]["rps"] += 1
        with self.assertRaisesRegex(ValueError, "median"):
            validate(self.data)


if __name__ == "__main__":
    unittest.main()
