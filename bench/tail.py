"""Align loopback request intervals with a single Akashi worker's perf switches."""
import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from posts import check, workload
from run import APPS, ROOT, load_client, server


def switches(text):
    # An initial IN or final OUT can be outside the recording window. Use
    # only complete pairs. Reject gaps rather than spanning missing events.
    start = None
    last = None
    for line in text.splitlines():
        if "PERF_RECORD_LOST" in line:
            raise ValueError("lost perf data")
        if "PERF_RECORD_SWITCH " not in line:
            continue
        match = re.search(r"(\d+)\.(\d{9}): PERF_RECORD_SWITCH (IN|OUT)( preempt)?\s*$", line)
        if not match:
            raise ValueError(line)
        stamp = int(match[1]) * 10**9 + int(match[2])
        if last is not None and stamp < last:
            raise ValueError("clock moved backwards")
        if match[3] == "OUT":
            if start is not None:
                raise ValueError("missing switch in")
            start = stamp
            preempt = bool(match[4])
        elif start is not None:
            yield start, stamp, preempt
            start = None
        elif last is not None:
            raise ValueError("missing switch out")
        last = stamp


def analyze(spans, intervals, duration_ms, threshold_us):
    # Interval ends are ordered. Binary search skips switches before a request.
    ends = [end for _, end, _ in intervals]
    samples = []
    aligned = False
    slow = overlap = majority = other_switch = mostly_other = mostly_off = preempted = 0
    for start, ns in spans:
        if ns <= 0:
            raise ValueError("invalid duration")
        stop = start + ns
        if intervals and start < ends[-1] and stop > intervals[0][0]:
            aligned = True
        i = bisect_right(ends, start)
        forced = other = 0
        while i < len(intervals) and intervals[i][0] < stop:
            begin, end, preempt = intervals[i]
            amount = min(end, stop) - max(begin, start)
            if preempt:
                forced += amount
            else:
                other += amount
            i += 1
        samples.append((ns, forced, other))
        preempted += forced > 0
        if ns >= threshold_us * 1000:
            slow += 1
            overlap += forced > 0
            majority += 2 * forced >= ns
            other_switch += other > 0
            mostly_other += 2 * other >= ns
            mostly_off += 2 * (forced + other) >= ns
    if not samples:
        raise ValueError("no requests")
    if not aligned:
        raise ValueError("switch times and client timestamps do not overlap")
    # Include every tie at the client percentile, even across the cutoff.
    samples.sort()
    n = len(samples)
    cutoff = samples[999 * n // 1000][0]
    tail = samples[bisect_left(samples, (cutoff,)):]
    return dict(count=n, rps=n * 1000 / duration_ms, p50_us=samples[n // 2][0] / 1000,
                p99_us=samples[99 * n // 100][0] / 1000, p999_us=cutoff / 1000,
                p999_count=len(tail), p999_ns=sum(ns for ns, _, _ in tail),
                p999_off_ns=sum(f + o for _, f, o in tail), p999_forced_ns=sum(f for _, f, _ in tail),
                p999_majority_off_cpu=sum(2 * (f + o) >= ns for ns, f, o in tail),
                preempted=preempted, slow=slow,
                slow_preempted=overlap, slow_majority_preempted=majority, slow_other_switch=other_switch,
                slow_majority_other=mostly_other, slow_majority_off_cpu=mostly_off)


def trial(exe, client, args):
    cases = workload()
    with tempfile.TemporaryDirectory() as tmp, server(
            ["taskset", "-c", args.cpu, exe, "json"], with_pid=True) as (port, pid):
        check(port, exe, cases)
        trace = Path(tmp) / "switches.data"
        config = dict(Port=port, Clients=args.clients, WarmMS=args.warm_ms,
                      MeasureMS=args.measure_ms, Trace=True, Cases=cases)
        command = ["perf", "record", "-m", str(args.mmap_pages), "--switch-events", "-e", "dummy:u", "--clockid", "realtime",
                   "-p", str(pid), "-o", trace, "--", "taskset", "-c", args.clients_cpu, client]
        raw = subprocess.check_output(command, input=json.dumps(config).encode(),
                                      timeout=15 + (args.warm_ms + args.measure_ms) / 1000)
        events = subprocess.check_output(["perf", "script", "-i", trace, "--show-switch-events", "--show-lost-events", "--ns"],
                                         text=True)
    intervals = list(switches(events))
    if not intervals:
        raise ValueError("no complete perf switch pairs")
    return analyze(struct.iter_unpack("<qq", raw), intervals, args.measure_ms, args.threshold_us)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=16)
    parser.add_argument("--warm-ms", type=int, default=500)
    parser.add_argument("--measure-ms", type=int, default=1500)
    parser.add_argument("--binary", type=Path, default=Path(APPS["Akashi"][0]))
    parser.add_argument("--mmap-pages", type=int, default=64, help="perf ring size in pages")
    parser.add_argument("--threshold-us", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if min(args.clients, args.rounds, args.threshold_us, args.measure_ms) <= 0 or args.warm_ms < 0:
        parser.error("expected positive counts and durations with nonnegative warmup")
    if args.mmap_pages <= 0 or args.mmap_pages & (args.mmap_pages - 1):
        parser.error("--mmap-pages must be a positive power of two")
    exe = args.binary.resolve()
    rows = []
    with load_client() as client:
        for _ in range(args.rounds):
            row = trial(exe, client, args)
            print(row, flush=True)
            rows.append(row)
    if args.out:
        data = dict(sha256=sha256(exe.read_bytes()).hexdigest(), options=vars(args), trials=rows)
        args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
