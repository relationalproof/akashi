"""Audit the checked-in POST, scheduler, and in-process JSON trials."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from statistics import median
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))
import adaptive_io
import affinity
import affinity_report
import affinity_trace
import balance
import balance_report
import connect
import transport
import transport_report
import timeline_join
import timeline_report
import write_report
import pipeline
import pipeline_io
import pipeline_report
import read_budget
import read_budget_build
import read_budget_report
import read_cycles
import response_cost
import response_report
import depth
import fairness
import fairness_io
import fairness_report
import scheduling_io
import scheduling_report
import scheduling_probe
import direct_output
import direct_report
import paced
import saturation
import sustained
import sustained_pressure
import sustained_report
import mixed
import mixed_report
import mixed_probe
import turns
import turn_trace
import turn_report
import turn_wait
import turn_wait_trace
import turn_wait_report
import receive_capture
import receive_join
import receive_report
import drivers
import duel
import duel_paced
import duel_trace
import duel_report
import driver_report
import driver_nodelay
import socket_batch
import socket_batch_probe
import socket_batch_report
import socket_batch_control
import window_cross
import window_cross_report
import window_recheck
import windows
import windows_report
import windows_probe
import saturation_report
import paced_workers
import repoll
from paced_report import render as render_paced
import placement
import worker_costs
from latency_report import render as render_latency
import rason
from costs import PEERS, counters, rejected, schedule as cost_schedule
from cost_report import render as render_cost
from cross import DRIVERS, schedule as cross_schedule
from cross_report import render as render_cross, scorecard
from batches import SIZES, install, variant
from allocations import parse as parse_heap
from phases import join, percentiles, schedule as phase_schedule, summarize
from paired import compare, rotation, rows as paired_rows
from posts import SERVERS, schedule
from posts_report import leaders, render, summary_table, validate
from tail import analyze, switches


class AdaptiveScheduling(unittest.TestCase):
    folder = BENCH / "adaptive-scheduling"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_published_results_and_matched_controls(self):
        report = (self.folder / "README.md").read_text()
        tables = scheduling_report.tables(self.folder)
        self.assertEqual(set(tables), {"timing", "replay", "paired", "occupancy", "io"})
        for table in tables.values():
            self.assertIn(table, report)
        first, second = self.load("timing"), self.load("replay")
        self.assertEqual(len(first["trials"]), 128)
        self.assertEqual(len(second["trials"]), 128)
        # Check the combined priority comparison independently of rotation order.
        wins = 0
        changes = []
        for data in (first, second):
            groups = {}
            for row in data["trials"]:
                if row["singles"] == 24:
                    groups.setdefault((row["round"], row["core"]), {})[row["app"]] = row["single"]["p999_ns"]
            for group in groups.values():
                wins += group["adaptive"] < group["priority"]
                changes.append(group["adaptive"]/group["priority"] - 1)
        line, = [r for r in tables["paired"].splitlines() if r.startswith("| 24 + 8 | Single p99.9 |")]
        self.assertTrue(line.endswith(f"| {median(changes):+.1%} | {wins}/16 |"))
        trace = self.load("io")
        trace["sha256"]["adaptive"] = first["sha256"]["priority"]
        with self.assertRaisesRegex(ValueError, "traced builds"):
            scheduling_report.trace_table(first, trace)

    def test_read_and_event_boundaries_with_history_reset(self):
        events = self.load("io")["servers"]["adaptive"]
        scheduling_io.verify("adaptive", events)
        self.assertEqual([len(r["ready"]) for r in events if r["served"] != r["ready"]], [2, 32, 32])
        with self.assertRaisesRegex(ValueError, "order"):
            scheduling_io.verify("priority", events)
        with self.assertRaisesRegex(ValueError, "order"):
            scheduling_io.verify("stock", events)
        with patch.dict(events[2], served=events[2]["ready"][::-1]), self.assertRaisesRegex(ValueError, "order"):
            scheduling_io.verify("adaptive", events)
        with patch.dict(events[0], sizes=[4096, 4096]), self.assertRaisesRegex(ValueError, "length"):
            scheduling_io.verify("adaptive", events)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            scheduling_io.verify("adaptive", events[:-1])

    def test_padded_requests_and_probe_sites(self):
        for size in (4095, 4096):
            wire = scheduling_io.padded(12345, scheduling_io.workload()[0], size)
            self.assertEqual(len(wire), size)
            header, body = wire.split(b"\r\n\r\n")
            self.assertIn(f"Content-Length: {len(body)}".encode(), header)
            self.assertEqual(json.loads(body), {"title": "First post"})
        with self.assertRaisesRegex(ValueError, "probe site"):
            scheduling_probe.instrument("")

    def test_instrumented_counts_respect_occupancy(self):
        timing = self.load("timing")
        groups = timing["groups"]
        rows = [dict(core=core, singles=a, bursts=b, count=4*a+32*b,
                     histogram=[[1, 1, 0, 0], [2, 9, int(bool(b)), int(bool(b))]])
                for a, b in scheduling_report.MIXES for core, _ in groups]
        probe = dict(groups=groups, sha256={"Rust": timing["sha256"]["Rust"], "probe": "0"*64},
                     observations=rows)
        scheduling_report.occupancy(timing, probe)
        for invalid in ([[2, 1, 2, 1]], [[33, 1, 1, 1]], [[2, 2, 0, 1]],
                        [[2, 1, 0, 0], [2, 1, 0, 0]], [[65, 1, 0, 0]], []):
            with patch.dict(rows[-1], histogram=invalid), self.assertRaises(ValueError):
                scheduling_report.occupancy(timing, probe)
        with patch.dict(rows[0], histogram=[[2, 1, 1, 1]]), self.assertRaisesRegex(ValueError, "activity"):
            scheduling_report.occupancy(timing, probe)
        with patch.dict(probe["sha256"], probe=timing["sha256"]["adaptive"]), self.assertRaisesRegex(
                ValueError, "separate probe"):
            scheduling_report.occupancy(timing, probe)

    def test_policy_uses_same_stock_and_client_as_poc30(self):
        timing = self.load("timing")
        poc30 = json.loads((BENCH / "fairness/timing.json").read_text())
        for key in ("stock", "repeat", "Rust"):
            self.assertEqual(timing["sha256"][key], poc30["sha256"][key])
        expected = json.loads((BENCH / "fairness/priority.json").read_text())
        for name in ("priority", "adaptive"):
            result = self.load(name)
            for key in ("inputs_sha256", "matches"):
                self.assertEqual(result[key], expected[key])
        with self.assertRaisesRegex(ValueError, "adaptive runs"):
            scheduling_report.paired(poc30, timing)


class Fairness(unittest.TestCase):
    folder = BENCH / "fairness"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_replay_and_rendered_results(self):
        report = (self.folder / "README.md").read_text()
        tables = fairness_report.tables(self.folder)
        self.assertEqual(set(tables), {"io", "timing", "replay"})
        for table in tables.values():
            self.assertIn(table, report)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            first = (self.folder / "timing.json").read_bytes()
            for filename in ("timing.json", "replay.json"):
                (folder / filename).write_bytes(first)
            with self.assertRaisesRegex(ValueError, "reversed groups"):
                fairness_report.tables(folder)

    def test_adaptive_rotation_spans_half_and_full_event_batches(self):
        groups = [("14", "8-13"), ("6", "0-5")]
        names, mixes = fairness.configuration(True)
        self.assertEqual(names, ("stock", "repeat", "adaptive", "priority"))
        self.assertEqual(mixes, ((32, 0), (24, 8), (48, 16), (96, 32)))
        plan = list(fairness.schedule(groups, adaptive=True))
        self.assertEqual(len(plan), 128)
        for core, _ in groups:
            for mix in mixes:
                order = [name for _, c, s, b, name in plan if c == core and (s, b) == mix]
                for i in range(4):
                    self.assertCountEqual(order[i::4], names)

    def test_controls_and_balanced_position(self):
        data = self.load("timing")
        prev = json.loads((BENCH / "backfill/private8.json").read_text())
        self.assertEqual(data["sha256"]["stock"], prev["sha256"]["Akashi"])
        for name in fairness.CANDIDATES:
            for k in ("inputs_sha256", "matches"):
                self.assertEqual(self.load(name)[k], prev[k])
        for core, _ in data["groups"]:
            for a, b in fairness.MIXES:
                order = [name for _, c, s, p, name in fairness.schedule(data["groups"])
                         if (c, s, p) == (core, a, b)]
                for i in range(4):
                    self.assertCountEqual(order[i::4], fairness.NAMES)
        data["sha256"]["repeat"] = data["sha256"]["cap"]
        with self.assertRaisesRegex(ValueError, "repeat"):
            fairness_report.validate(data)

    def test_rejects_missing_progress_and_bad_windows(self):
        data = self.load("timing")
        fairness_report.validate(data)
        pair = next(r for r in data["trials"] if r["bursts"])
        for group, key, bad in [(pair["single"], "p999_ns", 0), (pair, "outside_seconds", 0),
                                (pair["burst"], "count", 1), (pair["single"], "socket_batches", []),
                                (pair["burst"], "socket_batches", [0]*pair["bursts"])]:
            with self.subTest(key=key), patch.dict(group, {key: bad}), self.assertRaises(ValueError):
                fairness_report.validate(data)
        data["trials"].pop()
        with self.assertRaisesRegex(ValueError, "rotation"):
            fairness_report.validate(data)

    def test_trace_identifies_delayed_bulk_socket_and_preserves_ties(self):
        io = self.load("io")
        fairness_report.io_table(self.load("timing"), io)
        events = io["servers"]["priority"]["order"]
        self.assertEqual({r["ready"] for r in events if r["served"] != r["ready"]}, {"AB", "BA"})
        with self.assertRaisesRegex(ValueError, "service order"):
            fairness_io.verify("stock", events)
        with self.assertRaisesRegex(ValueError, "service order"):
            fairness_io.verify("priority", io["servers"]["stock"]["order"])
        with self.assertRaisesRegex(ValueError, "read size"):
            fairness_io.verify("cap", io["servers"]["stock"]["order"])
        events[0]["ready"] = "AA"
        with self.assertRaisesRegex(ValueError, "ready set"):
            fairness_io.verify("priority", events)


class DirectOutput(unittest.TestCase):
    folder = BENCH / "direct-output"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_zero_events_require_calibration_and_opt_in(self):
        calibration = "METER marker 1\nMETER alloc 37\nMETER resize 101\nMETER free 101\nMETER marker 0\n"
        sample = "METER marker 1\nBEGIN JSON SEND\nMETER marker 0\n"
        trace = "".join(calibration + sample * 3 + f"84 {n} {84+n} 37 101 3\n" for n in direct_report.sizes())
        with self.assertRaises(ValueError):
            parse_heap(trace, direct_report.sizes())
        rows = parse_heap(trace, direct_report.sizes(), allow_empty=True)
        self.assertEqual([r["requested_bytes"] for r in rows], [0]*4)
        self.assertEqual(direct_output.after_send(trace), [dict(allocations=0, resizes=0)]*12)
        with self.assertRaises(ValueError):
            parse_heap(trace.replace("METER alloc 37", "METER alloc 38"), direct_report.sizes(), allow_empty=True)
        with self.assertRaises(ValueError):
            direct_output.after_send(trace.replace("BEGIN JSON SEND", "", 1))
        injected = trace.replace("BEGIN JSON SEND", "METER alloc 8\nBEGIN JSON SEND\nMETER resize 16", 1)
        self.assertEqual(direct_output.after_send(injected)[0], dict(allocations=0, resizes=1))

    def test_backfill_cases_cross_decimal_boundaries(self):
        cases = direct_output.backfill_cases()
        self.assertEqual(cases[:4], direct_output.workload())
        for case, raw, wire in zip(cases[4:], (99, 999), (100, 1004), strict=True):
            title = json.loads(case["JSON"])["title"]
            self.assertEqual(json.loads(case["Body"]), dict(user="42", post="7", title=title))
            self.assertEqual(len(case["Body"].encode()), wire)
            self.assertEqual(len('{"user":"42","post":"7","title":""}') + len(title.encode()), raw)
        self.assertEqual(direct_output.driver(None, cases).count("let m = measure("), 6)
        self.assertEqual(direct_report.comparison(True)[2], [len(c["JSON"].encode()) for c in cases])

    def test_replay_requires_unchanged_timed_probes(self):
        previous = json.loads((BENCH / "backfill/cpu.json").read_text())
        hashes = previous["sha256"]
        with patch.object(direct_output, "executables", return_value={}), \
                patch.object(direct_output, "timed") as timed:
            with self.assertRaisesRegex(ValueError, "original timed"):
                direct_output.replay(previous, BENCH, "6")
            timed.assert_not_called()
        with patch.object(direct_output, "executables", side_effect=[hashes, {}]), \
                patch.object(direct_output, "timed", return_value=[]):
            with self.assertRaisesRegex(ValueError, "changed"):
                direct_output.replay(previous, BENCH, "6")
        with self.assertRaisesRegex(ValueError, "probe names"):
            direct_output.replay({"sha256": {"other": "unknown"}}, BENCH, "6")

    def test_saved_heap_and_equivalence(self):
        data = self.load("heap")
        self.assertEqual(data["after_send"], [dict(allocations=0, resizes=0)]*12)
        self.assertEqual([r["requested_bytes"] for r in data["results"]["direct"]], [0, 56, 0, 0])
        self.assertEqual([r["requested_bytes"] for r in data["results"]["owned"]], [62, 237, 1076, 46])
        timing = self.load("timing")
        final = self.load("final-stock")
        self.assertEqual(final["sha256"]["baseline"], timing["sha256"]["stock-old"])
        for name, policy in (("private8", "stock"), ("borrowed16", "wide")):
            parity = self.load(name)
            prev = json.loads((BENCH / "response" / f"{name}.json").read_text())
            self.assertEqual(parity["sha256"]["baseline"], prev["sha256"]["Akashi"])
            self.assertEqual(parity["sha256"]["baseline"], timing["sha256"][policy+"-old"])
            self.assertEqual(parity["sha256"]["Akashi"], timing["sha256"][policy+"-new"])
            for field in ("inputs_sha256", "matches"):
                self.assertEqual(parity[field], prev[field])
                self.assertEqual(final[field], parity[field])

    def test_saved_reports_and_audits(self):
        report = (self.folder / "README.md").read_text()
        heap, cpu = self.load("heap"), self.load("cpu")
        self.assertEqual(heap["baseline"], cpu["baseline"])
        self.assertIn(direct_report.heap(heap), report)
        self.assertIn(direct_report.cpu(cpu), report)
        self.assertIn(response_report.http(self.load("timing")), report)
        heap["after_send"][1]["allocations"] = 1
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            direct_report.heap(heap)
        cpu["results"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            direct_report.cpu(cpu)


class Backfill(unittest.TestCase):
    folder = BENCH / "backfill"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_warmed_sends_include_body_shifts(self):
        data = self.load("heap")
        self.assertEqual(data["baseline"], direct_output.TWO_PASS)
        self.assertEqual(data["after_send"], [dict(allocations=0, resizes=0)] * 18)
        self.assertEqual(data["results"]["two-pass"], data["results"]["single-pass"])
        self.assertEqual([r["requested_bytes"] for r in data["results"]["single-pass"]],
                         [0, 56, 0, 0, 189, 2889])
        direct_report.heap(data, backfill=True)
        data["after_send"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete heap trace"):
            direct_report.heap(data, backfill=True)

    def test_replay_checks_inputs_and_binaries(self):
        first, second = self.load("cpu"), self.load("replay")
        direct_report.replay(first, second)
        with self.assertRaisesRegex(ValueError, "different CPU"):
            direct_report.replay(first, first)
        with self.assertRaisesRegex(ValueError, "identical probes"):
            direct_report.replay(first, dict(second, sha256={}))
        second["results"][-1]["cases"].pop()
        with self.assertRaisesRegex(ValueError, "workload"):
            direct_report.replay(first, second)

    def test_published_tables_and_reference_server(self):
        report = (self.folder / "README.md").read_text()
        tables = direct_report.tables(self.folder, backfill=True)
        self.assertEqual(list(tables), ["heap", "cpu", "replay", "timing", "paired", "peers"])
        for table in tables.values():
            self.assertIn(table, report)
        self.assertIn("30 of 32 short pairs", tables["paired"])
        self.assertIn("across pairs was -3.8%", tables["paired"])
        stock = self.load("private8")
        old = json.loads((BENCH / "direct-output/final-stock.json").read_text())
        self.assertEqual(stock["sha256"]["baseline"], old["sha256"]["Akashi"])
        for key in ("inputs_sha256", "matches"):
            self.assertEqual(stock[key], old[key])
        options = self.load("peers")["options"]
        self.assertEqual([options[k] for k in ("clients", "warm_ms", "measure_ms", "rounds")],
                         [32, 400, 1000, 6])
        self.assertEqual([options["cpu"], options["clients_cpu"]], self.load("timing")["groups"][0])

    def test_reports_reject_unrelated_servers(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for file in self.folder.glob("*.json"):
                (folder / file.name).write_bytes(file.read_bytes())
            peers = self.load("peers")
            peers["sha256"]["Akashi"] = self.load("private8")["sha256"]["baseline"]
            (folder / "peers.json").write_text(json.dumps(peers))
            with self.assertRaisesRegex(ValueError, "same stock server"):
                direct_report.tables(folder, backfill=True)
            wide = self.load("borrowed16")
            wide["matches"]["201"] += 1
            (folder / "borrowed16.json").write_text(json.dumps(wide))
            with self.assertRaisesRegex(ValueError, "inconsistent equivalence"):
                direct_report.tables(folder, backfill=True)


class ResponseEncoding(unittest.TestCase):
    folder = BENCH / "response"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_stage_driver_and_rotation(self):
        driver = response_cost.driver((BENCH.parent / "src/http.rt").read_text())
        self.assertIn("response: &Response", driver)
        self.assertIn("fn write_length(", driver)
        self.assertEqual(driver.count("(201, &["), 3)
        self.assertEqual(driver.count("(400, &["), 1)
        order = [app for _, app in response_cost.schedule()]
        for i in range(4):
            self.assertCountEqual(order[i::4], response_cost.VARIANTS * 2)

    def test_output_and_socket_parity(self):
        report = (self.folder / "README.md").read_text()
        self.assertIn(response_report.stages(self.load("cpu")), report)
        data = self.load("timing")
        self.assertIn(response_report.http(data), report)
        replay = self.load("sequential")
        self.assertIn(response_report.http(replay, followup=True), report)
        self.assertEqual(replay["groups"], data["groups"])
        for name in ("Rust", "stock-old", "stock-new"):
            self.assertEqual(replay["sha256"][name], data["sha256"][name])
        previous = json.loads((BENCH / "adaptive/timing.json").read_text())
        reference = json.loads((BENCH / "adaptive/parity.json").read_text())
        for name, policy in (("private8", "stock"), ("borrowed16", "wide")):
            parity = self.load(name)
            self.assertEqual(parity["sha256"]["baseline"], reference["sha256"]["baseline"])
            self.assertEqual(parity["sha256"]["Akashi"], data["sha256"][policy + "-new"])
            self.assertEqual(previous["sha256"][name], data["sha256"][policy + "-old"])
            for field in ("inputs_sha256", "matches"):
                self.assertEqual(parity[field], reference[field])

    def test_reject_truncated_or_reordered_samples(self):
        samples = self.load("cpu")
        samples["trials"][0]["wire"]["count"] -= 1
        with self.assertRaisesRegex(ValueError, "response sample"):
            response_report.stages(samples)
        samples["trials"].pop()
        with self.assertRaisesRegex(ValueError, "rotation"):
            response_report.stages(samples)
        data = self.load("timing")
        data["trials"][-1]["seconds"].pop()
        with self.assertRaisesRegex(ValueError, "per-second"):
            response_report.http(data)
        data["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "reordered"):
            response_report.http(data)


class AdaptiveReads(unittest.TestCase):
    folder = BENCH / "adaptive"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_saved_experiments(self):
        fixed, events, mixed = self.load("timing"), self.load("io"), self.load("cycles")
        text = (self.folder / "README.md").read_text()
        self.assertTrue(fixed["adaptive"])
        self.assertIn(read_budget_report.render(fixed, events), text)
        self.assertIn(read_cycles.render(mixed), text)
        self.assertEqual(mixed["groups"], fixed["groups"])
        self.assertEqual(mixed["cores"], fixed["cores"])
        for app in read_budget_build.ADAPTIVE:
            self.assertEqual(fixed["sha256"][app], mixed["sha256"][app])
        parity = self.load("parity")
        self.assertEqual(parity["sha256"]["Akashi"], fixed["sha256"]["adaptive"])
        reference = json.loads((BENCH / "depth/parity.json").read_text())
        for field in ("matches", "inputs_sha256"):
            self.assertEqual(parity[field], reference[field])

    def test_incomplete_cycle_or_missing_latency(self):
        for edit in (lambda r: r.update(count=r["count"] + 1),
                     lambda r: r["step_p99_ns"].pop(),
                     lambda r: r["widths"].reverse(),
                     lambda r: r.update(outside_seconds=0)):
            mixed = self.load("cycles")
            edit(mixed["trials"][0])
            with self.assertRaisesRegex(ValueError, "cycle measurements"):
                read_cycles.render(mixed)
        mixed["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "cycle order"):
            read_cycles.render(mixed)

    def test_requested_and_received_bytes(self):
        prefix = 'read(8<TCP:[127.0.0.1:55000->127.0.0.1:42000]>, '
        lines = [prefix + '""..., 8192) = 8192', prefix + '""..., 16384) = 4432',
                 prefix + '0x7fff, 16384) = -1 EAGAIN', prefix + '"", 16384) = 0']
        self.assertEqual(adaptive_io.read_sizes(lines, 55000, 42000), [[8192, 8192], [16384, 4432]])
        self.assertEqual(adaptive_io.read_sizes(lines, 55000, 42001), [])
        with self.assertRaises(ValueError):
            adaptive_io.read_sizes([prefix + "incomplete"], 55000, 42000)

    def test_socket_cooldown_and_independence(self):
        def capture(reads):
            return dict(reads=reads, calls=dict(read=len(reads)), read_bytes=sum(n for _, n in reads))

        a = [[8192, 8192], [16384, 4432], [16384, 12624], [16384, 100],
             [16384, 100], [8192, 8192], [16384, 4432]]
        b = [[8192, 100], [8192, 8192], [16384, 4432]]
        peers = {"A": capture(a), "B": capture(b)}
        adaptive_io.validate(peers)
        for call in (b[0], a[2], a[4], a[5]):
            with self.subTest(call=call):
                old = call[0]
                call[0] = 24576 - old
                with self.assertRaisesRegex(ValueError, "read budget"):
                    adaptive_io.validate(peers)
                call[0] = old
        a.pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            adaptive_io.validate(peers)


class ReadBudget(unittest.TestCase):
    folder = BENCH / "read-budget"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_widen_changes_only_socket_budget(self):
        source = (BENCH.parent / "src/runtime.rt").read_text()
        wide = read_budget_build.widen(source)
        self.assertEqual(wide.count("READ_BUDGET"), 4)
        self.assertEqual(wide.count("http::CAPACITY"), source.count("http::CAPACITY"))
        with self.assertRaises(ValueError):
            read_budget_build.widen(source + "\nlet max = http::LIMIT;")

    def test_each_build_takes_each_position(self):
        groups = [("14", "8-13"), ("6", "0-5")]
        rows = list(read_budget.schedule(groups))
        self.assertEqual(len(rows), 136)
        for core, _ in groups:
            for depth in pipeline.DEPTHS:
                builds = [app for _, cpu, d, app, duration in rows if (cpu, d, duration) == (core, depth, 1)]
                for i in range(4):
                    self.assertCountEqual(builds[i::4], read_budget.BUILDS)
        sustained = [app for _, _, d, app, duration in rows if d == 32 and duration == 10]
        self.assertEqual(sustained, [*read_budget.BUILDS, *reversed(read_budget.BUILDS)])

    def test_saved_report_and_wire_equivalence(self):
        data = self.load("timing")
        report = read_budget_report.render(data, self.load("io"))
        self.assertIn(report, (self.folder / "README.md").read_text())
        reference = json.loads((BENCH / "depth/parity.json").read_text())
        for name in ("private16", "borrowed16"):
            parity = self.load(name)
            self.assertEqual(parity["sha256"]["Akashi"], data["sha256"][name])
            self.assertEqual(parity["inputs_sha256"], reference["inputs_sha256"])
            self.assertEqual(parity["matches"], reference["matches"])

    def test_one_slow_second_prevents_a_perfect_score(self):
        counts = [1_000_000] * 8 + [999_968, 1_000_032]
        self.assertEqual(sum(counts), 10_000_000)
        self.assertEqual(read_budget_report.hit_count(counts), 9)

    def test_window_and_rotation_audit(self):
        data, io = self.load("timing"), self.load("io")
        row = data["trials"][-1]
        row["seconds"][0] += 32
        with self.assertRaisesRegex(ValueError, "per-second"):
            read_budget_report.validate(data, io)
        row["seconds"][1] -= 32
        row["seconds"][0] -= 1
        row["seconds"][1] += 1
        with self.assertRaisesRegex(ValueError, "per-second"):
            read_budget_report.validate(data, io)
        data["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "reordered"):
            read_budget_report.validate(data, io)

    def test_resource_audit(self):
        data, io = self.load("timing"), self.load("io")
        io["sha256"]["borrowed16"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "executable"):
            read_budget_report.validate(data, io)
        io["sha256"] = data["sha256"]
        io["snapshots"][0]["responses"] -= 1
        with self.assertRaisesRegex(ValueError, "RSS"):
            read_budget_report.validate(data, io)
        io["servers"]["private8"]["32"]["read_bytes"] -= 1
        with self.assertRaisesRegex(ValueError, "wire sizes"):
            read_budget_report.validate(data, io)


class Pipeline(unittest.TestCase):
    folder = BENCH / "pipeline"

    def test_saved_runs(self):
        def load(name):
            return json.loads((self.folder / f"{name}.json").read_text())

        report = (self.folder / "README.md").read_text()
        main = load("trials")
        for name, trace in [("trials", "io"), ("flush", "flush-io")]:
            data, events = load(name), load(trace)
            self.assertIn(pipeline_report.render(data, events), report)
            for binary in ("Rust", "Akashi"):
                self.assertEqual(main["sha256"][binary], data["sha256"][binary])
            opts = data["options"]
            self.assertEqual((opts["clients"], opts["warm_ms"], opts["measure_ms"]), (32, 400, 1000))
            self.assertEqual((opts["cpu"], opts["clients_cpu"]), ("14", "8-13"))
            self.assertEqual(events["requests"], 128)
            for socket in events["servers"].values():
                self.assertEqual({entry["read_bytes"] for entry in socket.values()}, {50496})
            for d, sends in zip(pipeline.DEPTHS, (128, 32, 8, 8)):
                calls = events["servers"]["Akashi"][str(d)]["calls"]
                self.assertEqual(calls, {"read": sends, "sendto": sends})
            data["trials"][0]["count"] -= 1
            with self.assertRaisesRegex(ValueError, "measurements"):
                pipeline_report.validate(data, events)
        self.assertEqual([d for d in pipeline.PROBES if "Ohkami" in pipeline.eligible(main["probes"], d)], [1])
        main["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "rotation"):
            pipeline_report.validate(main, load("io"))

    def test_flush_orders(self):
        checks = {app: {str(d): [dict(error=None, completed=d)] * 3 for d in pipeline.PROBES}
                  for app in pipeline.FLUSH}
        trials = list(pipeline.schedule(checks, flush=True))
        for depth in pipeline.DEPTHS:
            orders = [tuple(app for r, d, app in trials if d == depth and r == i) for i in range(1, 7)]
            self.assertEqual(len(set(orders)), 6)
            for order in orders:
                self.assertCountEqual(order, pipeline.FLUSH)

    def test_socket_call_filter(self):
        peer = "5<TCP:[127.0.0.1:19200->127.0.0.1:34000]>"
        lines = [f"read({peer}, ..., 80) = 30", f"writev({peer}, [...], 2) = 45",
                 f"read({peer}, ..., 80) = -1 EAGAIN", f"read({peer}, ..., 80) = 0",
                 f'sendto({peer.replace("34000", "34001")}, ...) = 90']
        result = pipeline_io.decode(lines, 19200, 34000, 30, 45)
        self.assertEqual(result["calls"], {"read": 1, "writev": 1})
        self.assertEqual(result["retries"], 1)
        with self.assertRaisesRegex(ValueError, "incomplete socket trace"):
            pipeline_io.decode(lines, 19200, 34000, 30, 46)

    def test_rotation_after_incomplete_pipeline(self):
        checks = {app: {str(d): [dict(error=None, completed=d)] * 3 for d in pipeline.PROBES}
                  for app in pipeline.SERVERS}
        checks["Ohkami"]["4"][1] = dict(error="timeout", completed=1)
        trials = list(pipeline.schedule(checks))
        for depth in pipeline.DEPTHS:
            names = [app for _, d, app in trials if d == depth]
            expected = set(pipeline.SERVERS)
            if depth == 4:
                expected.remove("Ohkami")
            for i in range(len(expected)):
                self.assertCountEqual(names[i::len(expected)], expected)


class Transport(unittest.TestCase):
    folder = BENCH / "transport"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_experiments_apply_to_default_worker(self):
        for name in ("shared", "borrowed"):
            subprocess.run(["git", "apply", "--check", self.folder / f"{name}.patch"],
                           cwd=BENCH.parent, check=True)
        subprocess.run(["git", "apply", "--check", BENCH / "writes/direct.patch"],
                       cwd=BENCH.parent, check=True)

    def test_transport_reports_and_builds(self):
        report = (self.folder / "README.md").read_text()
        buffers = self.load("buffers")
        ids = buffers["sha256"]
        original = json.loads((BENCH / "pacing/servers.json").read_text())
        self.assertEqual(ids["base"], original["sha256"]["Akashi"])
        short = self.load("connect")
        self.assertEqual(short["sha256"], {name: ids[name] for name in ("base", "accept")})
        for data in (buffers, short):
            self.assertIn(transport_report.render(data), report)
        short["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "connection schedule"):
            transport_report.render(short)
        costs = self.load("costs")
        self.assertEqual((costs["sha256"]["baseline"], costs["sha256"]["Akashi"]),
                         (ids["base"], ids["shared"]))
        self.assertIn(render_cost(costs).strip(), report)
        for name, old, new in (("setup", "base", "accept"), ("paced", "base", "shared"),
                               ("base", "base", "shared"), ("accept", "accept", "shared")):
            data = self.load(name)
            self.assertEqual(data["sha256"], {"Akashi": ids[old], "candidate": ids[new],
                                               "Rust": costs["sha256"]["Rust"]})
            opts = data["options"]
            self.assertEqual((opts["rates"], opts["clients"], opts["rounds"]), ([10000, 30000], 256, 8))
            self.assertEqual((opts["cpu"], opts["clients_cpu"]), ("14", "8-13") if name == "paced" else ("6", "0-5"))
            self.assertIn(render_paced(data), report)

    def test_connection_rotation(self):
        self.assertEqual(list(connect.schedule(2, 8)), [(1, "base"), (1, "accept"), (2, "accept"), (2, "base")])
        for rounds, count in [(3, 8), (2, 7), (0, 4)]:
            with self.assertRaises(ValueError):
                list(connect.schedule(rounds, count))

    def test_borrowed_memory_and_builds(self):
        folder = BENCH / "borrowed"
        report = (folder / "README.md").read_text()
        data = json.loads((folder / "buffers.json").read_text())
        ids = data["sha256"]
        self.assertEqual(ids["accept"], self.load("buffers")["sha256"]["accept"])
        self.assertEqual(data["options"]["clients"], 1024)
        self.assertIn(transport_report.render(data), report)
        for name in ("parity", "costs"):
            capture = json.loads((folder / f"{name}.json").read_text())
            self.assertEqual(capture["sha256"]["Akashi"], ids["borrowed"])
            if name == "parity":
                reference = json.loads((BENCH / "depth/parity.json").read_text())
                self.assertEqual(capture["inputs_sha256"], reference["inputs_sha256"])
                self.assertEqual(capture["matches"], reference["matches"])
            else:
                self.assertEqual(capture["sha256"]["baseline"], ids["shared"])
                self.assertIn(render_cost(capture).strip(), report)
        data["options"]["borrowed"] = None
        with self.assertRaisesRegex(ValueError, "digest"):
            transport_report.render(data)

    def test_socket_setup_and_buffers(self):
        capture = self.load("buffers")
        self.assertIn("90.1%", transport_report.render(capture))
        self.assertEqual(capture["options"]["clients"], 1024)
        for name, ioctl, resizes in (("base", 32, 32), ("accept", 0, 32), ("shared", 0, 1)):
            bursts = capture["bursts"][name]
            self.assertEqual(bursts[0]["calls"].get("ioctl", 0), ioctl)
            for i, n in ((2, resizes), (6, 0)):
                self.assertEqual(sum(count for kind, size, count in bursts[i]["heap"]
                                     if kind == "resize" and size >= 1024), n)
        capture["bursts"]["base"][0]["calls"]["accept4"] -= 1
        with self.assertRaisesRegex(ValueError, "accept batch"):
            transport_report.render(capture)
        capture = self.load("buffers")
        capture["trials"][0]["responses"] -= 1
        with self.assertRaisesRegex(ValueError, "memory trial"):
            transport_report.render(capture)
        with self.assertRaises(ValueError):
            list(transport.schedule(5))


class Balance(unittest.TestCase):
    def test_join_epoll_to_client(self):
        tcp = ("header\n"
               "0: 0100007F:1234 0100007F:0011 01 - - - - - 100\n"
               "1: 0100007F:1234 0100007F:0022 01 - - - - - 200\n"
               "2: 0100007F:5678 0100007F:0033 01 - - - - - 300\n")
        pollers = ["tfd: 11 events: 19 ino:c8 sdev:a", "", "tfd: 12 events: 19 ino:64", "tfd: 3 ino:12c"]
        self.assertEqual(balance.match([17, 34], tcp, pollers, 0x1234), [2, 0])
        self.assertIsNone(balance.match([51], tcp, pollers, 0x1234))
        with self.assertRaises(ValueError):
            balance.match([17, 17], tcp, pollers, 0x1234)
        pollers[1] = pollers[2]
        with self.assertRaises(ValueError):
            balance.match([17], tcp, pollers, 0x1234)

    def test_case_distribution_after_partial_warmup(self):
        owners = [0, 0, 3, 2, 1, 2, 3, 0]
        lengths = [3, 11, 128, 1]
        for rotate in (True, False):
            for warm in (0, 3, 8, 27):
                requests, volume = [0] * 4, [0] * 4
                for i in range(warm, warm + 95):
                    owner = owners[i % len(owners)]
                    case = (i + (i // len(owners) if rotate else 0)) % len(lengths)
                    requests[owner] += 1
                    volume[owner] += lengths[case]
                self.assertEqual(balance_report.distribution(owners, warm, 95, lengths, rotate),
                                 (requests, volume))

    def test_paired_reports(self):
        root = BENCH / "balance"
        report = (root / "README.md").read_text()
        fixed, rotating, parity = [json.loads((root / f"{p}.json").read_text())
                                   for p in ("fixed", "rotating", "parity")]
        old = json.loads((BENCH / "pacing/servers.json").read_text())
        self.assertEqual(fixed["sha256"]["default"], old["sha256"]["Akashi"])
        self.assertEqual(fixed["sha256"]["least"], parity["sha256"]["Akashi"])
        self.assertEqual(fixed["sha256"], rotating["sha256"])
        reference = json.loads((BENCH / "single/parity.json").read_text())
        self.assertEqual(parity["matches"], reference["matches"])
        self.assertEqual(parity["inputs_sha256"], reference["inputs_sha256"])
        for data, rotate in ((fixed, False), (rotating, True)):
            opts = data["options"]
            self.assertEqual(opts["rates"], [30000, 90000])
            self.assertEqual((opts["clients"], opts["warm_ms"], opts["measure_ms"]), (256, 300, 1000))
            self.assertIs(opts["rotate_cases"], rotate)
            self.assertIn(balance_report.render(data), report)
        for field, value in (("owners", "4" * 256), ("tail_by_worker", [0]*4), ("worker_ns", [1]*3)):
            bad = [{**fixed["trials"][0], field: value}, *fixed["trials"][1:]]
            with self.assertRaises(ValueError):
                balance_report.render(dict(fixed, trials=bad))

    def test_balance_order(self):
        trials = list(balance.schedule(12, [1, 2]))
        self.assertCountEqual([(rate, app) for _, rate, app in trials[::4]],
                              [(r, a) for r in (1, 2) for a in balance.BUILDS] * 3)
        with self.assertRaises(ValueError):
            list(balance.schedule(6, [1, 2]))


class WorkerPlacement(unittest.TestCase):
    folder = BENCH / "affinity"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_affinity_rows_require_the_real_masks_and_balanced_order(self):
        timing = self.load("trials")
        affinity.validate(timing)
        self.assertEqual(len(timing["trials"]), 72)
        timing["trials"] = timing["trials"][:5]
        affinity.validate(timing, incomplete=True)
        with self.assertRaisesRegex(ValueError, "unbalanced"):
            affinity.validate(timing)
        pinned = timing["trials"][-1]
        for key, value in (("mode", "pool"), ("server_busy", pinned["server_ticks"]+1),
                           ("client_ticks", -1), ("wait_ns", -1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                affinity.validate(dict(timing, trials=timing["trials"][:-1]+[dict(pinned, **{key: value})]), incomplete=True)
        workers = pinned["placement"]
        for key, value in (("mask", workers[1]["mask"]), ("tid", workers[1]["tid"]), ("run_ns", -1)):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "worker"):
                affinity.check_workers(dict(placement=[dict(workers[0], **{key: value}), *workers[1:]]), "8-13", "pinned")

    def test_trace_requires_matching_binary_and_consistent_totals(self):
        timing, probes = self.load("trials"), self.load("probes")
        affinity_trace.validate(timing, probes)
        self.assertEqual(len(probes["trials"]), 16)
        with self.assertRaisesRegex(ValueError, "binaries"):
            affinity_trace.validate(timing, dict(probes, sha256=timing["sha256"]))
        r = probes["trials"][0]
        for section, field in (("wake", "queue"), ("wake", "marked"), ("wake", "pool_other"),
                               ("wake", "validate"), ("writes", "p50"), ("writes", "active")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "accounting"):
                item = dict(r[section], **{field: r["total_ns"]*1000})
                rows = [dict(r, **{section: item}), *probes["trials"][1:]]
                affinity_trace.validate(timing, dict(probes, trials=rows))

    def test_pinned_change_is_symmetric_in_the_two_control_labels(self):
        for a, b in ((2, 8), (8, 2)):
            self.assertEqual(affinity_report.relative([(a, b, 6)], float, True), (4, .5, 3, 0))
            self.assertEqual(affinity_report.relative([(a, b, 1)], float, False), (4, -.75, 3, 1))
        self.assertEqual(affinity_report.plot(self.load("trials")["trials"]), (self.folder / "controls.svg").read_text())
        report = (self.folder / "README.md").read_text()
        for section in affinity_report.tables(self.folder):
            self.assertIn(section, report)

    def test_each_cpu_sees_all_six_orders_and_balanced_servers(self):
        from itertools import permutations
        for core, _ in duel.GROUPS:
            plan = [(step[4], mode) for step, mode in affinity.schedule(duel.GROUPS) if step[2] == core]
            self.assertEqual(len(plan), 36)
            for app in duel.SERVERS:
                modes = [m for a, m in plan if a == app]
                self.assertCountEqual([tuple(modes[i:i+3]) for i in range(0, 18, 3)], permutations(affinity.MODES))
            for mode in affinity.MODES:
                servers = [a for a, m in plan if m == mode]
                self.assertCountEqual(servers[::2], list(duel.SERVERS)*3)

    def test_isolation_requires_sibling_coverage(self):
        settings = dict(cores={"2": {"siblings": "2,6"}, "3": {"siblings": "3,7"}}, isolation=[[2, 3], [6]])
        self.assertFalse(affinity.isolated(settings))
        settings["isolation"][1].append(7)
        self.assertTrue(affinity.isolated(settings))
        settings["isolation"][0].remove(2)
        self.assertFalse(affinity.isolated(settings))

    def test_unmarked_poll_and_overlapping_switches(self):
        spans = [[80, [[1, 70], [80, 100], [108, 119]]]]
        marks = [[80, [[20, 38, 55, 56, 60, 7, 1], [85, 0, 93, 95, 98, 9, 1], [110, 0, 109, 113, 115, 7, 1]]]]
        switches = {7: [(21, 35, True), (40, 44, False)], 9: [(25, 36, False)]}
        result = affinity_trace.wakeups(20, spans, marks, switches)
        self.assertEqual((result["n"], result["marked"]), (2, 1))
        self.assertEqual((result["notice"], result["queue"], result["unmarked"]), (18, 17, 8))
        self.assertEqual((result["pool_preempt"], result["pool_other"], result["other"]), (10, 0, 4))
        with self.assertRaisesRegex(ValueError, "missing client"):
            affinity_trace.wakeups(20, spans, marks, {7: switches[7]})
        with self.assertRaisesRegex(ValueError, "sequence"):
            affinity_trace.intersect({7: switches[7][::-1]})

    def test_write_times_clip_only_the_intersecting_switches(self):
        calls = b"".join(duel_trace.EVENT.pack(123, 1, 2, 3, 4, 5, a, b)
                         for a, b in [(10, 30), (40, 50), (60, 75)])
        result = affinity_trace.writes(calls, [(4, 17, True), (27, 44, False)])
        self.assertEqual(result, dict(wall=45, active=31, p50=10, p99=15))


class SingleDuel(unittest.TestCase):
    folder = BENCH / "duel"

    def load(self, stem):
        return json.loads((self.folder / f"{stem}.json").read_text())

    def test_adjacent_pairs_reverse_order_within_each_placement(self):
        from itertools import permutations
        data = self.load("trials")
        duel.validate(data)
        rows = data["trials"]
        self.assertEqual(len(rows), 72)
        for core, _ in data["groups"]:
            first = [r for r in rows[::2] if r["core"] == core]
            self.assertCountEqual([tuple(r["driver"] for r in first[i:i+3]) for i in range(0, 18, 3)],
                                  permutations(drivers.DRIVERS))
            for driver in drivers.DRIVERS:
                self.assertCountEqual([r["app"] for r in first if r["driver"] == driver], list(duel.SERVERS)*3)
        for a, b in zip(rows[::2], rows[1::2]):
            for k in ("round", "core", "driver"):
                self.assertEqual(a[k], b[k])
            self.assertNotEqual(a["app"], b["app"])
        duel.validate(dict(data, trials=rows[:7]), partial=True)
        for key, value in (("wait_ns", -1), ("slices", 0), ("app", "Ohkami"), ("percent", 95)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                duel.validate(dict(data, trials=[dict(rows[0], **{key: value})]), partial=True)

    def test_paired_medians_and_plot(self):
        pairs = [dict(app=name, value=value) for name, value in
                 [("Akashi", 8), ("Ohkami", 4), ("Ohkami", 20), ("Akashi", 10)]]
        self.assertEqual(duel_report.comparison(pairs, lambda r: r["value"]), (9, 12, 0.25, "1/2"))
        self.assertEqual(duel_report.chart(self.load("trials")), (self.folder / "pairs.svg").read_text())
        report = (self.folder / "README.md").read_text()
        for table in duel_report.tables(self.folder):
            self.assertIn(table, report)

    def test_paced_rotation_and_one_outstanding_post(self):
        timing, data = self.load("trials"), self.load("paced")
        duel_paced.validate(timing, data)
        self.assertEqual(len(data["trials"]), 32)
        for key, value in (("rotate_cases", False), ("window", 2), ("count", 4), ("rate", 80000)):
            row = data["trials"][0]
            with self.subTest(key=key), self.assertRaises(ValueError):
                duel_paced.validate(timing, dict(data, trials=[dict(row, **{key: value}), *data["trials"][1:]]))

    def test_checked_trace_and_overlapping_costs(self):
        timing, data = self.load("trials"), self.load("probes")
        duel_trace.validate(timing, data)
        self.assertEqual(len(data["trials"]), 16)
        row = data["trials"][0]
        for key in ("prior_ns", "prior_write_ns", "to_poll_ns", "majority", "n", "total_ns"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                duel_trace.validate(timing, dict(data, trials=[dict(row, **{key: row["total_ns"]+1}), *data["trials"][1:]]))
        with self.assertRaisesRegex(ValueError, "binaries"):
            duel_trace.validate(timing, dict(data, sha256=timing["sha256"]))

    def test_before_read_clips_prior_work_and_excludes_switches(self):
        service = [(5, 20, 30), (40, 50, 60), (70, 80, 90)]
        tail = [((10, 70), 0, 0), ((58, 70), 0, 0)]
        events = [(15, 25, True), (27, 44, False)]
        self.assertEqual(duel_trace.preceding(service, tail, events, [25, 44]), [11, 14])

    def test_per_socket_join_uses_arrival_even_if_write_returns_later(self):
        client = dict(count=32, elapsed_ns=10**9, percent=0, seconds=[0], outside_seconds=32, batch=None,
                      single=dict(depth=1, socket_batches=[1]*32, count=32, p50_ns=80, p99_ns=80,
                                  p999_ns=80, max_ns=80))
        spans, receipts, records = [], [], []
        for i in range(32):
            t, port = 100*i+10, 10000+i
            spans.append([port, [[t, t+80]]])
            receipts.append([port, [[t+60, 0, t+65, t+70, t+75, 1, 1]]])
            records.append(duel_trace.EVENT.pack(port, t+10, t+20, t+30, t+35, t+40, t+45, t+85))
        events = [[10, 17, True]]
        row = duel_trace.join(client, b"".join(records),
                              spans[::-1], receipts[::-1], events)
        self.assertEqual((row["n"], row["cutoff_ns"], row["total_ns"]), (32, 80, 32*80))
        self.assertEqual(row["stages"]["deliver"]["wall"], 32*15)
        self.assertEqual(row["stages"]["before_read"]["preempt"], 7)
        self.assertEqual((row["write_median_ns"], row["to_poll_ns"]), (40, 32*5))
        for bad in (records[:-1], records[1:]+records[:1], records[:1]*32):
            with self.assertRaises(ValueError):
                duel_trace.join(client, b"".join(bad), spans, receipts, events)
        receipts[0][1][0][0] = 42
        with self.assertRaisesRegex(ValueError, "chronology"):
            duel_trace.join(client, b"".join(records), spans, receipts, events)


class DriverComparison(unittest.TestCase):
    groups = [["14", "8-13"], ["6", "0-5"]]

    folder = BENCH / "drivers"

    def load(self, stem="trials"):
        return json.loads((self.folder / (stem + ".json")).read_text())

    def test_checkpoint_and_recorded_progress(self):
        data = self.load()
        drivers.validate(data)
        self.assertEqual(len(data["trials"]), 219)
        self.assertEqual(len(pipeline.eligible(data["probes"], 1)), 6)
        self.assertEqual(set(drivers.APPS)-set(pipeline.eligible(data["probes"], 8)), {"Ohkami"})
        data["trials"] = data["trials"][:17]
        drivers.validate(data, partial=True)
        with self.assertRaisesRegex(ValueError, "unbalanced"):
            drivers.validate(data)
        for key, value in (("client_ns", 0), ("cpu_ns", -1), ("workers", 1), ("load1", -1),
                           ("port", 9999), ("driver", "unknown")):
            broken = dict(data, trials=[{**data["trials"][0], key: value}])
            with self.subTest(key=key), self.assertRaises(ValueError):
                drivers.validate(broken, partial=True)
        data["trials"][0]["batch"]["socket_batches"][0] += 1
        with self.assertRaisesRegex(ValueError, "socket progress"):
            drivers.validate(data, partial=True)

    def test_nodelay_keeps_the_same_binary_and_reverses_positions(self):
        main, ctrl = self.load(), self.load("nodelay")
        driver_nodelay.audit(main, ctrl)
        self.assertEqual(len(ctrl["trials"]), 18)
        for driver in drivers.DRIVERS:
            orders = [[r["app"] for r in ctrl["trials"] if r["core"] == core and r["driver"] == driver]
                      for core, _ in self.groups]
            self.assertEqual(orders[0], orders[1][::-1])
            self.assertCountEqual(orders[0], ["Axum", "Axum-ND", "Akashi"])
        ctrl["sha256"]["Axum-ND"] = main["sha256"]["Akashi"]
        with self.assertRaisesRegex(ValueError, "differ"):
            driver_nodelay.audit(main, ctrl)

    def test_reproduce_driver_tables_and_figure(self):
        from xml.etree import ElementTree
        main = self.load()
        text = (self.folder / "README.md").read_text()
        for part in driver_report.tables(main, self.load("nodelay")):
            self.assertIn(part, text)
        _, groups = driver_report.cells(main)
        self.assertEqual(driver_report.totals(groups, 0), (18, 16, 7))
        self.assertEqual(driver_report.totals(groups, 95), (15, 15, 11))
        svg = driver_report.chart(main)
        ElementTree.fromstring(svg)
        self.assertEqual(svg, (self.folder / "comparison.svg").read_text())

    def test_rotation_with_an_incompatible_pipeline(self):
        from itertools import permutations
        probes = {app: {str(d): [dict(completed=d, error=None) for _ in range(3)] for d in (1, 8)}
                  for app in drivers.APPS}
        probes["Ohkami"]["8"][0] = dict(completed=1, error="timeout")
        plan = list(drivers.schedule(self.groups, probes))
        self.assertEqual(len(plan), 36 + 6*6*3 + 5*5*3)
        for cpu, _ in self.groups:
            orders = [tuple(d for phase, i, c, _, _, d in plan if phase == "calibration" and c == cpu and i == j)
                      for j in range(1, 7)]
            self.assertCountEqual(orders, permutations(drivers.DRIVERS))
        for share in (0, 95):
            expected = set(drivers.APPS) - ({"Ohkami"} if share else set())
            for driver in drivers.DRIVERS:
                rotations = [[app for phase, i, _, p, app, d in plan
                              if phase == "comparison" and i == j and share == p and d == driver]
                             for j in range(1, len(expected)+1)]
                for order in [*rotations, *zip(*rotations)]:
                    self.assertCountEqual(order, expected)
        self.assertEqual({r[2] for r in plan if r[0] == "comparison" and r[1] == 1}, {"14"})

    def test_matched_changes_and_strict_wins(self):
        reference = {1: 10, 2: 20, 3: 50}
        rows = {3: 50, 1: 20, 2: 30}
        metric = lambda v: v
        self.assertEqual(driver_report.change(rows, reference, metric), .5)
        ranking = dict(a=rows, b=reference, c={1: 12, 2: 31, 3: 35})
        self.assertEqual(driver_report.wins(ranking, "a", metric), 1)
        self.assertEqual(driver_report.wins(ranking, "b", metric, lower=True), 2)
        del rows[2]
        with self.assertRaisesRegex(ValueError, "unmatched"):
            driver_report.change(rows, reference, metric)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            driver_report.wins(ranking, "b", metric)


class ReceivePhases(unittest.TestCase):
    folder = BENCH / "receive"

    def observations(self):
        return json.loads((self.folder / "observations.json").read_text())

    def test_require_worker_names_when_counting_pool_time(self):
        text = """tokio-rt-worker 51 [-01] 2.000000001: PERF_RECORD_SWITCH OUT preempt
akashi-load 52 [-01] 2.000000002: PERF_RECORD_SWITCH IN
tokio-rt-worker 51 [-01] 2.000000003: PERF_RECORD_SWITCH IN"""
        self.assertEqual(receive_capture.thread_switches(text, workers_only=True),
                         {51: [(2000000001, 2000000003, True)]})

    def test_reject_inconsistent_measurements(self):
        for change in ("notice", "queue", "pool_off", "pool_preempt", "preempt", "marked", "n"):
            data = self.observations()
            group = data["trials"][0]["tail"]
            group[change] += group["elapsed"]
            with self.subTest(change=change), self.assertRaises(ValueError):
                receive_report.validate(data)
        data = self.observations()
        data["trials"][:2] = data["trials"][:2][::-1]
        with self.assertRaisesRegex(ValueError, "order"):
            receive_report.validate(data)

    def test_reverse_instrumentation_order_and_partition(self):
        data = self.observations()
        receive_report.validate(data)
        rows = data["trials"]
        self.assertEqual(len(rows), 32)
        for app in turns.BUILDS:
            for core, _ in data["groups"]:
                modes = [r["enabled"] for r in rows if r["app"] == app and r["core"] == core]
                self.assertIn(modes, ([True, False, False, True], [False, True, True, False]))
        detail = [r for r in rows if r["enabled"]]
        tail = receive_report.pool(detail)
        self.assertEqual((tail["n"], tail["by_end"], tail["marked"]), (402, 402, 402))
        self.assertEqual(sum(tail[s] for s in receive_join.STAGES), tail["receive"])
        self.assertEqual(receive_report.pool(rows, "all")["n"], 802352)

    def test_published_receive_tables(self):
        from xml.etree import ElementTree
        data = self.observations()
        text = (self.folder / "README.md").read_text()
        for section in receive_report.tables(data):
            self.assertIn(section, text)
        svg = receive_report.chart(data)
        ElementTree.fromstring(svg)
        self.assertEqual(svg, (self.folder / "pairs.svg").read_text())

    def test_clip_overlapping_delivery_and_wake(self):
        table = {7: ([(29, 34, True), (36, 60, False)], [34, 60])}
        for end, expected, switches in (
            (15, [5, 10, 10, 0, 6, 4], (4, 4)),
            (25, [0, 5, 10, 0, 6, 4], (4, 4)),
            (35, [0, 0, 5, 0, 6, 4], (0, 4)),
            (55, [0]*6, (0, 0)),
        ):
            marks = [20, 30, 40, 44, 46, 7, 2]
            result = receive_join.partition(1, 50, 10, end, marks, table, ([], []))
            self.assertEqual([result[k] for k in receive_join.STAGES], expected)
            self.assertEqual((result["preempt"], result["other"]), switches)
            self.assertEqual((result["split"], result["marked"], result["wire"]), (1, 1, 10))

    def test_ready_reads_and_racing_notifications_remain_unattributed(self):
        table = {7: ([], [])}
        for wake in (0, 15, 43):
            result = receive_join.partition(1, 50, 10, 25, [20, wake, 40, 44, 46, 7, 1], table, ([], []))
            self.assertEqual((result["notice"], result["queue"], result["unmarked"]), (0, 0, 15))
        for marks in ([9, 30, 40, 44, 46, 7, 1], [20, 30, 40, 44, 46, 8, 1],
                      [20, 30, 40, 44, 46, 7, 0], [20, 30, 40, 44, 43, 7, 1]):
            with self.assertRaises(ValueError):
                receive_join.partition(1, 50, 10, 25, marks, table, ([], []))

    def test_all_workers_off_cpu_requires_simultaneous_switch_intervals(self):
        workers = {7: ([(10, 30, False), (35, 45, True)], [30, 45]),
                   8: ([(20, 40, False)], [40])}
        pool = receive_join.pool_intervals(workers)
        self.assertEqual(pool, ([(20, 30, False), (35, 40, True)], [30, 40]))
        result = receive_join.partition(1, 70, 10, 15, [20, 38, 55, 56, 60, 7, 1], workers, pool)
        self.assertEqual((result["pool_preempt"], result["pool_other"]), (3, 10))
        self.assertEqual(result["preempt"], 7)

    def test_interleaved_switches_by_thread(self):
        events = """worker 5 [-01] 1.000000001: PERF_RECORD_SWITCH OUT preempt
worker 6 [-01] 1.000000002: PERF_RECORD_SWITCH OUT
worker 5 [-01] 1.000000003: PERF_RECORD_SWITCH IN
worker 6 [-01] 1.000000004: PERF_RECORD_SWITCH IN"""
        self.assertEqual(receive_capture.thread_switches(events),
                         {5: [(1000000001, 1000000003, True)], 6: [(1000000002, 1000000004, False)]})
        with self.assertRaises(ValueError):
            receive_capture.thread_switches(events + "\nPERF_RECORD_LOST")


class TurnWaiting(unittest.TestCase):
    def load(self, key):
        return json.loads((BENCH / "turn-wait" / f"{key}.json").read_text())

    def test_warm_and_measured_windows_stay_distinct(self):
        timing = self.load("trials")
        self.assertEqual(len(timing["trials"]), 32)
        self.assertEqual(timing["sha256"], json.loads((BENCH / "turns/trials.json").read_text())["sha256"])
        turn_wait.audit(timing)
        with self.assertRaises(ValueError):
            mixed.audit_mix(timing["trials"][0], 95)
        windows = timing["trials"][0]["seconds"]
        windows[0] += windows.pop()
        with self.assertRaisesRegex(ValueError, "mix or drain"):
            turn_wait.audit(timing)

    def test_control_uses_the_same_servers_and_opposite_siblings(self):
        timing, control, trace = (self.load(k) for k in ("trials", "pressure", "observations"))
        self.assertEqual(len(control["trials"]), 16)
        turn_wait.audit(control, control=True)
        for core, _ in control["groups"]:
            order = [r["app"] for r in control["trials"] if r["core"] == core]
            self.assertEqual(order[::2].count("wide"), 2)
            self.assertEqual(order[1::2].count("wide"), 2)
        row = control["trials"][0]
        row["busy_cpu"] = int(row["core"])
        with self.assertRaisesRegex(ValueError, "placement"):
            turn_wait.audit(control, control=True)
        control = self.load("pressure")
        control["sha256"]["Rust"] = "0"*64
        with self.assertRaisesRegex(ValueError, "different"):
            turn_wait_report.tables(timing, control, trace)

    def test_timeline_durations_and_switch_intersections(self):
        timing, trace = self.load("trials"), self.load("observations")
        turn_wait_trace.validate(timing, trace)
        rows = trace["observations"]
        self.assertEqual(len(rows), 16)
        pooled = turn_wait_report.pool(rows)
        self.assertEqual((pooled["n"], pooled["majority"]), (635, 202))
        self.assertAlmostEqual(sum(pooled["wall"]), 1)
        stage = rows[0]["stages"]["before"]
        stage["preempt"] = stage["wall"]+1
        with self.assertRaisesRegex(ValueError, "phase overlap"):
            turn_wait_trace.validate(timing, trace)

    def test_published_wait_results(self):
        from xml.etree import ElementTree
        inputs = [self.load(k) for k in ("trials", "pressure", "observations")]
        folder = BENCH / "turn-wait"
        text = (folder / "README.md").read_text()
        for table in turn_wait_report.tables(*inputs):
            self.assertIn(table, text)
        svg = turn_wait_report.chart(inputs[-1])
        ElementTree.fromstring(svg)
        self.assertEqual(svg, (folder / "phases.svg").read_text())
        for run, expected in zip(inputs, (True, False)):
            for group in turn_wait_report.groups(run).values():
                self.assertEqual(turn_report.compare(group["wide"], group["two"]).passes(), expected)

    def test_clip_poll_and_response_to_client_interval(self):
        events = [(5, 15, True), (19, 23, False), (42, 56, True)]
        ends = [end for _, end, _ in events]
        ns, spans = turn_wait_trace.split(10, 50, 16, 20, 30, 40, events, ends)
        self.assertEqual(ns, 40)
        self.assertEqual(spans, [(6, 5, 0), (4, 0, 1), (10, 0, 3), (10, 0, 0), (10, 8, 0)])
        _, clipped = turn_wait_trace.split(10, 50, 1, 20, 30, 60, events, ends)
        self.assertEqual(clipped, [(0, 0, 0), (10, 5, 1), (10, 0, 3), (20, 8, 0), (0, 0, 0)])
        with self.assertRaises(ValueError):
            turn_wait_trace.split(21, 50, 1, 20, 30, 60, events, ends)

    def test_include_ties_and_exclude_preemption_after_callback_from_majority(self):
        def row(duration, interval):
            return turn_wait_trace.split(1, duration+1, 2, 4, 6, 9, [interval], [interval[1]])
        rows = [row(8, (2, 3, False))]*1998 + [row(14, (1, 8, True)), row(14, (9, 15, True))]
        summary = turn_wait_trace.aggregate(rows)
        self.assertEqual((summary["cutoff"], summary["n"], summary["majority"]), (14, 2, 1))
        self.assertEqual(sum(s["wall"] for s in summary["stages"].values()), 28)
        self.assertEqual(summary["stages"]["receive"]["preempt"], 6)

    def test_worker_record_chronology(self):
        header = struct.pack("<Q", 32)
        pack = turn_trace.EVENT.pack
        first = header + pack(1234, 1, 10, 11, 15, 0, 1, 0)
        valid = first + pack(2345, 1, 10, 16, 19, 0, 4, 1)
        ports = {1234: 0, 2345: 1}
        self.assertEqual(list(turn_wait_trace.callbacks(valid, ports))[-1], (10, 1, 0, 4, 6, 3, 1, 1))
        for bad in (first[:-1], first + pack(3456, 1, 10, 16, 20, 0, 1, 0),
                    first + pack(2345, 2, 10, 16, 19, 0, 1, 0), first + pack(2345, 14, 17, 19, 20, 0, 1, 0)):
            with self.assertRaises(ValueError):
                list(turn_wait_trace.callbacks(bad, ports))


class CallbackBudget(unittest.TestCase):
    folder = BENCH / "turns"
    groups = [["14", "8-13"], ["6", "0-5"]]

    def load(self, stem):
        return json.loads((self.folder / (stem + ".json")).read_text())

    def test_rotation_balances_positions_and_predecessors(self):
        from itertools import permutations
        plan = list(turns.schedule(self.groups))
        self.assertEqual(len(plan), 160)
        for p in (0, 75, 90, 95, 100):
            orders = {}
            for core, _ in self.groups:
                runs = [[a for i, c, share, a in plan if i == r and c == core and share == p]
                        for r in range(1, 5)]
                for position in zip(*runs):
                    self.assertCountEqual(position, turns.BUILDS.keys())
                self.assertCountEqual([pair for run in runs for pair in zip(run, run[1:])],
                                      permutations(turns.BUILDS, 2))
                orders[core] = runs
            self.assertEqual(orders["6"], [run[::-1] for run in orders["14"]])

    def test_paired_thresholds_and_matching(self):
        from dataclasses import replace
        result = turn_report.Result(.95, 1, .95, 3, 1.05)
        self.assertTrue(result.passes())
        for change in (dict(throughput=.949), dict(single=.951), dict(wins=2), dict(batch=1.051)):
            self.assertFalse(replace(result, **change).passes())

        def row(n):
            return dict(single={"p999_ns": n}, batch={"p999_ns": n}, count=n, elapsed_ns=1, cpu_ns=n)

        base = {i: row(i*100) for i in range(1, 5)}
        candidate = {i: row(i*(100 if i == 2 else 90)) for i in reversed(base)}
        self.assertEqual(turn_report.compare(base, candidate), turn_report.Result(.9, 1, .9, 3, .9))
        del candidate[4]
        with self.assertRaisesRegex(ValueError, "matched"):
            turn_report.compare(base, candidate)

    def test_replay_continuations_and_detect_bad_offsets(self):
        self.assertEqual(turn_trace.cycle(50), [1]*8 + [8])
        client = dict(single=dict(socket_batches=[8, 1] + [0]*30),
                      batch=dict(socket_batches=[1] + [0]*31))
        start = [(i, 0, 0, 1, 10, 10, 5, 0) for i in range(1, 9)]
        first = (9, 0, 0, 4, 10, 10, 5, 1)
        single = (9, 1, 0, 1, 30, 10, 0, 0)
        last = (9, 0, 4608, 4, 50, 10, 5, 0)
        result = turn_trace.summarize(start + [first, single, last], 50, 4, client)
        self.assertEqual((result["resumed"], result["zero_cpu"]), (1, 1))
        self.assertEqual(result["preceding"]["total"], 5)
        self.assertEqual(result["delay"]["clear"]["n"], 8)
        self.assertEqual(result["delay"]["behind"]["total"], 30)
        for end in ([], [(10, *last[1:])], [(9, 0, 4096, *last[3:])], [(9, 1, *last[2:])],
                    [(9, 0, 4608, 5, 50, 10, 5, 0)], [(9, 0, 4608, 4, 39, 10, 5, 0)]):
            with self.subTest(end=end), self.assertRaises(ValueError):
                turn_trace.summarize(start + [first, single] + end, 50, 4, client)

    def test_batch_suffix_of_one_still_delays_another_socket(self):
        client = dict(single=dict(socket_batches=[8, 1] + [0]*30),
                      batch=dict(socket_batches=[1] + [0]*31))
        events = [(i, 0, 0, 1, 10, 10, 5, 0) for i in range(1, 9)]
        events.extend([(9, 0, 0, 7, 10, 10, 8, 0), (10, 0, 0, 1, 10, 10, 3, 0),
                       (10, 1, 0, 1, 25, 10, 4, 0)])
        result = turn_trace.summarize(events, 50, 0, client)
        self.assertEqual(result["preceding"]["total"], 3)
        self.assertEqual(result["delay"]["all"]["n"], 9)
        self.assertEqual(result["cpu"]["1"]["n"], 10)

    def test_inconsistent_traces_are_rejected(self):
        data = self.load("trials")
        for change in (dict(resumed=1), dict(zero_cpu=-1), dict(cpu={}), dict(core="6")):
            trace = self.load("observations")
            trace["observations"][0].update(change)
            with self.assertRaises(ValueError):
                turn_trace.validate(data, trace)
        trace = self.load("observations")
        trace["observations"][0]["delay"]["behind"]["total"] += 1
        with self.assertRaises(ValueError):
            turn_trace.validate(data, trace)
        trace["sha256"]["stock"] = data["sha256"]["stock"]
        with self.assertRaisesRegex(ValueError, "builds"):
            turn_trace.validate(data, trace)

    def test_published_tables_and_chart(self):
        from xml.etree import ElementTree
        data, trace = self.load("trials"), self.load("observations")
        text = (self.folder / "README.md").read_text()
        for section in turn_report.tables(data, trace):
            self.assertIn(section, text)
        svg = turn_report.chart(data)
        ElementTree.fromstring(svg)
        self.assertEqual(svg, (self.folder / "comparison.svg").read_text())

    def test_recorded_results(self):
        data, trace = self.load("trials"), self.load("observations")
        turn_trace.validate(data, trace)
        self.assertEqual((len(data["trials"]), len(trace["observations"])), (160, 24))
        for name in ("two", "four"):
            check = self.load(name)
            self.assertEqual(check["sha256"]["Akashi"], data["sha256"][name])
            self.assertEqual(check["matches"], {"201": 765, "400": 14157})
        self.assertEqual(self.load("two")["inputs_sha256"], self.load("four")["inputs_sha256"])
        for r in trace["observations"]:
            cap = turns.BUILDS[r["app"]][1]
            batches = r["client"]["batch"]["count"] // 8
            self.assertEqual(r["resumed"], (8//cap-1)*batches if cap else 0)
        groups = turn_report.cells(data)
        passed = {(p, core, name) for (p, core), g in groups.items() if p in turn_trace.MIXES
                  for name in ("two", "four") if turn_report.compare(g["wide"], g[name]).passes()}
        self.assertEqual(passed, {(90, "6", "two"), (90, "6", "four"), (95, "14", "four")})


class MixedTraffic(unittest.TestCase):
    groups = [["14", "8-13"], ["6", "0-5"]]

    def test_reject_incompatible_checkpoint_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "trials.json"
            out.write_text(json.dumps(dict(revision="previous", groups=[])))
            with patch.object(mixed, "git"), patch.object(mixed, "hashes"), patch.object(mixed, "topology"):
                with self.assertRaisesRegex(ValueError, "incompatible"):
                    mixed.collect(self.groups, {}, out, mixed.schedule, mixed.BUDGETS)

    def test_eight_distinct_equal_width_posts(self):
        cases = mixed.cases()
        self.assertEqual(len(cases), 8)
        self.assertEqual(len({r["Body"] for r in cases}), 8)
        for case in cases:
            self.assertEqual(len(pipeline.request(65535, case)), 1152)
            self.assertEqual(json.loads(case["JSON"])["title"], json.loads(case["Body"])["title"])

    def test_mixed_order_balances_both_references(self):
        from itertools import permutations
        plan = list(mixed.schedule(self.groups))
        self.assertEqual(len(plan), 288)
        for p in (0, 10, 25, 50, 75, 90, 95, 100):
            for core, _ in self.groups:
                names = [a for _, cpu, share, a in plan if core == cpu and p == share]
                orders = [tuple(names[j:j+3]) for j in range(0, len(names), 3)]
                self.assertCountEqual(orders, permutations(("stock", "wide", "repeat")))

    def test_checks_require_both_tails_and_sustained_gain(self):
        from dataclasses import replace
        f = mixed_report.Finding(1.05, 5, 1.00, 0.91, 1.05, 1.05)
        self.assertEqual(f.misses(), [])
        for change, failure in ((dict(throughput=1.049), "gain"), (dict(wins=4), "wins"),
                                (dict(p99=1.051), "p99"), (dict(p999=1.051), "p99.9")):
            self.assertEqual(replace(f, **change).misses(), [failure])
        threshold = mixed_report.threshold
        self.assertEqual(threshold({90: True, 95: True, 100: True}), 90)
        self.assertEqual(threshold({75: True, 90: True, 100: True}), 100)
        self.assertIsNone(threshold({90: True, 95: True, 100: False}))
        self.assertEqual(threshold(dict.fromkeys(mixed.SHARES, True)), 0)

    def test_compare_matches_rounds_and_takes_the_worst_class(self):
        def trial(n, single=100, batch=200):
            return dict(count=n, elapsed_ns=1000, cpu_ns=500, syscr=60,
                        single=dict(p99_ns=single, p999_ns=150), batch=dict(p99_ns=180, p999_ns=batch))

        cell = {"stock": {i: trial(100*i) for i in range(1, 7)},
                "repeat": {i: trial(110*i) for i in range(1, 7)},
                "wide": {i: trial(112*i, 108, 250) for i in range(6, 0, -1)}}
        aa, worst, missed = mixed_report.assess(cell)
        self.assertAlmostEqual(aa, 1.1)
        self.assertAlmostEqual(worst.throughput, 112/110)
        self.assertEqual((worst.wins, worst.p99, worst.p999), (6, 1.08, 1.25))
        self.assertCountEqual(missed, ["gain", "control", "p99", "p99.9"])
        del cell["wide"][1]
        with self.assertRaisesRegex(ValueError, "matched"):
            mixed_report.assess(cell)

    def test_exact_share_must_hold_on_every_socket(self):
        def group(depth, writes):
            return dict(depth=depth, count=depth*sum(writes), socket_batches=writes,
                        p50_ns=1, p99_ns=2, p999_ns=3, max_ns=4)
        row = dict(percent=50, count=1024, single=group(1, [16]*32), batch=group(8, [2]*32),
                   seconds=[992], outside_seconds=32, elapsed_ns=10**9)
        mixed.audit_mix(row, 50)
        # The global mix remains exact while two sockets violate the schedule.
        uneven = group(8, [1, 3] + [2]*30)
        for change in (dict(batch=uneven), dict(batch=None), dict(percent=0), dict(count=1025),
                       dict(seconds=[993], outside_seconds=31), dict(seconds=[511], outside_seconds=513),
                       dict(single=dict(row["single"], p999_ns=5))):
            with self.assertRaises(ValueError):
                mixed.audit_mix({**row, **change}, 50)


    folder = BENCH / "mixed"

    def load(self, name="trials"):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_replay_boundaries_and_counters(self):
        data = self.load()
        first, *rest = data["trials"]
        prefix = dict(data, trials=[first])
        mixed.audit(prefix, partial=True)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            mixed.audit(prefix)
        for changes in (dict(resumes=[0]), dict(resumes=[2]), dict(resumes=[1, 1]),
                        dict(trials=rest[:1]), dict(depth=7)):
            with self.assertRaises(ValueError):
                mixed.audit({**prefix, **changes}, partial=True)
        for change in (dict(cpu_ns=0), dict(syscr=1), dict(wait_ns=-1), dict(rchar=first["rchar"]-1),
                       dict(batch=first["single"]), dict(elapsed_ns=999999999)):
            with self.assertRaises(ValueError):
                mixed.audit(dict(prefix, trials=[{**first, **change}]), partial=True)

    def test_independent_counters_and_binary_identity(self):
        data, counters = self.load(), self.load("probes")
        previous = json.loads((BENCH / "socket-batch/trials.json").read_text())
        for name in ("stock", "wide"):
            self.assertEqual(data["sha256"][name], previous["sha256"][name])
        result = mixed_probe.render(data, counters)
        self.assertIn(result, (self.folder / "README.md").read_text())
        for row in counters["observations"]:
            batches, remainder = divmod(row["count"] * row["percent"], 800)
            self.assertEqual(remainder, 0)
            singles = row["count"] - 8 * batches
            calls = singles + (2 if row["app"] == "stock" else 1) * batches
            self.assertEqual((sum(row["reads"]), row["writes"]), (calls, calls))
        first, *rest = counters["observations"]
        for change in (dict(incoming=first["incoming"]+1), dict(writes=0), dict(clients=1),
                       dict(reads=first["reads"][1:]), dict(percent=100)):
            with self.assertRaises(ValueError):
                mixed_probe.render(data, dict(counters, observations=[{**first, **change}, *rest]))

    def test_reproduce_every_row_and_point(self):
        from xml.etree import ElementTree
        data = self.load()
        self.assertEqual(len(data["trials"]), 288)
        report = (self.folder / "README.md").read_text()
        for table in mixed_report.tables(data):
            self.assertIn(table, report)
        chart = mixed_report.chart(data)
        self.assertEqual(chart, (self.folder / "comparison.svg").read_text())
        labels = list(ElementTree.fromstring(chart).iter("{http://www.w3.org/2000/svg}title"))
        self.assertEqual(len(labels), 1 + 3 + 2*3*(8+7+7))
        for r in data["trials"]:
            singles = sum(r["single"]["socket_batches"]) if r["single"] else 0
            batches = sum(r["batch"]["socket_batches"]) if r["batch"] else 0
            self.assertEqual(singles + 8*batches, r["count"])
            self.assertEqual(800*batches, r["percent"]*r["count"])

    def test_published_mixed_traffic_decision(self):
        data = self.load()
        self.assertEqual(sum(r["count"] for r in data["trials"]), 108_922_186)
        cells = mixed_report.by_cell(data)
        passing = set()
        fast = set()
        for key, group in cells.items():
            _, finding, misses = mixed_report.assess(group)
            if not misses:
                passing.add(key)
            if finding.throughput >= 1.05 and finding.wins >= 5:
                fast.add(key)
        self.assertEqual(passing, {(100, "14")})
        self.assertEqual(fast, {(75, "6")} | {(p, c) for p in (90, 95, 100) for c in ("14", "6")})
        self.assertEqual({p for p in mixed.SHARES if all((p, c) in fast for c in ("14", "6"))},
                         {90, 95, 100})
        self.assertEqual(mixed_report.assess(cells[100, "6"])[2], ["control"])
        for core, expected in (("14", 31.11), ("6", 23.17)):
            gain = mixed_report.assess(cells[95, core])[1].throughput
            self.assertEqual(round(100 * (gain-1), 2), expected)


class SocketBatch(unittest.TestCase):
    folder = BENCH / "socket-batch"

    def load(self, name="trials"):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_socket_boundary_keeps_the_http_limit(self):
        source = (BENCH.parent / "src/runtime.rt").read_text()
        wide = read_budget_build.widen(source, 9216)
        self.assertEqual(wide.count("READ_BUDGET"), 4)
        self.assertIn("const READ_BUDGET: usize = 9216;", wide)
        self.assertIn("http::CAPACITY", wide)
        with self.assertRaises(ValueError):
            read_budget_build.widen(source, 0)
        width = len(pipeline.request(65535, pipeline.workload()[socket_batch_probe.LARGE]))
        self.assertEqual((8192 // width, 9216 // width), (7, 8))

    def test_balanced_depth_and_build_order(self):
        data = self.load()
        socket_batch.validate(data)
        self.assertEqual(len(data["trials"]), 36)
        self.assertEqual(sum(r["count"] for r in data["trials"]), 72_000_000)
        previous = json.loads((BENCH / "sustained/trials.json").read_text())
        self.assertEqual(data["sha256"]["stock"], previous["sha256"]["Akashi"])
        self.assertEqual(data["sha256"]["Rust"], previous["sha256"]["Rust"])
        firsts = data["trials"][::2]
        for d in (8, 16, 32):
            self.assertEqual(sum(r["window"] == d and r["app"] == "wide" for r in firsts), 3)
        for core, _ in data["groups"]:
            depths = [r["window"] for r in firsts if r["core"] == core]
            for pos in range(3):
                self.assertCountEqual(depths[pos::3], [8, 16, 32])

    def test_checkpoint_and_counters(self):
        data = self.load()
        rows = data["trials"]
        prefix = dict(data, trials=rows[:3])
        socket_batch.validate(prefix, partial=True)
        with self.assertRaisesRegex(ValueError, "missing"):
            socket_batch.validate(prefix)
        for changes in (dict(rchar=rows[0]["rchar"]+1), dict(syscr=1), dict(wait_ns=-1),
                        dict(slices=0), dict(window=32), dict(cpu_ns=0)):
            with self.assertRaises(ValueError):
                socket_batch.validate(dict(data, trials=[{**rows[0], **changes}]), partial=True)

    def test_pairs_use_keys_even_if_order_changes(self):
        change = socket_batch_report.change
        a, b = {"x": 10, "y": 100}, {"y": 50, "x": 10}
        self.assertEqual(change(a, b, float), "-25.0% (1/2)")
        self.assertEqual(change(a, b, float, higher=True), "-25.0% (0/2)")
        with self.assertRaisesRegex(ValueError, "unmatched"):
            change(a, {"x": 10}, float)
        rows = self.load()["trials"]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            socket_batch_report.index([rows[0]]*2)

    def test_positive_calls_and_byte_counts(self):
        timing, data = self.load(), self.load("probes")
        socket_batch_probe.audit(timing, data)
        for key in ("fixed", "sliding"):
            first, *rest = data[key]
            for change in (dict(incoming=first["incoming"]+1), dict(outgoing=first["outgoing"]-1),
                           dict(reads=first["reads"][1:]), dict(writes=1), dict(clients=3)):
                with self.assertRaises(ValueError):
                    socket_batch_probe.audit(timing, {**data, key: [{**first, **change}, *rest]})
        for row in data["fixed"]:
            expected = {7: 1, 8: 2, 16: 3, 32: 5}[row["depth"]]
            if row["app"] == "wide" and row["depth"] != 7:
                expected -= 1
            self.assertEqual(sum(row["reads"]), 128 * expected)
            self.assertEqual(row["writes"], 128 * expected)

    def test_closed_loop_and_published_results(self):
        from xml.etree import ElementTree
        data, counts, control = self.load(), self.load("probes"), self.load("control")
        socket_batch_control.audit(data, control)
        report = (self.folder / "README.md").read_text()
        for table in socket_batch_report.tables(data, counts, control):
            self.assertIn(table, report)
        chart = socket_batch_report.chart(data)
        self.assertEqual(chart, (self.folder / "scheduling.svg").read_text())
        labels = list(ElementTree.fromstring(chart).iter("{http://www.w3.org/2000/svg}title"))
        self.assertEqual(len(labels), 1 + 6 + 2*36)
        control["trials"][0]["rchar"] -= 1
        with self.assertRaisesRegex(ValueError, "counts"):
            socket_batch_control.audit(data, control)

    def test_published_win_counts_and_boundary_effect(self):
        def pairs(name):
            rows = self.load(name)["trials"]
            for i in range(0, len(rows), 2):
                base, wide = sorted(rows[i:i+2], key=lambda r: r["app"])
                self.assertEqual((base["app"], wide["app"]), ("stock", "wide"))
                for key in ("core", "round", "window" if name == "trials" else "depth"):
                    self.assertEqual(base[key], wide[key])
                yield base, wide

        trials = list(pairs("trials"))
        for field, wins in (("syscr", 13), ("cpu_ns", 8), ("p999_us", 4)):
            self.assertEqual(sum(b[field] < a[field] for a, b in trials), wins)
        self.assertEqual(sum((b["wait_ns"] - a["wait_ns"]) * (b["p999_us"] - a["p999_us"]) > 0
                             for a, b in trials), 15)
        boundary = [(a, b) for a, b in pairs("control") if a["depth"] == 8]
        self.assertEqual(len(boundary), 8)
        for field, expected in (("elapsed_ns", 42.2), ("cpu_ns", -17.3), ("syscr", -50.0)):
            ratios = [b[field] * a["count"] / (a[field] * b["count"]) for a, b in boundary]
            changes = [1/r if field == "elapsed_ns" else r for r in ratios]
            self.assertTrue(all((v - 1) * expected > 0 for v in changes))
            self.assertEqual(round(100 * (median(changes) - 1), 1), expected)


class Sustained(unittest.TestCase):
    folder = BENCH / "sustained"

    def load(self, name="trials"):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_resume_uses_both_placements_and_validates_each_row(self):
        data = self.load()
        first, second, *rest = data["pairs"]
        self.assertEqual(sustained.replay(dict(data, pairs=[], resumes=[]), partial=True),
                         ("stress", "Akashi", 8, 400000, 5000))
        prefix = dict(data, pairs=[first], resumes=[])
        self.assertEqual(sustained.replay(prefix, partial=True), ("screen", "Akashi", 1, 75000, 5000))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            sustained.replay(prefix)
        for after in (0, 2):
            with self.assertRaisesRegex(ValueError, "boundary"):
                sustained.replay(dict(prefix, resumes=[dict(after=after, revision=data["revision"])]), partial=True)
        rows = first["rows"]
        for change in (dict(rows=rows[:1]), dict(rows=rows[::-1]), dict(ms=20000), dict(depth=1),
                       dict(rows=[rows[0], dict(rows[1], cpu_ns=0)]), dict(phase="screen")):
            with self.assertRaises(ValueError):
                sustained.replay(dict(prefix, pairs=[{**first, **change}]), partial=True)
        with self.assertRaisesRegex(ValueError, "unexpected sustained step"):
            sustained.replay(dict(data, pairs=[first, *rest]), partial=True)

    def test_report_uses_actual_30_second_passes(self):
        from xml.etree import ElementTree
        data = self.load()
        groups = sustained_report.results(data)
        self.assertEqual(len(groups), 11)
        self.assertNotIn(("Ohkami", 8), groups)
        earlier = json.loads((BENCH / "window-cross/trials.json").read_text())
        self.assertEqual(data["sha256"], earlier["sha256"])
        text = (self.folder / "README.md").read_text()
        for table in sustained_report.tables(data):
            self.assertIn(table, text)
        chart = sustained_report.chart(data)
        self.assertEqual(chart, (self.folder / "grid.svg").read_text())
        titles = list(ElementTree.fromstring(chart).iter("{http://www.w3.org/2000/svg}title"))
        self.assertEqual(len(titles), 3 + sum(map(len, groups.values())))

        def success(pair):
            for r in pair["rows"]:
                done = [i * r["count"] // 4 - sum(q.values()) for i, q in enumerate(r["backlog"], 1)]
                if (r["p99_us"] > 10000 or 100 * done[-1] < 99 * r["count"]
                        or 200 * (done[-1] - done[1]) < 99 * r["count"]):
                    return False
            return True

        for (app, depth), pairs in groups.items():
            self.assertEqual((pairs[0]["ms"], pairs[0]["rate"]), (5000, 75000))
            long = [p for p in pairs if p["ms"] == 30000]
            self.assertIn(len(long), (1, 2))
            good = [p["rate"] for p in long if success(p)]
            self.assertLessEqual(len(good), 1)
            summary, = [line for line in sustained_report.overview(groups) if line.startswith(f"| {app} | {depth} |")]
            self.assertEqual(summary.split("|")[-2].strip(), f"{good[0]:,}" if good else "—")

    def test_serial_results_use_same_build_and_scheduler_counters(self):
        data, probe = self.load(), self.load("pressure")
        text = (self.folder / "README.md").read_text()
        self.assertIn(sustained_pressure.render(data, probe), text)
        for change in (dict(sha256={}), dict(clients=32), dict(trials=probe["trials"][::-1])):
            with self.assertRaises(ValueError):
                sustained_pressure.render(data, {**probe, **change})
        probe["trials"][0]["wait_ns"] = -1
        with self.assertRaisesRegex(ValueError, "scheduler"):
            sustained_pressure.render(data, probe)

    def test_pacer_misses_count_pairs_once(self):
        def row(late, p99=20000):
            return dict(release_p99_us=late, p99_us=p99, past_end=0, count=1000, backlog=[{}, {}])

        pairs = [dict(ms=ms, rows=rows) for ms, rows in [
            (30000, [row(11000), row(13000)]), (30000, [row(1), row(11000)]),
            (30000, [row(10000), row(1)]), (30000, [row(5, 9000), row(4, 10000)]),
            (5000, [row(13000), row(13000)])]]
        result = next(sustained_report.confirmations({("Akashi", 1): pairs}))
        self.assertIn("Of 4 pairs, 3 missed", result)
        self.assertIn("In 2 of those pairs", result)

    def test_serial_pressure_order(self):
        groups = [["14", "8-13"], ["6", "0-5"]]
        order = list(sustained_pressure.schedule(groups))
        self.assertEqual(len(order), 8)
        for core, _ in groups:
            depths = [d for _, cpu, d in order if cpu == core]
            self.assertEqual(depths[:2], depths[2:][::-1])
            self.assertCountEqual(depths[:2], [8, 16])
        self.assertEqual([cpu for _, cpu, _ in order], ["14", "14", "6", "6", "6", "6", "14", "14"])

    def test_budget_boundaries_and_catch_up(self):
        def row(mid, end, p99=10000):
            return dict(count=20000, p99_us=p99, past_end=end, backlog=[{}, {"queued": mid}])

        self.assertTrue(sustained.passes(row(100, 200)))
        self.assertTrue(sustained.passes(row(500, 200)))
        self.assertFalse(sustained.passes(row(99, 200)))    # second half fell behind
        self.assertFalse(sustained.passes(row(500, 201)))   # too much left over
        self.assertFalse(sustained.passes(row(0, 0, 10000.001)))

    def simulate(self, limit, confirm):
        probes = json.loads((BENCH / "window-cross/trials.json").read_text())["probes"]
        search = sustained.plan(probes)
        step = next(search)
        steps = []
        while True:
            steps.append(step)
            phase, _, _, rate, _ = step
            try:
                step = search.send(rate <= limit if phase == "screen" else confirm)
            except StopIteration:
                return steps

    def test_search_at_every_grid_boundary(self):
        for rate in [0, *sustained.GRID]:
            with self.subTest(rate=rate):
                seen = self.simulate(rate, True)
                self.assertEqual([ms for phase, _, _, _, ms in seen if phase == "stress"], [5000, 20000])
                self.assertFalse(any(s[0] == "fallback" for s in seen))
                for depth in (1, 8):
                    for name in window_cross.APPS:
                        steps = [s for s in seen if s[1:3] == (name, depth)]
                        if (name, depth) == ("Ohkami", 8):
                            self.assertFalse(steps)
                            continue
                        rates = [s[3] for s in steps if s[0] == "screen"]
                        self.assertIn(len(rates), (4, 5))
                        self.assertEqual(len(set(rates)), len(rates))
                        self.assertEqual(max([0] + [r for r in rates if r <= rate]), rate)
                        confirmed = [s[3:] for s in steps if s[0] == "confirm"]
                        self.assertEqual(confirmed, [(rate, 30000)] if rate else [])
                        floor = [s[3:] for s in steps if s[0] == "floor"]
                        self.assertEqual(floor, [] if rate else [(5000, 30000)])

    def test_single_conservative_fallback(self):
        for rate in sustained.GRID:
            steps = self.simulate(rate, False)
            fallbacks = [s for s in steps if s[0] == "fallback"]
            self.assertEqual(len(fallbacks), 11 if rate > 5000 else 0)
            for i, (phase, name, depth, offered, ms) in enumerate(steps):
                if phase == "fallback":
                    self.assertEqual(steps[i-1], ("confirm", name, depth, rate, 30000))
                    self.assertEqual(ms, 30000)
                    self.assertEqual(offered, max(r for r in sustained.GRID if r <= 0.75 * rate))


class WindowCross(unittest.TestCase):
    groups = [["14", "8-13"], ["6", "0-5"]]

    def probes(self):
        return {name: {str(depth): [dict(completed=depth, error=None) for _ in range(4)]
                       for depth in window_cross.DEPTHS} for name in window_cross.APPS}

    def test_one_failed_offset_only_excludes_that_window(self):
        probes = self.probes()
        probes["Ohkami"]["4"][2] = dict(completed=1, error="timeout")
        window_cross.validate_probes(probes)
        trials = list(window_cross.schedule(self.groups, probes))
        self.assertEqual(len(trials), (36 + 25 + 36) * 4)
        self.assertEqual({d for _, _, _, d, app in trials if app == "Ohkami"}, {1, 8})
        for rate, depth in window_cross.CELLS:
            apps = pipeline.eligible(probes, depth)
            pairs = []
            for core, _ in self.groups:
                names = [a for _, c, r, d, a in trials if (c, r, d) == (core, rate, depth)]
                for i in range(len(apps)):
                    self.assertCountEqual(names[i::len(apps)], apps)
                    order = names[i*len(apps):(i+1)*len(apps)]
                    self.assertCountEqual(order, apps)
                    pairs.extend(zip(order, order[1:]))
            self.assertCountEqual(pairs, [(a, b) for a in apps for b in apps if a != b] * 2)

    def test_recheck_preserves_failures_outside_the_ranking(self):
        probes = self.probes()
        probes["Ohkami"]["8"][0] = dict(completed=1, error="timeout")
        data = dict(probes=probes, groups=self.groups, clients=64, warm_ms=75, measure_ms=250, sha256={})
        keys = list(window_recheck.excluded(data))
        self.assertEqual(len(keys), 4)
        for error, expected in ((subprocess.TimeoutExpired("client", 10), "timeout"),
                                (subprocess.CalledProcessError(1, "client", stderr="bad frame\n"), "client error")):
            with patch.object(window_recheck, "trial", side_effect=error):
                attempts = [window_recheck.attempt(data, *key) for key in keys]
            if expected == "client error":
                self.assertEqual(attempts[0]["stderr"], "bad frame")
            checks = dict(data, drain_seconds=10, attempts=attempts)
            self.assertEqual(window_recheck.render(data, checks).count(expected), 4)
            attempts[0]["sample"] = {}
            with self.assertRaisesRegex(ValueError, "evidence"):
                window_recheck.render(data, checks)
            attempts.pop()
            with self.assertRaisesRegex(ValueError, "order"):
                window_recheck.render(data, checks)

    def test_best_peer_changes_between_matched_rounds(self):
        groups = {"Akashi": [1, 2, 10], "A": [2, 8, 8], "B": [7, 2, 6]}
        match = window_cross_report.match
        self.assertEqual(match(groups, float), "+0.0% | 1/3")
        self.assertEqual(match(groups, float, higher=True), "-75.0% | 1/3")
        groups["B"].pop()
        with self.assertRaises(ValueError):
            match(groups, float)

    folder = BENCH / "window-cross"

    def load(self, name="trials"):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_cross_server_builds_and_rotation(self):
        data = self.load()
        window_cross.audit(data)
        self.assertEqual((data["warm_ms"], data["measure_ms"], data["groups"]), (75, 250, self.groups))
        earlier = json.loads((BENCH / "windows/trials.json").read_text())
        for name in ("Akashi", "Rust"):
            self.assertEqual(data["sha256"][name], earlier["sha256"][name])
        self.assertEqual(len(data["trials"]), 344)
        self.assertEqual(sum(row["count"] for row in data["trials"]), 25_800_000)
        for d in window_cross.DEPTHS:
            expected = set(window_cross.APPS)
            if d != 1:
                expected.remove("Ohkami")
            self.assertEqual(set(pipeline.eligible(data["probes"], d)), expected)
        first, second, *rest = data["trials"]
        for change in (dict(trials=[second, first, *rest]), dict(trials=rest), dict(sha256={}),
                       dict(resumed_after=[345]), dict(measure_ms=0), dict(clients=65)):
            with self.assertRaises(ValueError):
                window_cross.audit({**data, **change})
        for change in (dict(count=1), dict(clients=32), dict(window=8), dict(send_occupancy=[0]),
                       dict(cpu_ns=0), dict(past_end=first["past_end"]+1)):
            with self.assertRaises(ValueError):
                window_cross.audit(dict(data, trials=[{**first, **change}, second, *rest]))

    def test_restore_remains_a_prefix(self):
        data = self.load()
        saved = dict(data, trials=data["trials"][:7], resumed_after=[])
        fresh = dict(data, trials=[])
        window_cross.restore(saved, fresh)
        self.assertEqual(fresh["trials"], data["trials"][:7])
        self.assertEqual(fresh["resumed_after"], [7])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            window_cross.audit(fresh)
        for changes in (dict(warm_ms=0), dict(sha256={}), dict(groups=self.groups[::-1]),
                        dict(trials=saved["trials"][1:])):
            with self.assertRaises(ValueError):
                window_cross.restore({**saved, **changes}, fresh)

    def test_published_comparison_and_recheck(self):
        from xml.etree import ElementTree
        data, recheck = self.load(), self.load("recheck")
        text = (self.folder / "README.md").read_text()
        for table in window_cross_report.tables(data):
            self.assertIn(table, text)
        self.assertIn(window_recheck.render(data, recheck), text)
        self.assertEqual(len(recheck["attempts"]), 8)
        graphic = window_cross_report.chart(data)
        self.assertEqual(graphic, (self.folder / "comparison.svg").read_text())
        labels = list(ElementTree.fromstring(graphic).iter("{http://www.w3.org/2000/svg}title"))
        self.assertEqual(len(labels), 1 + (6+5+5)*2*2*2)
        # Independently select the lowest latency for each matched set.
        matched = {}
        for r in data["trials"]:
            key = r["rate"], r["window"], r["round"], r["core"]
            matched.setdefault(key, {})[r["app"]] = r["p999_us"]
        self.assertEqual(len(matched), 64)
        for rate, depth in window_cross.CELLS:
            ratios = []
            for (offered, window, _, _), values in matched.items():
                if (rate, depth) == (offered, window):
                    ratios.append(values["Akashi"] / min(t for name, t in values.items() if name != "Akashi"))
            line = (f"| {rate:,} | {depth} | {len(ratios)//2} | {median(ratios)-1:+.1%} | "
                    f"{sum(v < 1 for v in ratios)}/{len(ratios)} |")
            self.assertIn(line, text)

    def test_published_leads_by_round_and_cpu(self):
        data = self.load()
        for metric, best, expected in ((lambda row: row["p999_us"], min, 59),
                                       (saturation_report.full_rate, max, 58),
                                       (windows_report.cpu, min, 63)):
            rounds, cells = {}, {}
            for row in data["trials"]:
                cell = row["rate"], row["window"], row["core"]
                app, value = row["app"], metric(row)
                rounds.setdefault((*cell, row["round"]), {})[app] = value
                cells.setdefault(cell, {}).setdefault(app, []).append(value)

            def leads(values):
                peer = best(v for name, v in values.items() if name != "Akashi")
                ref = values["Akashi"]
                return ref != peer and best(ref, peer) == ref

            self.assertEqual(len(rounds), 64)
            self.assertEqual(sum(leads(values) for values in rounds.values()), expected)
            self.assertEqual(len(cells), 12)
            for cell, values in cells.items():
                self.assertTrue(leads({k: median(v) for k, v in values.items()}), cell)

    def test_invalid_preflight(self):
        for changes in [dict(completed=0), dict(completed=-1, error="timeout"),
                        dict(completed=4, error="partial"), dict(completed=2, error="")]:
            probes = self.probes()
            probes["Hono-Node"]["4"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "preflight"):
                window_cross.validate_probes(probes)
        probes = self.probes()
        probes["Hono-Node"]["4"] = []
        with self.assertRaisesRegex(ValueError, "incomplete"):
            window_cross.validate_probes(probes)
        probes = self.probes()
        probes["Akashi"]["8"][0] = dict(completed=2, error="timeout")
        with self.assertRaisesRegex(ValueError, "Akashi"):
            window_cross.validate_probes(probes)


class Windows(unittest.TestCase):
    folder = BENCH / "windows"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_timed_window_accounting(self):
        data = self.load("trials")
        self.assertEqual(data["rate"], 200000)
        self.assertEqual(len(data["trials"]), 200)
        related = json.loads((BENCH / "saturation/forward.json").read_text())
        self.assertEqual(data["sha256"]["Akashi"], related["sha256"]["Akashi"])
        windows_report.group(data)
        first, second, *rest = data["trials"]
        for changes in (dict(window=4), dict(clients=256), dict(rate=400000),
                        dict(send_occupancy=[0]), dict(send_occupancy=[0, first["count"]]),
                        dict(rotate_cases=True), dict(cpu_ns=0)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                windows_report.group(dict(data, trials=[{**first, **changes}, second, *rest]))
        with self.assertRaisesRegex(ValueError, "rotation"):
            windows_report.group(dict(data, trials=[second, first, *rest]))
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            windows_report.group(dict(data, resumed_after=[19]))
        for changes in (dict(warm_ms=-1), dict(measure_ms=0), dict(rate=10001)):
            with self.assertRaises(ValueError):
                windows_report.group({**data, **changes})

    def test_window_reports_and_chart(self):
        from xml.etree import ElementTree
        a, b = self.load("trials"), self.load("stress")
        report = (self.folder / "README.md").read_text()
        plot = windows_report.chart(a, b)
        self.assertEqual(plot, (self.folder / "latency.svg").read_text())
        labels = list(ElementTree.fromstring(plot).iter("{http://www.w3.org/2000/svg}title"))
        self.assertEqual(len(labels), 401)
        for data, rate in [(a, 200000), (b, 400000)]:
            self.assertEqual((data["rate"], data["measure_ms"], data["warm_ms"]), (rate, 1000, 300))
            for table in windows_report.tables(data):
                self.assertIn(table, report)
            # Check paired medians from the raw schedule, independent of
            # grouping by CPU and experimental label in the renderer.
            for core, _ in data["groups"]:
                rounds = {}
                for r in data["trials"]:
                    if r["core"] == core:
                        rounds.setdefault(r["round"], {})[r["app"]] = r["p999_us"]
                for label in ("32x8", "64x4"):
                    ratios = [r[label] / r["256x1"] for r in rounds.values()]
                    repeats = [r[label] / r["repeat"] for r in rounds.values()]
                    wins = sum(max(x, y) < 1 for x, y in zip(ratios, repeats))
                    line = (f"| {core} | {label} | {median(ratios)-1:+.1%} | "
                            f"{median(repeats)-1:+.1%} | {wins}/10 |")
                    self.assertIn(line, windows_report.tables(data)[2])
        with self.assertRaisesRegex(ValueError, "matching"):
            windows_report.chart(a, dict(b, sha256={}))
        with self.assertRaisesRegex(ValueError, "increasing"):
            windows_report.chart(b, a)

    def test_window_probes_against_both_rates(self):
        report = (self.folder / "README.md").read_text()
        probes = [self.load("probe"), self.load("stress-probe")]
        self.assertEqual(probes[0]["sha256"], probes[1]["sha256"])
        for name, probe in zip(("trials", "stress"), probes):
            self.assertEqual(len(probe["observations"]), 18)
            self.assertIn(windows_probe.render(self.load(name), probe), report)
            for row in probe["observations"]:
                if row["app"].endswith("x1"):
                    self.assertEqual(row["reads"][1], row["count"])

    def test_balanced_window_rotation(self):
        groups = [("14", "8-13"), ("6", "0-5")]
        order = list(windows.schedule(groups))
        self.assertEqual(len(order), 200)
        self.assertEqual(len(set(windows.CELLS.values())), 9)
        self.assertEqual(windows.CELLS["repeat"], (256, 1))
        for core, _ in groups:
            rounds = [[name for n, c, name in order if n == i and c == core] for i in range(1, 11)]
            for cells in [*rounds, *zip(*rounds)]:
                self.assertCountEqual(cells, windows.CELLS.keys())
            pairs = [(a, b) for cells in rounds for a, b in zip(cells, cells[1:])]
            self.assertEqual(len(set(pairs)), 90)

    def test_checkpoint_requires_matching_whole_rounds(self):
        opts = dict(groups=[["14", "8-13"], ["6", "0-5"]], cores={}, kernel="linux",
                    rate=200000, warm_ms=300, measure_ms=1000, sha256={"Rust": "id"})
        rows = [dict(round=n, core=c, app=a) for n, c, a in list(windows.schedule(opts["groups"]))[:20]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint"
            path.write_text(json.dumps(dict(opts, trials=rows)))
            restored = opts.copy()
            windows.resume(path, restored)
            self.assertEqual(restored["trials"], rows)
            self.assertEqual(restored["resumed_after"], [20])
            for change in (dict(rate=100000), dict(sha256={}), dict(groups=opts["groups"][::-1])):
                with self.assertRaises(ValueError):
                    windows.resume(path, {**opts, **change})
            for broken in (rows[:-1], rows[::-1]):
                path.write_text(json.dumps(dict(opts, trials=broken)))
                with self.assertRaisesRegex(ValueError, "rotation"):
                    windows.resume(path, opts)

    def test_read_counts_and_window_bound(self):
        timing = dict(groups=[["14", "8-13"], ["6", "0-5"]], rate=2000, measure_ms=1000,
                      warm_ms=0, sha256={"Akashi": "a"*64, "Rust": "b"*64})
        port = 40000
        incoming = sum(len(pipeline.request(port, c)) for c in windows.workload()) * 500
        probe = dict(timing, sha256={"Rust": "b"*64, "probe": "c"*64},
                     response_sizes=[200]*4, observations=[])
        for core, name in windows_probe.schedule(timing):
            clients, depth = windows.CELLS[name]
            reads = [0]*9
            reads[depth] = 2000 // depth
            probe["observations"].append(dict(app=name, core=core, clients=clients, port=port, count=2000,
                                              incoming=incoming, outgoing=400000, reads=reads, writes=reads[depth]))
        self.assertIn("| 32x8 | 14 | 8.00 | 8.00 | 100.0% |", windows_probe.render(timing, probe))
        first = probe["observations"][0]
        for changes in (dict(reads=[0, 0, 1000] + [0]*6), dict(clients=31), dict(incoming=incoming-1),
                        dict(outgoing=399999), dict(writes=1999), dict(reads=[0, 1999] + [0]*7)):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "counts"):
                windows_probe.render(timing, dict(probe, observations=[{**first, **changes}, *probe["observations"][1:]]))
        probe["sha256"]["Rust"] = "d"*64
        with self.assertRaisesRegex(ValueError, "settings"):
            windows_probe.render(timing, probe)

    def test_strict_paired_wins(self):
        rows = [dict(p999_us=value) for value in (1, 3, 4)]
        control = [dict(p999_us=value) for value in (2, 3, 8)]
        repeat = [dict(p999_us=value) for value in (4, 4, 2)]
        self.assertEqual(windows_report.comparison(rows, control, repeat), "-50.0% | -25.0% | 1/3")
        with self.assertRaises(ValueError):
            windows_report.comparison(rows, control, repeat[:-1])


class Saturation(unittest.TestCase):
    folder = BENCH / "saturation"

    def test_sweep_results_and_rendered_tables(self):
        runs = saturation_report.read_runs(self.folder)
        report = (self.folder / "README.md").read_text()
        for table in saturation_report.tables(runs):
            self.assertIn(table, report)
        self.assertEqual(saturation_report.chart(runs), (self.folder / "completions.svg").read_text())
        for data, groups in runs:
            opts = data["options"]
            self.assertEqual((opts["clients"], opts["warm_ms"], opts["measure_ms"]), (256, 300, 1000))
            self.assertEqual(len(groups), 38)
            for (rate, app), rows in groups.items():
                # Recompute the last half's completion count from the two
                # cumulative totals, independent of the fractional thresholds.
                for row in rows:
                    midpoint = rate // 2 - sum(row["backlog"][1].values())
                    finished = rate - row["past_end"] - midpoint
                    self.assertAlmostEqual(saturation_report.progress(row) * rate, 2 * finished)
                    self.assertEqual(saturation.overloaded(row),
                                     row["past_end"] > rate // 20 and finished < 19 * rate // 40)

    def test_saturation_latency_leaders(self):
        runs = saturation_report.read_runs(self.folder)
        for metric, expected in [("p99_us", 13), ("p999_us", 12)]:
            leaders = []
            for _, groups in runs:
                for rate in saturation.RATES:
                    times = {app: median(r[metric] for r in rows)
                             for (offered, app), rows in groups.items() if offered == rate}
                    best = min(times.values())
                    leader, = [app for app, latency in times.items() if latency == best]
                    if rate == 30000 and metric == "p999_us":
                        self.assertEqual(leader, "Axum")
                    leaders.append(leader)
            self.assertEqual(leaders.count("Akashi"), expected)

    def test_mismatched_replays(self):
        first, second = [json.loads((self.folder / f"{name}.json").read_text())
                         for name in ("forward", "reverse")]
        for changes in [dict(hono_sha256="a" * 64), dict(sha256={}), dict(versions={}),
                        dict(options={**second["options"], "reverse": False}),
                        dict(options={**second["options"], "clients": 128})]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                saturation_report.check_pair(first, {**second, **changes})
        second["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "order"):
            saturation_report.group(second)
        first["trials"][0]["affinity"]["pacer"] = first["options"]["cpu"]
        with self.assertRaisesRegex(ValueError, "affinity"):
            saturation_report.group(first)

    def test_balanced_positions_and_reversed_replay(self):
        trials = saturation.schedule()
        self.assertEqual(len(trials), 186)
        self.assertEqual(saturation.schedule(True), trials[::-1])
        for rates, apps in saturation.BANDS:
            for rate in rates:
                group = [(number, app) for number, r, app in trials if rate == r]
                for i in range(len(apps)):
                    self.assertCountEqual([app for n, app in group if n == i + 1], apps)
                    self.assertCountEqual([app for _, app in group[i::len(apps)]], apps)

    @staticmethod
    def trial(half, end):
        snapshots = [dict(queued=n, unreleased=0, in_flight=0) for n in (half // 2, half, (half + end) // 2, end)]
        return dict(count=10000, past_end=end, backlog=snapshots)

    def test_thresholds_and_catchup(self):
        for half, end, expected in [(0, 500, False), (251, 501, False), (250, 501, True),
                                    (1000, 600, False), (5000, 10000, True)]:
            with self.subTest(half=half, end=end):
                row = self.trial(half, end)
                saturation_report.check_backlog(row, 256)
                self.assertEqual(saturation.overloaded(row), expected)
                self.assertEqual(saturation_report.progress(row), (5000 - end + half) / 5000)
        groups = {(10000, "A"): [self.trial(0, 800), self.trial(0, 200)]}
        self.assertEqual(saturation_report.first_majority(groups, "A"), "None")
        groups[30000, "A"] = [self.trial(0, 800)]
        self.assertEqual(saturation_report.first_majority(groups, "A"), "30,000")

    def test_full_rate_counts_warmup_and_drain_once(self):
        row = dict(self.trial(5000, 10000), warm_count=3000, drain_us=1_300_000, rate=10000)
        self.assertEqual(saturation_report.progress(row), 0)
        self.assertEqual(saturation_report.full_rate(row), 5000)
        row.update(past_end=0, drain_us=0)
        self.assertEqual(saturation_report.full_rate(row), 10000)

    def test_impossible_queue_history(self):
        for field, value in [("unreleased", -1), ("queued", 2501), ("unreleased", 2501),
                             ("in_flight", 257), ("queued", 1.0), ("other", 0)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                row = self.trial(0, 0)
                row["backlog"][1][field] = value
                saturation_report.check_backlog(row, 256)
        row = self.trial(100, 120)
        row["past_end"] += 1
        with self.assertRaisesRegex(ValueError, "drain"):
            saturation_report.check_backlog(row, 256)
        row["backlog"].pop()
        with self.assertRaisesRegex(ValueError, "four"):
            saturation_report.check_backlog(row, 256)

    def test_completion_chart_leaves_untested_cells_blank(self):
        from xml.etree import ElementTree
        runs = [({"options": {"cpu": cpu}}, {(10000, "Akashi"): [self.trial(500, 1500)]})
                for cpu in ("14", "6")]
        svg = ElementTree.fromstring(saturation_report.chart(runs))
        labels = [item.text for item in svg.findall(".//{http://www.w3.org/2000/svg}text")]
        self.assertEqual(labels.count("80.0%"), 2)
        self.assertEqual(labels.count("–"), 2 * (len(saturation.RATES) * len(paced.SERVERS) - 1))

    def test_shared_l3_and_whole_cases(self):
        data = json.loads((BENCH / "paced/servers.json").read_text())
        opts = dict(data["options"], reverse=False, rates=saturation.RATES, pacer_cpu=8)
        cores = data["cores"]
        saturation.validate(opts, cores)
        for changes in [dict(clients=255), dict(measure_ms=99), dict(warm_ms=301),
                        dict(pacer_cpu=14), dict(pacer_cpu=None), dict(rates=[10000])]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                saturation.validate({**opts, **changes}, cores)
        cores["8"]["l3"] = "8-11"
        with self.assertRaisesRegex(ValueError, "share L3"):
            saturation.validate(opts, cores)


class Paced(unittest.TestCase):
    def load(self, name):
        return json.loads((BENCH / "paced" / f"{name}.json").read_text())

    def test_three_build_rotation(self):
        rates = [10000, 30000]
        trials = list(paced.schedule(6, rates, True, intermediate=True))
        self.assertEqual(len(trials), 36)
        for rate in rates:
            builds = [app for _, r, app in trials if r == rate]
            self.assertEqual(len({tuple(builds[i:i+3]) for i in range(0, 18, 3)}), 6)
            for slot in range(6):
                self.assertCountEqual(builds[slot::6], paced.TRIO)
        self.assertEqual([rate for _, rate, _ in trials[::6]], rates * 3)
        for rounds, candidate, pacer in [(4, True, False), (6, False, False), (6, True, True)]:
            with self.assertRaises(ValueError):
                list(paced.schedule(rounds, rates, candidate, pacer, True))

    def test_borrowed_trials(self):
        folder = BENCH / "borrowed"
        report = (folder / "README.md").read_text()
        ids = json.loads((folder / "buffers.json").read_text())["sha256"]
        client = json.loads((folder / "costs.json").read_text())["sha256"]["Rust"]
        expected = {"Akashi": ids["accept"], "intermediate": ids["shared"],
                    "candidate": ids["borrowed"], "Rust": client}
        for mode, rounds in [("cpu", 12), ("pool", 6)]:
            groups, cores = [], {}
            for cpu, pool, pacer in [("14", "8-13", 8), ("6", "0-5", 0)]:
                data = json.loads((folder / f"{mode}{cpu}.json").read_text())
                self.assertEqual(data["sha256"], expected)
                opts = data["options"]
                self.assertEqual((opts["cpu"], opts["clients_cpu"]), (cpu, pool))
                self.assertEqual(opts["pacer_cpu"], pacer if mode == "cpu" else None)
                self.assertEqual((opts["rates"], opts["clients"], opts["rounds"]), ([10000, 30000], 256, rounds))
                self.assertEqual((opts["warm_ms"], opts["measure_ms"]), (300, 1000))
                groups.append((cpu, pool))
                cores.update(data["cores"])
                self.assertIn(render_paced(data), report)
                for rate in opts["rates"]:
                    rows = [r for r in data["trials"] if r["rate"] == rate]
                    base = [r for r in rows if r["app"] == "Akashi"]
                    candidate = [r for r in rows if r["app"] == "candidate"]
                    pacing = "Dedicated" if opts["pacer_cpu"] is not None else "Shared"
                    summary = f"| {cpu} | {pacing} | {rate:,} | {rounds} |"
                    for key in ("cpu_ns", "p999_us", "wire_p999_us"):
                        ratio = median(c[key] / b[key] for b, c in zip(base, candidate))
                        summary += f" {ratio-1:+.1%} |"
                    self.assertIn(summary, report)
                data["trials"][0], data["trials"][1] = data["trials"][1], data["trials"][0]
                with self.assertRaisesRegex(ValueError, "rotation"):
                    render_paced(data)
            placement.validate_groups(groups, cores)

    def test_pacing_captures(self):
        root = BENCH / "pacing"
        report = (root / "README.md").read_text()
        first, repeat, servers, workers = [
            json.loads((root / f"{name}.json").read_text())
            for name in ("pairs", "repeat", "servers", "workers")]
        self.assertEqual(first["sha256"]["Akashi"], self.load("servers")["sha256"]["Akashi"])
        groups = [(r["options"]["cpu"], r["options"]["clients_cpu"]) for r in (first, repeat)]
        placement.validate_groups(groups, {**first["cores"], **repeat["cores"]})
        for data in (first, repeat, servers, workers):
            self.assertIn(render_paced(data), report)
            opts = data["options"]
            self.assertEqual((opts["clients"], opts["warm_ms"], opts["measure_ms"]), (256, 300, 1000))
            self.assertEqual(opts["rates"], [30000, 90000] if data is workers else [10000, 30000])
            self.assertEqual(first["sha256"], {k: data["sha256"][k] for k in ("Akashi", "Rust")})
        for name in ("cpu", "pacer_cpu", "clients_cpu"):
            self.assertEqual(first["options"][name], servers["options"][name])
        self.assertIsNone(workers["options"]["pacer_cpu"])
        pinned = next(r for r in workers["trials"] if r["app"] == "pinned")
        pinned["server_masks"][0] = pinned["server_masks"][1]
        with self.assertRaisesRegex(ValueError, "worker measurements"):
            render_paced(workers)

    def test_worker_startup(self):
        with patch.object(paced_workers, "stats", side_effect=[{"9": []}, {"10": [], "9": []}]):
            self.assertEqual(paced_workers.wait_for_workers(9, 2), ["9", "10"])
        with patch.object(paced_workers, "stats", return_value={"9": [], "10": []}):
            with self.assertRaises(ValueError):
                paced_workers.wait_for_workers(9, 1)

    def test_scheduled_worker_rotation(self):
        rates = [30000, 90000]
        rows = list(paced_workers.schedule(8, rates))
        for rate in rates:
            for position in range(4):
                modes = [m for _, r, m in rows if r == rate]
                self.assertCountEqual(modes[position::4], list(paced_workers.MODES) * 2)
        self.assertEqual(len({(r, m) for _, r, m in rows[::8]}), 8)
        with self.assertRaises(ValueError):
            list(paced_workers.schedule(4, rates))
        with self.assertRaises(ValueError):
            paced_workers.masks("pinned", [1, 2])
        self.assertEqual(paced_workers.masks("pinned", [1, 2, 3, 4]), [[1], [2], [3], [4]])

    def test_tail_integrity(self):
        def load():
            return json.loads((BENCH / "pacing/pairs.json").read_text())
        self.assertIn("Shared | Split", render_paced(load()))
        for name, value in (("release_ns", -1), ("busy_ns", 1), ("cutoff_ns", 1),
                            ("count", 9), ("count", 10001), ("total_ns", 0)):
            data = load()
            data["trials"][0]["tail999"][name] = value
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "tail accounting"):
                render_paced(data)
        data = load()
        data["trials"][0]["affinity"]["workers"][0] = "0-9"
        with self.assertRaisesRegex(ValueError, "client affinity"):
            render_paced(data)

    def test_pacer_affinity(self):
        opts = dict(clients_cpu="0-2", pacer_cpu=0, compare_pacer=True, candidate=None)
        self.assertEqual(paced.layout(opts, "split"), (0, [1, 2]))
        self.assertEqual(paced.layout(opts, "shared"), (None, [0, 1, 2]))
        sample = dict(affinity=dict(pacer="0", workers=["1-2", "1,2"]))
        paced.check_affinity(sample, opts, "split")
        with self.assertRaises(ValueError):
            paced.check_affinity(sample, opts, "shared")
        for changes in [dict(pacer_cpu=3), dict(candidate="other"), dict(pacer_cpu=None)]:
            with self.assertRaises(ValueError):
                paced.validate({**opts, **changes}, {})
        trials = list(paced.schedule(8, [10000, 30000], False, True))
        self.assertCountEqual([app for _, _, app in trials], list(paced.PACERS) * 16)
        self.assertEqual(len({(r, app) for _, r, app in trials[::4]}), 4)

    def test_paced_validation(self):
        data = self.load("servers")
        trials = data["trials"]
        self.assertIn("1,440,000 measured responses", render_paced(data))
        for key, value in [("count", 9999), ("warm_count", 0), ("threads", 1), ("app", "Axum"),
                           ("past_end", 10001), ("drain_us", -1), ("release_p999_us", 1e10),
                           ("wire_p99_us", -1), ("lag_p999_us", float("nan")), ("rps", 10000)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                render_paced(dict(data, trials=[{**trials[0], key: value}, *trials[1:]]))
        for changes in [dict(clients=20000), dict(clients_cpu="10-14"), dict(clients_cpu="8"),
                        dict(warm_ms=-1), dict(rates=[1, 2]), dict(baseline="other")]:
            with self.assertRaises(ValueError):
                paced.validate({**data["options"], **changes}, data["cores"])

    def test_recheck_pair(self):
        baseline = self.load("servers")
        pair = self.load("repoll")
        parity = self.load("parity")
        original = json.loads((BENCH / "single/parity.json").read_text())
        for key in ("inputs_sha256", "matches"):
            self.assertEqual(parity[key], original[key])
        self.assertEqual(parity["sha256"]["baseline"], original["sha256"]["baseline"])
        self.assertEqual(parity["sha256"]["Akashi"], pair["sha256"]["candidate"])
        for name in ("Rust", "Akashi"):
            self.assertEqual(baseline["sha256"][name], pair["sha256"][name])
        for key in ("cpu", "clients_cpu", "clients", "warm_ms", "measure_ms", "rates"):
            self.assertEqual(baseline["options"][key], pair["options"][key])
        self.assertIn("640,000 measured responses", render_paced(pair))
        pair["trials"][0]["cpu_ns"] = 0
        with self.assertRaisesRegex(ValueError, "CPU measurement"):
            render_paced(pair)

    def test_paced_report(self):
        report = (BENCH / "paced/README.md").read_text()
        first = self.load("servers")
        repeat = self.load("repeat")
        self.assertEqual(first["sha256"], repeat["sha256"])
        self.assertEqual(first["versions"], repeat["versions"])
        reference = json.loads((BENCH / "latency/repeat.json").read_text())
        self.assertEqual(first["sha256"]["Akashi"], reference["sha256"]["server"])
        groups = []
        for data in (first, repeat):
            opts = data["options"]
            groups.append((opts["cpu"], opts["clients_cpu"]))
            self.assertEqual(opts["rates"], [10000, 30000])
            self.assertEqual((opts["clients"], opts["warm_ms"], opts["measure_ms"]), (256, 300, 1000))
        placement.validate_groups(groups, {**first["cores"], **repeat["cores"]})
        for data in (first, repeat, self.load("repoll")):
            self.assertIn(render_paced(data), report)

    def test_repoll_variant(self):
        src = (BENCH.parent / "src/runtime.rt").read_text()
        for count in (0, 65):
            with self.assertRaises(ValueError):
                repoll.variant(src, count)
        with self.assertRaises(ValueError):
            repoll.variant(src * 2, 8)
        candidate = repoll.variant(src, 8)
        self.assertIn("for _ in 0..8 {", candidate)
        self.assertEqual(candidate.count("linux::epoll_wait("), 2)
        self.assertEqual(candidate.split("if count == -4")[1], src.split("if count == -4")[1])

    def test_rate_rotation(self):
        for paired, apps in ((True, paced.PAIR), (False, SERVERS)):
            rounds = 8 if paired else 6
            trials = list(paced.schedule(rounds, [10000, 30000], paired))
            for rate in (10000, 30000):
                order = [app for _, r, app in trials if r == rate]
                for i in range(len(apps)):
                    self.assertCountEqual(order[i::len(apps)], list(apps) * (rounds // len(apps)))
            first = [rate for _, rate, _ in trials[::2*len(apps)]]
            self.assertCountEqual(first, [10000, 30000] * (rounds // 2))
            if paired:
                self.assertEqual(len({(r, app) for _, r, app in trials[::4]}), 4)
        for rounds, rates in ((0, [1, 2]), (4, [1, 2]), (6, [1, 1]), (6, [0, 1])):
            with self.assertRaises(ValueError):
                list(paced.schedule(rounds, rates, False))


class Latency(unittest.TestCase):
    folder = BENCH / "latency"

    def load(self, name):
        return json.loads((self.folder / f"{name}.json").read_text())

    def test_placement_constraints(self):
        cpus = {"0": dict(l3="0-2", siblings="0,2"), "1": dict(l3="0-2", siblings="1"),
                "2": dict(l3="0-2", siblings="0,2"), "3": dict(l3="3-4", siblings="3"),
                "4": dict(l3="3-4", siblings="4")}
        groups = [("0", "1"), ("3", "4")]
        placement.validate_groups(groups, cpus)
        for invalid in ([("0", "2"), groups[1]], [groups[0], ("2", "1")],
                        [("0", "3"), groups[1]], [("0", "1,2"), groups[1]]):
            with self.assertRaises(ValueError):
                placement.validate_groups(invalid, cpus)
        for spec in ("", "2-1", "a", "0-4,2"):
            with self.assertRaises(ValueError):
                placement.cpu_list(spec)
        with self.assertRaises(ValueError):
            list(placement.schedule(groups, 6))
        with self.assertRaises(ValueError):
            list(worker_costs.schedule(4))

    def test_order_and_pair_balance(self):
        groups = [("5", "0-4,6"), ("14", "8-13")]
        orders = list(placement.schedule(groups, 8))
        for cpu, near in groups:
            for client in DRIVERS:
                subset = [row for row in orders if row[1:3] == (cpu, client)]
                self.assertEqual(len(subset), 16)
                self.assertEqual(sum(r[3] == "shared" for r in subset[::2]), 4)
                for row in subset:
                    self.assertEqual(row[3] == "shared", row[4] == near)
        trials = list(worker_costs.schedule(6))
        for index in range(6):
            self.assertEqual(len({row[1:] for row in trials[index::6]}), 6)

    def test_corrupt_latency_data(self):
        phases = self.load("phases")
        phases["trials"][0]["tail999"]["stages_ns"]["read"] += 1
        with self.assertRaisesRegex(ValueError, "phase totals"):
            render_latency(phases)
        sample = self.load("placement")
        sample["trials"][0]["pool"] = sample["trials"][1]["pool"]
        with self.assertRaisesRegex(ValueError, "trial order"):
            render_latency(sample)
        sample = self.load("workers")
        sample["trials"][0]["tasks"] = 8
        with self.assertRaisesRegex(ValueError, "server measurements"):
            render_latency(sample)

    def test_phase_placement_and_worker_tables(self):
        report = (self.folder / "README.md").read_text()
        phase = self.load("phases")
        original = json.loads((BENCH / "single/parity.json").read_text())
        self.assertEqual(self.load("placement")["sha256"]["server"], original["sha256"]["Akashi"])
        self.assertEqual(self.load("repeat")["sha256"], self.load("workers")["sha256"])
        for name in ("phases", "placement", "repeat", "workers"):
            data = self.load(name)
            self.assertEqual(data["options"]["clients"], 256)
            if name != "phases":
                for client in DRIVERS:
                    self.assertEqual(data["sha256"][client], phase["clients_sha256"][client])
            self.assertIn(render_latency(data), report)


class Timeline(unittest.TestCase):
    def setUp(self):
        # One warmup on port 1. Measured arrivals visit ports 2, 1, 2.
        self.traces = [(1, [[105, 106, 106, 150, 220]]),
                       (2, [[100, 101, 101, 105, 150], [110, 112, 150, 216, 300]])]
        self.worker = b"".join(struct.pack("<7Q", *record) for record in [
            (1, 0, 5, 10, 15, 20, 25), (2, 98, 110, 120, 130, 140, 160),
            (1, 161, 169, 170, 180, 190, 215), (2, 218, 222, 225, 230, 240, 250)])
        self.events = [(165, 175, True), (175, 207, False), (240, 245, True)]
        self.row = dict(rate=200000000, count=3, warm_count=1,
                        tail999=dict(count=1, cutoff_ns=190, total_ns=190, release_ns=2,
                                     busy_ns=38, dispatch_ns=66))

    def result(self):
        return timeline_join.summarize(self.traces, self.worker, self.events, self.row, 2)

    def test_switches_and_independent_cutoffs(self):
        result = self.result()
        self.assertEqual(result["scheduled_ns"], dict(release=2, busy=38, dispatch=66, before_wait=2,
                         epoll=4, batch=3, read=5, handler=10, write=10, receive=50))
        self.assertEqual((result["both"], result["clipped"]), (0, 1))
        self.assertEqual(result["worker_p999_ns"], 45)
        self.assertEqual(result["preempt_ns"], dict(read=5, handler=0, write=0))
        self.assertEqual(result["other_off_ns"], dict(read=5, handler=10, write=17))
        self.assertEqual(result["active_p999_ns"], 40)
        self.assertEqual(result["active_ns"], dict(read=10, handler=10, write=20))

    def test_bad_timelines(self):
        for field, value in [("events", []), ("events", self.events[::-1]),
                             ("worker", self.worker[56:]), ("traces", self.traces[::-1])]:
            with self.subTest(field=field), patch.object(self, field, value), self.assertRaises(ValueError):
                self.result()
        self.traces[0][1][0][0] += 1
        with self.assertRaisesRegex(ValueError, "socket schedule"):
            self.result()
        self.traces[0][1][0][3] = 189
        with self.assertRaisesRegex(ValueError, "chronology"):
            self.result()

    def test_send_switch_overlap_and_clock(self):
        # The longest wall call loses 15 ns to a switch. The first measured
        # reply has already reached the client when its send returns.
        records = [(*r[:6], r[5]+2, r[6]-2, r[6], r[6]+1, 125)
                   for r in struct.iter_unpack("<7Q", self.worker)]

        def measure():
            worker = b"".join(struct.pack("<11Q", *r) for r in records)
            return timeline_join.summarize(self.traces, worker, self.events, self.row, 2, writes=True)

        result = measure()
        send = result["send"]
        self.assertEqual(send["worker_tail_ns"], dict(prepare=2, call=16, finish=2, clock=1))
        self.assertEqual((send["wall_ns"], send["off_ns"], send["call_tail"]), (21, 15, 1))
        self.assertEqual(send["sizes"], {"125": dict(count=3, p50=6, p999=16)})
        self.assertEqual(send["distributions_ns"]["wall_call"]["p999"], 21)
        records[0] = (*records[0][:-1], 0)
        with self.assertRaisesRegex(ValueError, "send interval"):
            measure()

    def test_send_comparisons(self):
        folder = BENCH / "writes"
        captures = [json.loads((folder / f"cpu{cpu}.json").read_text()) for cpu in (14, 6)]
        report = write_report.render(captures)
        published = (folder / "README.md").read_text()
        self.assertIn(report, published)
        costs = json.loads((folder / "costs.json").read_text())
        parity = json.loads((folder / "parity.json").read_text())
        previous = json.loads((BENCH / "borrowed/parity.json").read_text())
        default = json.loads((BENCH / "borrowed/buffers.json").read_text())
        self.assertIn(render_cost(costs).strip(), published)
        self.assertEqual(costs["sha256"]["baseline"], default["sha256"]["accept"])
        self.assertEqual(costs["sha256"]["Akashi"], parity["sha256"]["Akashi"])
        self.assertEqual(costs["sha256"]["Rust"], captures[0]["sha256"]["Rust"])
        self.assertEqual(parity["sha256"]["baseline"], previous["sha256"]["baseline"])
        for key in ("matches", "inputs_sha256"):
            self.assertEqual(parity[key], previous[key])
        self.assertIn("1,440,000 measured writes", report)
        for data in captures:
            self.assertEqual(set(data["sha256"]), {"stream", "direct", "Rust"})
            for row in data["trials"]:
                sizes = {k: v["count"] for k, v in row["send"]["sizes"].items()}
                self.assertEqual(sizes, dict.fromkeys(("125", "141", "153", "1157"), row["count"] // 4))
        row = captures[0]["trials"][0]
        send = row["send"]
        for edit in (dict(off_ns=send["wall_ns"]+1), dict(sizes={}),
                     dict(worker_tail_ns={**send["worker_tail_ns"], "call": 0})):
            with self.assertRaises(ValueError):
                write_report.check({**row, "send": {**send, **edit}})
        row["app"] = "repeat"
        with self.assertRaisesRegex(ValueError, "timeline order"):
            write_report.render(captures)

    def test_captured_timelines(self):
        root = BENCH / "timeline"
        captures = [json.loads((root / f"cpu{cpu}.json").read_text()) for cpu in (14, 6)]
        report = timeline_report.render(captures)
        self.assertIn(report, (root / "README.md").read_text())
        self.assertIn("8/1440", report)
        for capture in captures:
            opts = capture["options"]
            self.assertEqual((opts["clients"], opts["warm_ms"], opts["measure_ms"]), (256, 300, 1000))
            self.assertEqual((opts["rounds"], opts["rates"]), (6, [10000, 30000]))
            for row in capture["trials"]:
                self.assertEqual(row["active_tail"], row["count"] // 1000)
        row = captures[0]["trials"][0]
        for edit in (dict(clock_ns=[0, 0, 1001]), dict(both=row["worker_tail"]+1),
                     dict(before_service_off_ns=[row["tail999"]["total_ns"]+1, 0]),
                     dict(preempt_ns=row["worker_ns"], other_off_ns=row["worker_ns"]),
                     dict(active_p999_ns=row["worker_p999_ns"]+1),
                     dict(scheduled_ns={**row["scheduled_ns"], "read": 0})):
            with self.assertRaises(ValueError):
                timeline_report.check({**row, **edit}, captures[0]["options"])


class Phases(unittest.TestCase):
    def test_p999_cutoff_includes_ties(self):
        def row(ns):
            return (ns, False, ns, 0, 0, 0, 0, 0, 0)
        trial = percentiles(map(row, [3000, 2000, 2000] + [1000] * 1997))
        self.assertEqual(trial["p999_us"], 2)
        self.assertEqual(trial["tail999"]["count"], 3)
        self.assertEqual(trial["tail999"]["total_ns"], 7000)
        self.assertEqual(trial["tail"]["count"], 2000)
        with self.assertRaises(ValueError):
            percentiles([])

    def test_phase_order(self):
        self.assertEqual(list(phase_schedule(2, True)), [(1, "Go"), (1, "Rust"), (2, "Rust"), (2, "Go")])
        self.assertEqual(list(phase_schedule(1, False)), [(1, "Go")])
        with self.assertRaises(ValueError):
            list(phase_schedule(3, True))

    def test_port_order_warmup_and_overlapping_write(self):
        def event(port, start):
            return struct.pack("<6Q", port, start, start+2, start+4, start+6, start+8)

        worker = event(9, 1) + event(8, 101) + event(9, 202) + event(8, 300) + event(9, 400)
        client = struct.pack("<12Q", 9, 1, 1, 200, 12, 209, 8, 0, 1, 100, 11, 110)
        rows = list(join(client, worker, 2))
        self.assertEqual(rows, [(12, True, 2, 2, 2, 2, 1, 0, 3), (11, False, 1, 2, 2, 2, 2, 1, 1)])
        self.assertEqual(summarize(rows)["total_ns"], 23)
        self.assertEqual(summarize(rows)["clipped"], 1)
        for broken in [client + b"x", client[48:] * 2, client[:24] + struct.pack("<Q", 209) + client[32:]]:
            with self.assertRaises(ValueError):
                list(join(broken, worker, 2))
        with self.assertRaises(ValueError):
            list(join(client, worker[:-48], 2))

    def test_saved_phases(self):
        hashes = set()
        report = (BENCH / "phases" / "README.md").read_text()
        for n in (128, 256):
            for variant in ("initial", "phase"):
                data = json.loads((BENCH / "phases" / f"{variant}{n}.json").read_text())
                hashes.add(data["sha256"])
                self.assertEqual(data["options"]["clients"], n)
                self.assertEqual(len(data["trials"]), data["options"]["rounds"])
                self.assertEqual(len(data["trials"]), 6)
                last = ("after_write",) if variant == "initial" else ("until_first", "receive")
                stages = ("before_poll", "in_batch", "read", "dispatch", "write", *last)
                for trial in data["trials"]:
                    self.assertGreater(trial["p50_us"], 0)
                    self.assertLessEqual(trial["p50_us"], trial["p99_us"])
                    full, tail = trial["all"], trial["tail"]
                    count = full["count"]
                    self.assertGreaterEqual(tail["count"], count - 99 * count // 100)
                    self.assertLessEqual(tail["count"], count)
                    self.assertGreaterEqual(tail["total_ns"], round(trial["p99_us"] * 1000) * tail["count"])
                    for part in (full, tail):
                        self.assertLessEqual(0, part["clipped"])
                        self.assertLessEqual(part["clipped"], part["count"])
                        self.assertEqual(tuple(part["stages_ns"]), stages)
                        self.assertEqual(part["total_ns"], sum(part["stages_ns"].values()))
                    for key in stages:
                        self.assertLessEqual(0, tail["stages_ns"][key])
                        self.assertLessEqual(tail["stages_ns"][key], full["stages_ns"][key])
                if variant == "phase":
                    for group in ("all", "tail"):
                        parts = [t[group] for t in data["trials"]]
                        total = sum(r["total_ns"] for r in parts)
                        shares = [sum(r["stages_ns"][k] for r in parts) / total for k in stages]
                        count = sum(r["count"] for r in parts)
                        row = [group.title(), f"{count:,}", *(f"{share:.2%}" for share in shares)]
                        self.assertIn(" | ".join(row), report)
        self.assertEqual(len(hashes), 1)

    def test_paired_reports(self):
        folder = BENCH / "phases"
        report = (folder / "README.md").read_text()
        baseline = json.loads((BENCH / "concurrency.json").read_text())["sha256"]["Akashi"]
        servers = set()
        for n in (128, 256):
            for variant in ("reader", "server"):
                data = json.loads((folder / f"{variant}{n}.json").read_text())
                self.assertEqual(data["options"]["clients"], n)
                self.assertEqual(data["options"]["compare_reader"], variant == "reader")
                self.assertEqual(data["sha256"]["baseline"], baseline)
                self.assertIn("\n".join(paired_rows(data)), report)
                if variant == "server":
                    servers.add(data["sha256"]["current"])
                    continue
                for trial in data["trials"]:
                    for field in ("client_bytes", "client_allocs"):
                        self.assertEqual(trial[field] / trial["count"], trial[field + "_per_request"])
                data["trials"][0]["reuse_body"] = False
                with self.assertRaisesRegex(ValueError, "unexpected reader"):
                    list(paired_rows(data))
                data["sha256"]["current"] = "other"
                with self.assertRaisesRegex(ValueError, "mismatched server"):
                    list(paired_rows(data))
        self.assertEqual(len(servers), 1)
        self.assertNotIn(baseline, servers)
        self.assertIn("\n".join(paired_rows(json.loads((folder / "typed.json").read_text()))), report)


class Allocations(unittest.TestCase):
    def setUp(self):
        calibration = "METER marker 1\nMETER alloc 37\nMETER resize 101\nMETER free 101\nMETER marker 0\n"
        sample = "METER marker 1\nMETER alloc 8\nMETER resize 16\nMETER free 16\nMETER marker 0\n"
        self.trace = "".join(calibration + sample * 3 + f"84 {size} {84+size} 37 101 3\n"
                             for size in (17, 460, 1036, 87))

    def test_byte_totals(self):
        rows = parse_heap(self.trace)
        self.assertEqual([r["requested_bytes"] for r in rows], [24] * 4)
        self.assertEqual(rows[0]["resizes"], [16])

    def test_typed_response_storage(self):
        folder = BENCH / "phases"
        heap = json.loads((folder / "heap.json").read_text())
        cpu = json.loads((folder / "typed.json").read_text())
        self.assertEqual(heap["codegen"], "baseline")
        self.assertTrue(heap["typed"])
        self.assertEqual(cpu["workload"], "typed")
        self.assertFalse(heap["modified"] or cpu["modified"])
        self.assertEqual(heap["baseline"], cpu["baseline"])
        self.assertEqual(heap["current"], cpu["current"])
        rows = heap["results"]
        for label in ("baseline", "current"):
            self.assertEqual([r["body_bytes"] for r in rows[label]], [23, 49, 1037, 15])
            for row in rows[label]:
                self.assertEqual(row["requested_bytes"], sum(row["allocations"] + row["resizes"]))
        for old, new in zip(rows["baseline"][:3], rows["current"][:3]):
            self.assertEqual(old["allocations"], new["allocations"] + [192])
            self.assertEqual(old["resizes"], new["resizes"])
        self.assertEqual(rows["baseline"][-1], rows["current"][-1])

    def test_saved_heap_samples(self):
        before, after = [json.loads((BENCH / "tail" / name).read_text())
                         for name in ("before-reserve.json", "allocations.json")]
        self.assertEqual(before["baseline"], after["baseline"])
        self.assertEqual(before["results"]["baseline"], after["results"]["baseline"])
        for report in (before, after):
            self.assertFalse(report["modified"])
            for label in ("current", "baseline"):
                records = report["results"][label]
                self.assertEqual([r["body_bytes"] for r in records], [17, 460, 1036])
                for row in records:
                    sizes = row["allocations"] + row["resizes"]
                    self.assertGreater(min(sizes), 0)
                    self.assertEqual(sum(sizes), row["requested_bytes"])

    def test_json_stack_and_field(self):
        def read(name):
            return json.loads((BENCH / "json-stack" / name).read_text())

        stack = read("heap.json")
        first = read("field-precheck-heap.json")
        field = read("field-heap.json")
        for heap, codec in [(stack, read("codec.json")), (first, read("field-precheck.json")),
                            (field, read("field-codec.json"))]:
            for report in (heap, codec):
                self.assertFalse(report["modified"])
                self.assertEqual(report["baseline"], heap["baseline"])
                self.assertEqual(report["current"], heap["current"])
                self.assertEqual(report.get("field", False), heap is not stack)
            if heap is not stack:
                self.assertEqual(heap["current"], heap["baseline"])
            for records in heap["results"].values():
                self.assertEqual([r["body_bytes"] for r in records],
                                 [r["body_bytes"] for r in codec["results"]])
                for row in records:
                    self.assertEqual(sum(row["allocations"] + row["resizes"]), row["requested_bytes"])

        self.assertEqual(stack["results"]["current"], first["results"]["baseline"])
        for label in ("baseline", "current"):
            self.assertEqual(first["results"][label], field["results"][label][:3])
        for report, removed in [(stack, 8), (first, 224)]:
            for old, new in zip(report["results"]["baseline"], report["results"]["current"]):
                sizes = old["allocations"].copy()
                sizes.remove(removed)
                self.assertEqual(sizes, new["allocations"])
                self.assertEqual(old["resizes"], new["resizes"])
        self.assertEqual(field["results"]["baseline"][-1]["requested_bytes"], 946)
        selected = field["results"]["current"]
        self.assertEqual([row["allocations"] for row in selected], [[18], [448, 397], [1037], [18]])
        self.assertEqual([row["resizes"] for row in selected], [[], [794], [], []])

    def test_bad_calibration_or_sample(self):
        for broken in (self.trace.replace("resize 101", "resize 102"),
                       self.trace.replace("marker 0", "marker 1", 1),
                       self.trace.replace("alloc 8", "alloc 12", 1),
                       self.trace.replace("METER free 16\n", ""),
                       self.trace.rsplit("84 ", 1)[0]):
            with self.assertRaises(ValueError):
                parse_heap(broken)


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

    def test_p999_uses_all_ties_and_only_clipped_switch_overlaps(self):
        short = [(0, 90)] * 1997
        row = analyze(short + [(100, 100), (400, 100), (700, 110)],
                      [(80, 160, True), (450, 510, False), (715, 760, True)], 1, 1)
        self.assertEqual(row["p999_us"], 0.1)
        self.assertEqual(row["p999_count"], 3)
        self.assertEqual(row["p999_ns"], 310)
        self.assertEqual(row["p999_forced_ns"], 105)
        self.assertEqual(row["p999_off_ns"], 155)
        self.assertEqual(row["p999_majority_off_cpu"], 2)
        self.assertEqual(row["slow"], 0)

    def test_mixed_switches(self):
        row = analyze([(0, 2000)], [(0, 600, True), (1200, 1600, False)], 1, 1)
        self.assertEqual(row["slow_majority_off_cpu"], 1)
        self.assertEqual(row["slow_majority_preempted"], 0)
        self.assertEqual(row["slow_majority_other"], 0)

    def test_saved_traces(self):
        for name in ("tail/baseline", "tail/current", "epoll/initial-trace", "epoll/loaded-trace",
                     "batches/trace", "batches/trace128"):
            data = json.loads((BENCH / f"{name}.json").read_text())
            opts = data["options"]
            self.assertEqual(len(data["trials"]), opts["rounds"])
            for row in data["trials"]:
                self.assertAlmostEqual(row["rps"] * opts["measure_ms"] / 1000, row["count"])
                self.assertTrue(0 < row["p50_us"] <= row["p99_us"])
                self.assertTrue(0 <= row["slow_majority_off_cpu"] <= row["slow"] <= row["count"])
                self.assertTrue(row["slow_preempted"] <= row["preempted"] <= row["count"])
                for category in ("preempted", "other"):
                    majority = row["slow_majority_" + category]
                    overlap = row["slow_preempted" if category == "preempted" else "slow_other_switch"]
                    self.assertTrue(0 <= majority <= overlap <= row["slow"])
                    self.assertLessEqual(majority, row["slow_majority_off_cpu"])

    def test_clock_mismatch(self):
        with self.assertRaisesRegex(ValueError, "do not overlap"):
            analyze([(1, 100)], [(100000, 101000, False)], 1, 1)

    def test_lost_or_incomplete_sequence(self):
        for records in ("PERF_RECORD_LOST", "1.000000001: PERF_RECORD_SWITCH OUT\n" * 2,
                        "1.000000001: PERF_RECORD_SWITCH OUT\n0.000000002: PERF_RECORD_SWITCH IN"):
            with self.assertRaises(ValueError):
                list(switches(records))


class SinglePassDecoder(unittest.TestCase):
    folder = BENCH / "single"

    def load(self, stem):
        return json.loads((self.folder / (stem + ".json")).read_text())

    def test_wire_equivalence_and_benchmark_binaries(self):
        parity = self.load("parity")
        previous = json.loads((BENCH / "depth/parity.json").read_text())
        self.assertEqual(parity["inputs_sha256"], previous["inputs_sha256"])
        self.assertEqual(parity["matches"], previous["matches"])
        mixed = self.load("mixed")
        errors = self.load("rejected")
        candidate = parity["sha256"]["Akashi"]
        self.assertNotEqual(candidate, parity["sha256"]["baseline"])
        self.assertNotEqual(candidate, previous["sha256"]["Akashi"])
        self.assertEqual(mixed["sha256"]["baseline"], parity["sha256"]["baseline"])
        self.assertEqual(errors["sha256"]["baseline"], previous["sha256"]["Akashi"])
        self.assertFalse(mixed["options"].get("rejected"))
        self.assertTrue(errors["options"]["rejected"])
        report = (self.folder / "README.md").read_text()
        for trial in (mixed, errors):
            self.assertEqual(trial["sha256"]["Akashi"], candidate)
            self.assertEqual(trial["options"]["rounds"], 12)
            self.assertEqual(trial["options"]["clients"], 256)
            self.assertIn(render_cost(trial), report)
        servers = self.load("servers")
        self.assertEqual(servers["sha256"]["Akashi"], candidate)
        self.assertEqual(servers["options"]["rounds"], 6)
        for driver in DRIVERS:
            self.assertEqual(servers["sha256"][driver], mixed["sha256"][driver])
            self.assertEqual(servers["sha256"][driver], errors["sha256"][driver])
        self.assertIn(render_cross(servers), report)

    def test_tail_intervals(self):
        trace = self.load("tail")
        self.assertEqual(trace["sha256"], self.load("parity")["sha256"]["Akashi"])
        self.assertEqual(len(trace["trials"]), trace["options"]["rounds"])
        for row in trace["trials"]:
            count = row["p999_count"]
            self.assertTrue(0 < row["p99_us"] <= row["p999_us"])
            self.assertTrue(row["count"] - 999 * row["count"] // 1000 <= count <= row["count"])
            self.assertTrue(0 <= row["p999_majority_off_cpu"] <= count)
            self.assertTrue(0 <= row["p999_forced_ns"] <= row["p999_off_ns"] <= row["p999_ns"])
            self.assertGreaterEqual(row["p999_ns"], count * round(1000 * row["p999_us"]))


class BoundedDecoder(unittest.TestCase):
    folder = BENCH / "depth"

    def test_patch_only_targets_known_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            lib = Path(temp)
            source = lib / "src/parser/direct.rt"
            source.parent.mkdir(parents=True)
            source.write_text("different source")
            with self.assertRaisesRegex(ValueError, "Rason"):
                rason.depth_api(lib)
            self.assertEqual(source.read_text(), "different source")
            source.write_text("pub fn from_slice_with_max_depth<T>() {}")
            self.assertIsNone(rason.depth_api(lib))

    def test_socket_corpus(self):
        digest = sha256()
        cases = list(depth.samples())
        for payload, _ in cases:
            digest.update(len(payload).to_bytes(4, "big"))
            digest.update(payload)
        self.assertEqual(len(cases), 14922)
        self.assertEqual(max(len(body) for body, _ in cases), 65536)
        nested = list(depth.nesting())
        self.assertEqual(len(nested), 60)
        for body, expected in nested:
            count = body.count(b"{") + body.count(b"[")
            self.assertEqual(expected, 201 if count <= 64 else 400)
        result = json.loads((self.folder / "parity.json").read_text())
        self.assertEqual(result["inputs_sha256"], digest.hexdigest())
        self.assertEqual(result["matches"], {"201": 765, "400": 14157})
        self.assertEqual(sum(result["matches"].values()), len(cases))


    def test_same_build_for_decoder_and_socket_trials(self):
        def load(name):
            return json.loads((self.folder / (name + ".json")).read_text())
        cpu = load("decoders")
        parity, costs, servers = load("parity"), load("costs"), load("servers")
        self.assertEqual(cpu["max_depth"], 64)
        self.assertEqual(cpu["patch_sha256"], sha256((self.folder / "direct.patch").read_bytes()).hexdigest())
        for data in (parity, costs, servers):
            self.assertEqual(data["sha256"]["Akashi"], cpu["sha256"])
        self.assertEqual(parity["sha256"]["baseline"], costs["sha256"]["baseline"])
        for driver in DRIVERS:
            self.assertEqual(servers["sha256"][driver], costs["sha256"][driver])
        for key in ("clients", "cpu", "clients_cpu"):
            self.assertEqual(servers["options"][key], costs["options"][key])
        self.assertEqual(servers["options"]["clients"], 256)
        for experiment, durations in [(servers, (1000, 2000)), (costs, (300, 1000))]:
            opts = experiment["options"]
            self.assertEqual((opts["warm_ms"], opts["measure_ms"]), durations)
        self.assertEqual(servers["options"]["rounds"], 6)
        self.assertEqual(costs["options"]["rounds"], 12)
        report = (self.folder / "README.md").read_text()
        self.assertIn(rason.render(cpu), report)
        self.assertIn(render_cross(servers), report)
        self.assertIn(render_cost(costs), report)


class RasonAdapters(unittest.TestCase):
    def test_snapshot_uses_recorded_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            checkout = Path(temp) / "project"
            dest = Path(temp) / "snapshot"
            rason.git("init", "-q", str(checkout))
            for name in ("src", "proofs", "specs", "bench"):
                (checkout / name).mkdir()
                (checkout / name / "sample").write_bytes(b"original")
            rason.git("-C", str(checkout), "add", ".")
            tree = rason.git("-C", str(checkout), "write-tree")
            (checkout / "src/sample").write_bytes(b"changed")
            (checkout / "src/extra").write_bytes(b"untracked")
            rason.snapshot(checkout, tree, dest)
            for name in ("src", "proofs", "specs"):
                self.assertEqual((dest / name / "sample").read_bytes(), b"original")
            self.assertFalse((dest / "src/extra").exists())
            self.assertFalse((dest / "bench").exists())

    def test_balanced_orders(self):
        orders = list(rason.schedule(12))
        self.assertEqual(len(orders), 36)
        triples = [tuple(mode for _, mode in orders[i:i+3]) for i in range(0, 36, 3)]
        self.assertEqual(len(set(triples)), 6)
        for triple in triples:
            self.assertCountEqual(triple, rason.MODES)
            self.assertEqual(triples.count(triple), 2)
        with self.assertRaises(ValueError):
            list(rason.schedule(4))

    def test_saved_timings(self):
        folder = BENCH / "rason"
        data = json.loads((folder / "decoders.json").read_text())
        self.assertEqual(data["rounds"], 12)
        self.assertIn(rason.render(data), (folder / "README.md").read_text())
        self.assertEqual([len(c["JSON"].encode()) for c in rason.cases()], [23, 49, 1037, 15, 923])
        for key, value in [("body", 1), ("step", 1), ("cpu_ns", 30), ("count", 0)]:
            row = data["trials"][0]["samples"][0]
            prior, row[key] = row[key], value
            with self.assertRaises(ValueError):
                rason.validate(data)
            row[key] = prior
        data["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "rotation"):
            rason.validate(data)

    def test_saved_heap(self):
        folder = BENCH / "rason"
        data = json.loads((folder / "heap.json").read_text())
        cpu = json.loads((folder / "decoders.json").read_text())
        previous = json.loads((BENCH / "phases/heap.json").read_text())
        self.assertEqual(data["rason"], cpu["rason"])
        self.assertIn(rason.render(data), (folder / "README.md").read_text())
        heap = data["heap"]
        self.assertEqual(heap["typed"][:4], previous["results"]["current"])
        for mode in ("direct", "guarded"):
            self.assertLess(heap[mode][-1]["requested_bytes"], heap["typed"][-1]["requested_bytes"])
        heap["direct"][0]["requested_bytes"] += 1
        with self.assertRaisesRegex(ValueError, "allocation totals"):
            rason.render(data)

    def test_scanner_comparison(self):
        folder = BENCH / "rason"
        report = (folder / "README.md").read_text()
        cost = json.loads((folder / "simd.json").read_text())
        event = json.loads((folder / "burst.json").read_text())
        baseline = json.loads((BENCH / "costs/trim.json").read_text())
        self.assertIn(render_cost(cost), report)
        self.assertIn(render_cost(event), report)
        self.assertEqual(cost["sha256"]["baseline"], baseline["sha256"]["Akashi"])
        self.assertEqual(cost["sha256"]["Akashi"], event["sha256"]["Akashi"])
        self.assertEqual(cost["options"]["rounds"], 12)
        self.assertEqual(cost["options"]["clients"], 256)
        old = json.loads((BENCH / "costs/burst1.json").read_text())
        self.assertEqual(event["trials"]["Akashi"], old["trials"]["Akashi"])


class ServerCosts(unittest.TestCase):
    def test_rejected_posts(self):
        cases = rejected()
        self.assertTrue(all(c["Status"] == 400 for c in cases))
        self.assertEqual([len(c["JSON"].encode()) for c in cases], [15, 2, 39, 24, 603])
        self.assertEqual([json.loads(c["Body"])["error"] for c in cases],
                         ["expected a string", "required field", "duplicate field",
                          "invalid JSON document", "expected a string"])
        self.assertEqual(json.loads(cases[2]["JSON"], object_pairs_hook=list),
                         [("title", "ok"), ("title", "duplicate")])
        with self.assertRaises(json.JSONDecodeError):
            json.loads(cases[3]["JSON"])
        self.assertEqual(len(json.loads(cases[4]["JSON"])["metadata"]), 64)


    def test_perf_output(self):
        raw = "# measured\n123,,instructions:u,2000,100.00,,\n456,,cycles:u,2001,100.00,,\n"
        self.assertEqual(counters(raw), {"instructions": 123, "cycles": 456})
        for bad in (raw.replace("123", "<not counted>"), raw.replace("100.00", "97.25"),
                    raw.replace("cycles:u", "cache-misses:u"), raw + raw):
            with self.assertRaises(ValueError):
                counters(bad)

    def test_pair_positions(self):
        order = list(cost_schedule(12, False))
        self.assertEqual(len(order), 96)
        for i in range(0, len(order), 2):
            number, peer, client, app = order[i]
            self.assertEqual(order[i + 1][:3], (number, peer, client))
            self.assertEqual((app, order[i+1][-1]), ("Akashi", peer) if number % 2 else (peer, "Akashi"))
        for position in range(4):
            self.assertCountEqual([r[1:3] for r in order[position*2::8]],
                                  [(p, c) for p in PEERS for c in DRIVERS] * 3)
        with self.assertRaises(ValueError):
            list(cost_schedule(2, False))

    def test_checked_in_costs(self):
        folder = BENCH / "costs"
        report = (folder / "README.md").read_text()
        original = json.loads((BENCH / "cross/servers.json").read_text())["sha256"]
        for name in ("peers", "trim", "repeat", "burst1", "burst256"):
            comparing = name in ("trim", "repeat")
            data = json.loads((folder / f"{name}.json").read_text())
            self.assertIn(render_cost(data), report)
            if name.startswith("burst"):
                self.assertEqual(data["clients"], int(name[5:]))
                self.assertEqual(data["repeats"], 2)
                heap = json.loads((BENCH / "phases/heap.json").read_text())["results"]["current"]
                for old, row in zip(heap * 2, data["trials"]["Akashi"], strict=True):
                    observed = [(op, size) for op, size, n in row["heap"] for _ in range(n)]
                    expected = [("alloc", size) for size in old["allocations"]]
                    expected += [("resize", size) for size in old["resizes"]]
                    self.assertCountEqual(observed, expected * data["clients"])
            else:
                self.assertEqual(data["options"]["rounds"], 12)
                self.assertEqual(data["options"]["clients"], 256)
                self.assertEqual(bool(data["options"]["baseline"]), comparing)
                if name == "repeat":
                    first = json.loads((folder / "trim.json").read_text())
                    self.assertEqual(first["sha256"], data["sha256"])
                    for key in ("cpu", "clients_cpu", "warm_ms", "measure_ms"):
                        self.assertEqual(first["options"][key], data["options"][key])
            for key, digest in data["sha256"].items():
                if comparing and key == "Akashi":
                    self.assertNotEqual(digest, original["Akashi"])
                else:
                    self.assertEqual(digest, original["Akashi" if key == "baseline" else key])

    def test_reject_missing_events(self):
        data = json.loads((BENCH / "costs/burst256.json").read_text())
        data["trials"]["Akashi"][0]["calls"].pop("read")
        with self.assertRaisesRegex(ValueError, "incomplete burst"):
            render_cost(data)
        data = json.loads((BENCH / "costs/peers.json").read_text())
        data["trials"][0]["instructions"] = 0
        with self.assertRaisesRegex(ValueError, "instructions"):
            render_cost(data)
        data["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "rotation"):
            render_cost(data)


class CrossClient(unittest.TestCase):
    def test_balanced_clients(self):
        order = list(cross_schedule(6, False))
        self.assertEqual(len(order), 72)
        for i in range(0, len(order), 2):
            number, app, client = order[i]
            self.assertEqual(order[i + 1][:2], (number, app))
            self.assertEqual((client, order[i + 1][2]), DRIVERS if number % 2 else DRIVERS[::-1])
        for position in range(6):
            self.assertCountEqual([app for _, app, _ in order[position*2::12]], SERVERS)
        with self.assertRaises(ValueError):
            list(cross_schedule(5, False))

    def test_four_way_rotation(self):
        treatments = [(app, client) for app in ("baseline", "Akashi") for client in DRIVERS]
        order = [row[1:] for row in cross_schedule(4, True)]
        for i in range(4):
            self.assertCountEqual(order[i::4], treatments)
        self.assertCountEqual([(a, b) for i, (a, b) in enumerate(zip(order, order[1:])) if i % 4 != 3],
                              [(a, b) for a in treatments for b in treatments if a != b])
        with self.assertRaises(ValueError):
            list(cross_schedule(6, True))

    def test_cross_reports(self):
        folder = BENCH / "cross"
        published = (folder / "README.md").read_text()
        earlier = json.loads((BENCH / "phases/server256.json").read_text())["sha256"]
        hashes = {}
        for name, rounds in [("servers", 6), ("headers", 12)]:
            data = json.loads((folder / f"{name}.json").read_text())
            self.assertIn(render_cross(data), published)
            self.assertEqual(data["options"]["clients"], 256)
            self.assertEqual(data["options"]["rounds"], rounds)
            self.assertEqual(data["sha256"]["Akashi"], earlier["current"])
            self.assertEqual({t["threads"] for t in data["trials"] if t["client"] == "Rust"}, {6})
            if name == "servers":
                hashes = data["sha256"]
                original = json.loads((BENCH / "concurrency.json").read_text())["sha256"]
                for app in set(SERVERS) - {"Akashi"}:
                    self.assertEqual(hashes[app], original[app])
            else:
                self.assertEqual(data["sha256"]["baseline"], earlier["baseline"])
                for client in DRIVERS:
                    self.assertEqual(data["sha256"][client], hashes[client])

    def test_corrupted_cross_trials(self):
        raw = (BENCH / "cross" / "servers.json").read_text()
        for key, value, reason in (("count", 10, "request count"), ("min_count", 0, "per-connection"),
                                   ("p999_us", 0, "latency"), ("client", "Rust", "out-of-order"),
                                   ("load1", float("nan"), "load average")):
            data = json.loads(raw)
            data["trials"][0][key] = value
            with self.assertRaisesRegex(ValueError, reason):
                render_cross(data)
        data = json.loads(raw)
        data["trials"][1]["threads"] = 1
        with self.assertRaisesRegex(ValueError, "worker counts"):
            render_cross(data)
        data["sha256"]["Rust"] = data["sha256"]["Go"]
        with self.assertRaisesRegex(ValueError, "identical builds"):
            render_cross(data)

    def test_client_specific_leaders_and_ties(self):
        groups = {}
        for driver in DRIVERS:
            for app in ("A", "B"):
                high = (app == "A") == (driver == "Rust")
                groups[driver, app] = [
                    dict(rps=200 if high else 100, p50_us=10, p99_us=20, p999_us=40 if high else 30),
                    dict(rps=100, p50_us=10, p99_us=20, p999_us=40),
                ]
        results = list(scorecard(groups))
        self.assertEqual([(driver, app) for driver, app, _, _ in results],
                         [("Go", "B"), ("Go", "A"), ("Rust", "A"), ("Rust", "B")])
        self.assertEqual(results[0][2]["rps"], 150)
        self.assertEqual(results[0][3], {"rps": 2, "p99_us": 2, "p999_us": 1})


class Posts(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((BENCH / "posts.json").read_text())

    def test_high_rotation(self):
        trials = list(schedule(SERVERS, 6, True))
        self.assertEqual(len(trials), 108)
        for i in range(3):
            self.assertCountEqual([t[1] for t in trials[i*6::18]], [64, 128, 256] * 2)
        for clients in (64, 128, 256):
            order = [app for _, n, app in trials if n == clients]
            for i in range(6):
                self.assertCountEqual(order[i::6], SERVERS)
                self.assertCountEqual(order[i*6:i*6+6], SERVERS)
            pairs = [(a, b) for i, (a, b) in enumerate(zip(order, order[1:])) if i % 6 != 5]
            self.assertCountEqual(pairs, [(a, b) for a in SERVERS for b in SERVERS if a != b])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            list(schedule(SERVERS, 5, True))

    def test_high_trial_accounting(self):
        data = self.data
        data["options"]["high"] = True
        metrics = dict(p50_us=100.0, p99_us=200.0, p999_us=300.0)
        data["trials"] = [
            dict(round=i, clients=n, app=name, count=n * 10, min_count=9, max_count=11,
                 rps=n * 10000 / data["options"]["measure_ms"], **metrics)
            for i, n, name in schedule(data["servers"], 6, True)
        ]
        data["medians"] = {
            str(n): {name: dict(rps=n * 10000 / data["options"]["measure_ms"], **metrics)
                     for name in data["servers"]} for n in (64, 128, 256)
        }
        self.assertEqual(len(validate(data)), 18)
        first = data["trials"][0]
        for key, wrong, reason in [("p999_us", 199, "latency"), ("min_count", 0, "per-connection"),
                                   ("min_count", 10, "per-connection"), ("max_count", 10, "per-connection")]:
            with self.subTest(key=key, wrong=wrong):
                data["trials"][0] = {**first, key: wrong}
                with self.assertRaisesRegex(ValueError, reason):
                    validate(data)
        data["trials"][0] = first
        data["medians"]["256"]["Akashi"]["p999_us"] = 0
        with self.assertRaisesRegex(ValueError, "median"):
            validate(data)

    def test_high_report(self):
        data = json.loads((BENCH / "concurrency.json").read_text())
        self.assertEqual(data["sha256"], self.data["sha256"])
        self.assertTrue(data["options"]["high"])
        self.assertEqual(len(data["trials"]), 108)
        self.assertEqual(len(validate(data)), 18)
        self.assertIn(summary_table(data), (BENCH.parent / "README.md").read_text())
        output = StringIO()
        with redirect_stdout(output):
            render(data)
        self.assertEqual(output.getvalue(), (BENCH / "concurrency.md").read_text())
        data["trials"][6], data["trials"][12] = data["trials"][12], data["trials"][6]
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            validate(data)

    def test_complete_report(self):
        self.assertEqual(len(validate(self.data)), 2 * len(self.data["servers"]))

    def test_post_build_and_latency_ranges(self):
        profile = json.loads((BENCH / "strings/profile.json").read_text())
        self.assertEqual(self.data["sha256"]["Akashi"], profile["sha256"]["current"])
        report = (BENCH / "posts.md").read_text().splitlines()
        for clients in (1, 16):
            for app in self.data["servers"]:
                tails = [r["p99_us"] for r in self.data["trials"]
                         if r["app"] == app and r["clients"] == clients]
                rows = [r for r in report if r.startswith(f"| {clients} | {app} |")]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].split("|")[7].strip(), f"{min(tails):,.1f}–{max(tails):,.1f}")

    def test_published_tables(self):
        self.assertIn(summary_table(self.data), (BENCH.parent / "README.md").read_text())
        output = StringIO()
        with redirect_stdout(output):
            render(self.data)
        self.assertEqual(output.getvalue(), (BENCH / "posts.md").read_text())

    def test_leaders_by_round_and_connection_count(self):
        rows = [dict(round=i, clients=n, app=name, rps=rps, p99_us=p99)
                for i, n, name, rps, p99 in [
                    (1, 1, "a", 10, 5), (1, 1, "b", 10, 6),
                    (2, 1, "a", 9, 4), (2, 1, "b", 8, 4),
                    (1, 16, "a", 20, 9), (1, 16, "b", 21, 8)]]
        self.assertEqual(leaders(rows), {
            (1, "a", "rps"): 2, (1, "b", "rps"): 1,
            (1, "a", "p99_us"): 2, (1, "b", "p99_us"): 1,
            (16, "b", "rps"): 1, (16, "b", "p99_us"): 1,
        })

    def test_executable_hashes(self):
        hashes = {app: "a" * 64 for app in self.data["servers"]}
        self.data["sha256"] = hashes
        validate(self.data)
        hashes["Akashi"] = "truncated"
        with self.assertRaisesRegex(ValueError, "executable"):
            validate(self.data)
        del hashes["Akashi"]
        with self.assertRaisesRegex(ValueError, "executable"):
            validate(self.data)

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
    def test_refresh_read_only_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp) / "cli"
            candidate = Path(temp) / "events16"
            original.write_bytes(b"new")
            original.chmod(0o555)
            candidate.write_bytes(b"old")
            candidate.chmod(0o555)
            with candidate.open("rb") as previous:
                install(original, candidate)
                self.assertEqual(previous.read(), b"old")
            self.assertEqual(candidate.read_bytes(), b"new")
            self.assertEqual(candidate.stat().st_mode, original.stat().st_mode)

    def test_event_batches_keep_accept_limit(self):
        source = (BENCH.parent / "src/runtime.rt").read_text()
        for size in SIZES:
            body = variant(source, size)
            self.assertIn(f"const BATCH: usize = {size};", body)
            self.assertIn("for _ in 0..64 {", body)
            self.assertIn("epoll_wait(ep, &mut events, BATCH as u32", body)
        with self.assertRaisesRegex(ValueError, "batch settings"):
            variant(source + source, 16)

    def test_variant_rotation(self):
        for n in (1, 2, 3, 4, 6):
            labels = list(range(n))
            orders = rotation(labels)
            self.assertEqual(len(orders), n)
            for order in orders:
                self.assertCountEqual(order, labels)
            for position in zip(*orders):
                self.assertCountEqual(position, labels)
            if n % 2 == 0:
                self.assertCountEqual([(a, b) for order in orders for a, b in zip(order, order[1:])],
                                      [(a, b) for a in labels for b in labels if a != b])

    def test_pairing(self):
        # A large shift in load can reverse the comparison of separate medians.
        old, new = [1, 100, 102, 105], [2, 10, 103, 106]
        self.assertLess(median(new), median(old))
        self.assertIn("+1.0% | 1/4", compare("cpu", old, new, 4))
        self.assertIn("+1.0% | 3/4", compare("rps", old, new, 4, higher=True))
        with self.assertRaisesRegex(ValueError, "incomplete pairs"):
            compare("cpu", old, new[:-1], 4)
        with self.assertRaisesRegex(ValueError, "nonpositive"):
            compare("cpu", [0], [1], 1)
        data = json.loads((BENCH / "tail/plain-profile.json").read_text())
        data["trials"].reverse()
        with self.assertRaisesRegex(ValueError, "alternating"):
            list(paired_rows(data))

    def test_published_pair_tables(self):
        report = (BENCH / "tail/README.md").read_text()
        for version in ("plain", "reserved"):
            rows = []
            for benchmark in ("codec", "profile"):
                data = json.loads((BENCH / f"tail/{version}-{benchmark}.json").read_text())
                rows.extend(paired_rows(data))
            self.assertIn("\n".join(rows), report)

    def test_json_stack_tables(self):
        folder = BENCH / "json-stack"
        report = (folder / "README.md").read_text()
        for names in (("codec", "profile"), ("field-precheck",), ("field-codec",)):
            rows = []
            for name in names:
                rows.extend(paired_rows(json.loads((folder / f"{name}.json").read_text())))
            self.assertIn("\n".join(rows), report)

    def test_string_comparisons(self):
        folder = BENCH / "strings"
        report = (folder / "README.md").read_text()
        profile = json.loads((folder / "profile.json").read_text())
        self.assertEqual(profile["options"]["rounds"], 12)
        self.assertEqual(set(profile["sha256"]), {"current", "baseline", "bounds"})
        self.assertEqual(len(set(profile["sha256"].values())), 3)
        self.assertIn("\n".join(paired_rows(profile)), report)
        baseline, current = set(), set()
        for name in ("full", "field"):
            data = json.loads((folder / f"{name}.json").read_text())
            self.assertFalse(data["modified"])
            self.assertEqual(data["field"], name == "field")
            self.assertEqual(data["baseline_field"], data["field"])
            self.assertEqual(data["rounds"], 10)
            self.assertIn("\n".join(paired_rows(data)), report)
            baseline.add(data["baseline"])
            current.add(data["current"])
        self.assertEqual(len(baseline), 1)
        self.assertEqual(len(current), 1)
        self.assertNotEqual(baseline, current)

    def test_variant_pairing(self):
        data = json.loads((BENCH / "epoll/rotation.json").read_text())
        self.assertEqual(len(list(paired_rows(data))), 12)
        data["trials"][2], data["trials"][3] = data["trials"][3], data["trials"][2]
        with self.assertRaisesRegex(ValueError, "alternating"):
            list(paired_rows(data))

    def test_ohkami_comparisons(self):
        def digests(name):
            return json.loads((BENCH / f"epoll/{name}.json").read_text())["sha256"]
        first = digests("ohkami-before")
        variants = digests("rotation")
        self.assertEqual(variants, digests("repeat"))
        self.assertEqual(first["current"], variants["baseline"])
        self.assertEqual(digests("clock")["current"], variants["clock"])
        for name in ("edge", "clock"):
            comparison = digests(f"ohkami-{name}")
            self.assertEqual(first["baseline"], comparison["baseline"])
            self.assertEqual(comparison["current"], variants[name])

    def test_epoll_report(self):
        report = (BENCH / "epoll/README.md").read_text()
        for name in ("rotation", "repeat", "ohkami-clock"):
            data = json.loads((BENCH / f"epoll/{name}.json").read_text())
            self.assertIn("\n".join(paired_rows(data)), report)

    def test_batch_experiment(self):
        folder = BENCH / "batches"
        normal = json.loads((folder / "rotation.json").read_text())
        small = json.loads((folder / "rotation128.json").read_text())
        self.assertEqual(normal["sha256"], small["sha256"])
        for n, data, path in [(128, small, "trace128.json"), (256, normal, "trace.json")]:
            with self.subTest(clients=n):
                self.check_batches(folder, data, n, path)
                repeat = json.loads((folder / f"repeat{n}.json").read_text())
                self.assertEqual(repeat["sha256"], {"baseline": data["sha256"]["baseline"],
                                                    "current": data["sha256"]["events128"]})
                self.assertEqual(repeat["options"]["clients"], n)
                self.assertEqual(repeat["options"]["rounds"], 12)
                self.assertIn("\n".join(paired_rows(repeat)), (folder / "README.md").read_text())

    def check_batches(self, folder, data, n, path):
        trace = json.loads((folder / path).read_text())
        high = json.loads((BENCH / "concurrency.json").read_text())
        self.assertEqual(trace["sha256"], high["sha256"]["Akashi"])
        self.assertEqual(data["sha256"]["baseline"], trace["sha256"])
        self.assertEqual(len(set(data["sha256"].values())), 4)
        self.assertEqual(trace["options"]["clients"], n)
        self.assertEqual(data["options"]["clients"], n)
        self.assertEqual(data["options"]["rounds"], 12)
        self.assertIn("\n".join(paired_rows(data)), (folder / "README.md").read_text())
        for row in data["trials"]:
            self.assertTrue(0 < row["p50_us"] <= row["p99_us"] <= row["p999_us"])
            self.assertTrue(0 < row["min_count"] <= row["count"] / n <= row["max_count"])

    def test_scheduler_accounting(self):
        for filename in ("profile-json.json", "profile.json", "tail/profile.json",
                         "tail/poll-experiment.json", "tail/syntax-only.json", "tail/plain-profile.json",
                         "tail/reserved-profile.json", "epoll/ohkami-before.json", "epoll/clock.json",
                         "epoll/edge.json", "epoll/rotation.json", "epoll/ohkami-edge.json",
                         "epoll/ohkami-clock.json", "epoll/repeat.json", "json-stack/profile.json",
                         "strings/profile.json", "batches/rotation.json", "batches/rotation128.json",
                         "batches/repeat128.json", "batches/repeat256.json",
                         "phases/reader128.json", "phases/reader256.json",
                         "phases/server128.json", "phases/server256.json"):
            data = json.loads((BENCH / filename).read_text())
            variants = [v.split("=", 1)[0] for v in data["options"].get("variant", [])]
            metrics = 5 if "p999_us" in data["medians"]["baseline"] else 4
            if data["options"].get("compare_reader"):
                metrics += 2
            self.assertEqual(len(list(paired_rows(data))), metrics * (1 + len(variants)))
            opts = data["options"]
            rows = data["trials"]
            labels = ["current", "baseline"] + variants
            self.assertEqual(set(data["sha256"]), set(labels))
            self.assertEqual(len(rows), len(labels) * opts["rounds"])
            for position in range(len(labels)):
                self.assertCountEqual([r["binary"] for r in rows[position::len(labels)]],
                                      labels * (opts["rounds"] // len(labels)))
            for r in rows:
                self.assertGreater(r["count"], 0)
                self.assertAlmostEqual(r["rps"] * opts["measure_ms"] / 1000, r["count"])
                self.assertAlmostEqual(r["cpu_ns"] / r["count"] / 1000, r["cpu_us_per_request"])
                self.assertAlmostEqual(r["waiting_ns"] / 1e6, r["waiting_ms"])
            for label in labels:
                for key, value in data["medians"][label].items():
                    self.assertEqual(value, median(r[key] for r in rows if r["binary"] == label))

    def test_codec_accounting(self):
        for filename in ("codec-wall.json", "codec.json", "tail/codec.json", "tail/plain-codec.json",
                         "tail/reserved-codec.json", "json-stack/codec.json",
                         "json-stack/field-precheck.json", "json-stack/field-codec.json",
                         "strings/full.json", "strings/field.json", "phases/typed.json"):
            data = json.loads((BENCH / filename).read_text())
            sizes = [23, 49, 1037, 15] if filename == "phases/typed.json" else [17, 460, 1036]
            if filename in ("json-stack/field-codec.json", "strings/full.json", "strings/field.json"):
                sizes.append(87)
            if filename != "codec-wall.json":
                self.assertEqual(len(list(paired_rows(data))), len(sizes))
            self.assertEqual([r["body_bytes"] for r in data["results"]], sizes)
            for result in data["results"]:
                self.assertEqual(result["step"], result["head_bytes"] + result["body_bytes"])
                for label in ("baseline", "current"):
                    trials = result["trials"][label]
                    self.assertEqual(len(trials), data["rounds"])
                    self.assertEqual(result["median_ns"][label],
                                     median(t["elapsed_ns"] / t["requests"] for t in trials))
                    if filename != "codec-wall.json":
                        self.assertGreaterEqual(min(t["cpu_ns"] for t in trials), 50_000_000)
                        self.assertEqual(result["median_cpu_ns"][label],
                                         median(t["cpu_ns"] / t["requests"] for t in trials))


if __name__ == "__main__":
    unittest.main()
