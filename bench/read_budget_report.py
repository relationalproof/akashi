"""Audit paired read budgets, sustained response counts, socket calls and memory."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from paired import rotation
from pipeline import DEPTHS
from pipeline_io import COUNT, READ, WRITE
from pipeline_report import validate_calls, validate_trial
from placement import validate_groups
from read_budget import BUILDS, SUSTAINED, TARGET, schedule

STAGES = ("idle", "complete", "partial", "resumed", "pipeline")


def validate(data, io):
    check_hashes(data, (*BUILDS, "Rust"))
    validate_groups(data["groups"], data["cores"])
    if data["clients"] != 32 or data["warm_ms"] != 400 or io["sha256"] != data["sha256"]:
        raise ValueError("unexpected configuration or executable")
    trials = data["trials"]
    order = [(r["round"], r["core"], r["depth"], r["app"], r["duration"]) for r in trials]
    if order != list(schedule(data["groups"])):
        raise ValueError("incomplete or reordered trials")
    for r in trials:
        validate_trial(r, data["clients"], r["duration"] * 1000)
        windows, drain = r["seconds"], r["outside_seconds"]
        if (len(windows) != r["duration"] or sum(windows) + drain != r["count"]
                or any(type(n) is not int or n < 0 or n % r["depth"] for n in [*windows, drain])
                or not data["clients"] * r["depth"] <= drain <= data["clients"] * max(4, r["depth"])):
            raise ValueError("invalid per-second counts or drain")

    if (io["requests"] != COUNT or set(io["servers"]) != set(BUILDS)
            or io["cpu"] != data["groups"][0][0] or io["clients"] != 1024 or io["depth"] != 32):
        raise ValueError("incomplete resource comparison")
    sizes = set()
    for traces in io["servers"].values():
        if set(traces) != set(map(str, DEPTHS)):
            raise ValueError("missing socket trace")
        for depth, trace in traces.items():
            validate_calls(trace)
            sizes.add((trace["read_bytes"], trace["written_bytes"]))
            for calls in (READ, WRITE):
                if call_count(trace, calls) < COUNT // int(depth):
                    raise ValueError("fewer calls than closed-loop batches")
    if len(sizes) != 1:
        raise ValueError("inconsistent wire sizes")
    expected = [(i, app) for i, order in enumerate(rotation(BUILDS), 1) for app in order]
    if [(r["round"], r["app"]) for r in io["snapshots"]] != expected:
        raise ValueError("missing or reordered memory measurements")
    for r in io["snapshots"]:
        if r["responses"] != (io["depth"] + 2) * io["clients"] or min(r[k] for k in STAGES) <= 0:
            raise ValueError("invalid RSS snapshot")


def call_count(trace, names):
    return sum(trace["calls"].get(name, 0) for name in names)


def rps(row):
    return row["count"] * 1e9 / row["elapsed_ns"]


def hit_count(seconds):
    return sum(n >= TARGET for n in seconds)


def render(data, io):
    validate(data, io)
    short = defaultdict(list)
    long = []
    rows = data["trials"]
    loads = [r["load1"] for r in rows]
    for r in rows:
        if r["duration"] == SUSTAINED:
            long.append(r)
        else:
            short[r["core"], r["depth"], r["app"]].append(r)
    lines = [f'{sum(r["count"] for r in rows):,} checked responses in {len(rows)} timed trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.', "",
             "### Ten consecutive seconds at depth 32", "",
             "| CPU | Build | Minimum/s | Median/s | Seconds ≥ 1M | CPU ns/request | CPU seconds | Batch p99 µs |",
             "|---:|---|---:|---:|---:|---:|---:|---:|"]
    for row in sorted(long, key=lambda r: (int(r["core"]), BUILDS.index(r["app"]))):
        counts = row["seconds"]
        hits = hit_count(counts)
        lines.append(f'| {row["core"]} | {row["app"]} | {min(counts):,} | {median(counts):,.0f} | '
                     f'{hits}/{len(counts)} | {row["cpu_ns"]/row["count"]:,.0f} | '
                     f'{row["cpu_ns"]/1e9:.2f} | {row["batch_p99_ns"]/1000:,.1f} |')
    passed = [app for app in BUILDS if all(hit_count(r["seconds"]) == SUSTAINED
                                          for r in long if r["app"] == app)]
    verdict = (", ".join(passed) + " met" if passed else "No build met")
    lines.extend(["", verdict + " the target in every full second on both CPUs."])
    lines.extend(["", "### Four paired rounds per CPU and depth", "",
                  "| CPU | Depth | Build | Requests/s | Δ vs. 8 KiB | Faster rounds | CPU ns/request | Batch p99 µs |",
                  "|---:|---:|---|---:|---:|---:|---:|---:|"])
    for core, _ in data["groups"]:
        for depth in DEPTHS:
            for app in BUILDS:
                group = short[core, depth, app]
                rates = list(map(rps, group))
                change = wins = "—"
                if app.endswith("16"):
                    base = short[core, depth, app.removesuffix("16") + "8"]
                    ratios = [a/rps(b) for a, b in zip(rates, base, strict=True)]
                    change = f"{median(ratios)-1:+.1%}"
                    wins = f"{sum(r > 1 for r in ratios)}/{len(group)}"
                cpu = median(r["cpu_ns"]/r["count"] for r in group)
                p99 = median(r["batch_p99_ns"] for r in group) / 1000
                lines.append(f"| {core} | {depth} | {app} | {median(rates):,.0f} | {change} | {wins} | "
                             f"{cpu:,.0f} | {p99:,.1f} |")
    lines.extend(["", "### Successful socket reads / writes per 128 requests", "",
                  "| Build | " + " | ".join(f"Depth {d}" for d in DEPTHS) + " |",
                  "|---|" + "---:|" * len(DEPTHS)])
    for app in BUILDS:
        calls = []
        for d in DEPTHS:
            trace = io["servers"][app][str(d)]
            calls.append(f"{call_count(trace, READ)} / {call_count(trace, WRITE)}")
        lines.append(f"| {app} | " + " | ".join(calls) + " |")
    lines.extend(["", "### Median process RSS in MiB with 1,024 connections", "",
                  "| Build | Idle | Complete | Partial | Resumed | After depth 32 |",
                  "|---|---:|---:|---:|---:|---:|"])
    for app in BUILDS:
        group = [r for r in io["snapshots"] if r["app"] == app]
        values = [f"{median(r[k] for r in group)/1024:.2f}" for k in STAGES]
        lines.append(f"| {app} | " + " | ".join(values) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("io", type=Path)
    args = parser.parse_args()
    print(render(json.loads(args.timing.read_text()), json.loads(args.io.read_text())))
