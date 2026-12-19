"""Audit the checked-in POST, scheduler, and in-process JSON trials."""
import json
from pathlib import Path
from statistics import median
import sys
import unittest

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))
from posts_report import validate
from tail import analyze, switches


class Switches(unittest.TestCase):
    def test_nanoseconds_and_boundaries(self):
        events = list(switches("""worker 1 [5] 10.000000002: PERF_RECORD_SWITCH IN
worker 1 [5] 10.000000003: PERF_RECORD_SWITCH OUT preempt
worker 1 [5] 10.000001003: PERF_RECORD_SWITCH IN
worker 1 [5] 10.000003003: PERF_RECORD_SWITCH OUT
worker 1 [5] 10.000003503: PERF_RECORD_SWITCH IN
worker 1 [5] 10.000004000: PERF_RECORD_SWITCH OUT"""))
        t = 10_000_000_003
        self.assertEqual(events, [(t, t + 1000, True), (t + 3000, t + 3500, False)])
        spans = [(t - 1000, 1000), (t, 2000), (t + 1000, 1000), (t + 3000, 1000), (t + 500, 50)]
        row = analyze(spans, events, 1, 1)
        self.assertEqual(row["slow"], 4)
        self.assertEqual(row["preempted"], 2)
        self.assertEqual(row["slow_preempted"], 1)
        self.assertEqual(row["slow_majority_other"], 1)
        self.assertEqual(row["slow_majority_off_cpu"], 2)

    def test_clock_mismatch(self):
        with self.assertRaisesRegex(ValueError, "do not overlap"):
            analyze([(1, 100)], [(100000, 101000, False)], 1, 1)

    def test_lost_or_incomplete_sequence(self):
        for records in ("PERF_RECORD_LOST", "1.000000001: PERF_RECORD_SWITCH OUT\n" * 2,
                        "1.000000001: PERF_RECORD_SWITCH OUT\n0.000000002: PERF_RECORD_SWITCH IN"):
            with self.assertRaises(ValueError):
                list(switches(records))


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


class JsonProfiles(unittest.TestCase):
    def test_scheduler_accounting(self):
        for filename in ("profile-json.json", "profile.json"):
            data = json.loads((BENCH / filename).read_text())
            opts = data["options"]
            rows = data["trials"]
            order = ["current", "baseline"]
            for i in range(opts["rounds"]):
                pair = rows[i * 2:i * 2 + 2]
                self.assertEqual([(r["round"], r["binary"]) for r in pair],
                                 [(i + 1, name) for name in order])
                order.reverse()
            self.assertEqual(len(rows), 2 * opts["rounds"])
            for r in rows:
                self.assertGreater(r["count"], 0)
                self.assertAlmostEqual(r["rps"] * opts["measure_ms"] / 1000, r["count"])
                self.assertAlmostEqual(r["cpu_ns"] / r["count"] / 1000, r["cpu_us_per_request"])
                self.assertAlmostEqual(r["waiting_ns"] / 1e6, r["waiting_ms"])
            for label in order:
                for key, value in data["medians"][label].items():
                    self.assertEqual(value, median(r[key] for r in rows if r["binary"] == label))

    def test_codec_accounting(self):
        for filename in ("codec-wall.json", "codec.json"):
            data = json.loads((BENCH / filename).read_text())
            self.assertEqual([r["body_bytes"] for r in data["results"]], [17, 460, 1036])
            for result in data["results"]:
                self.assertEqual(result["step"], result["head_bytes"] + result["body_bytes"])
                for label in ("baseline", "current"):
                    trials = result["trials"][label]
                    self.assertEqual(len(trials), data["rounds"])
                    self.assertEqual(result["median_ns"][label],
                                     median(t["elapsed_ns"] / t["requests"] for t in trials))
                    if filename == "codec.json":
                        self.assertGreaterEqual(min(t["cpu_ns"] for t in trials), 50_000_000)
                        self.assertEqual(result["median_cpu_ns"][label],
                                         median(t["cpu_ns"] / t["requests"] for t in trials))


if __name__ == "__main__":
    unittest.main()
