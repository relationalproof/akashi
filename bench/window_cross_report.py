"""Verify matched server windows and report latency, throughput and CPU time."""
import argparse
import json
from pathlib import Path
from statistics import median

from pipeline import eligible
from saturation import overloaded
from saturation_report import full_rate
from window_cross import APPS, CELLS, DEPTHS, audit
from windows_report import cpu


def preflight(probes):
    yield "| Server | Depth 1 | Depth 4 | Depth 8 |"
    yield "|---|---:|---:|---:|"
    for app in APPS:
        cells = []
        for depth in DEPTHS:
            attempts = probes[app][str(depth)]
            cells.append(f'{sum(r["completed"] == depth for r in attempts)}/{len(attempts)}')
        yield f"| {app} | " + " | ".join(cells) + " |"


def match(groups, metric, higher=False):
    # Each column has the same core/round order. Compare against the
    # best peer in that specific round, which can change between trials.
    others = [rows for name, rows in groups.items() if name != "Akashi"]
    ratios = []
    for ref, *peers in zip(groups["Akashi"], *others, strict=True):
        best = (max if higher else min)(map(metric, peers))
        ratios.append(metric(ref) / best)
    wins = sum(v > 1 if higher else v < 1 for v in ratios)
    return f"{median(ratios)-1:+.1%} | {wins}/{len(ratios)}"


def paired(groups):
    yield "| Offered/s | Depth | Servers | p99.9 change | Wins | Full/s change | Wins | CPU change | Wins |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    for rate, depth in CELLS:
        cell = groups[rate, depth]
        latency = match(cell, lambda r: r["p999_us"])
        yield (f"| {rate:,} | {depth} | {len(cell)} | {latency} | "
               f"{match(cell, full_rate, True)} | {match(cell, cpu)} |")


def details(groups, core):
    yield "| Offered/s | Depth | Server | p99 ms | p99.9 ms | Release p99.9 ms | Full/s | CPU ns/req | Pending | Overload |"
    yield "|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|"
    for rate, depth in CELLS:
        for name, rows in groups[rate, depth].items():
            trials = [r for r in rows if r["core"] == core]
            p99, p999, release = (median(r[k] for r in trials)/1000
                                  for k in ("p99_us", "p999_us", "release_p999_us"))
            pending = median(r["past_end"] / r["count"] for r in trials)
            yield (f"| {rate:,} | {depth} | {name} | {p99:,.2f} | {p999:,.2f} | {release:,.2f} | "
                   f"{median(map(full_rate, trials)):,.0f} | {median(map(cpu, trials)):,.0f} | "
                   f"{pending:.1%} | {sum(map(overloaded, trials))}/{len(trials)} |")


def group(data):
    audit(data)
    groups = {(r, d): {a: [] for a in eligible(data["probes"], d)} for r, d in CELLS}
    for row in data["trials"]:
        groups[row["rate"], row["window"]][row["app"]].append(row)
    return groups


def tables(data):
    groups = group(data)
    rows = data["trials"]
    loads = [r["load1"] for r in rows]
    summary = (f'{sum(r["count"] for r in rows):,} measured responses in {len(rows)} trials. '
               f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.')
    if data["resumed_after"]:
        summary += " Checkpoint resumes followed trials " + ", ".join(map(str, data["resumed_after"])) + "."
    sections = [preflight(data["probes"]), paired(groups)]
    sections.extend(details(groups, core) for core, _ in data["groups"])
    return [summary, *("\n".join(lines) for lines in sections)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    print("\n\n".join(tables(json.loads(args.file.read_text()))))
