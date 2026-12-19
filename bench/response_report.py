"""Verify the response stage samples and paired HTTP trials."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from read_budget import RESPONSE_BUILDS, RESPONSE_DEPTHS, SUSTAINED, sequential
from read_budget_report import rps, validate_timing
from response_cost import STAGES, VARIANTS, schedule

TARGET = 2_000_000


def difference(old, new):
    ratios = [b / a for a, b in zip(old, new, strict=True)]
    return f"{median(ratios)-1:+.1%}"


def stages(data):
    check_hashes(data, VARIANTS)
    trials = data["trials"]
    if [(r["round"], r["app"]) for r in trials] != list(schedule()):
        raise ValueError("invalid response stage rotation")
    samples = defaultdict(list)
    for row in trials:
        for stage in STAGES:
            item = row[stage]
            if item["cpu_ns"] < 30_000_000 or item["count"] < 4 or item["count"] % 4:
                raise ValueError("invalid response sample")
            samples[stage, row["app"]].append(item["cpu_ns"]/item["count"])
    lines = ["| Stage | Original | Length | Punctuation | Current | Current vs. original | Lower CPU |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for stage in STAGES:
        old = samples[stage, "original"]
        new = samples[stage, "current"]
        wins = sum(b < a for a, b in zip(old, new, strict=True))
        values = " | ".join(f"{median(samples[stage, app]):.2f}" for app in VARIANTS)
        lines.append(f"| {stage} | {values} | {difference(old, new)} | {wins}/{len(new)} |")
    return "\n".join(lines)


def http(data, *, followup=False):
    depths = (1,) if followup else RESPONSE_DEPTHS
    policies = ("stock",) if followup else ("stock", "wide")
    names = RESPONSE_BUILDS[:2] if followup else RESPONSE_BUILDS
    plan = sequential(data["groups"]) if followup else None
    validate_timing(data, names, depths, plan=plan)
    short = defaultdict(list)
    long = []
    rows = data["trials"]
    loads = [r["load1"] for r in rows]
    for row in rows:
        if row["duration"] == SUSTAINED:
            long.append(row)
        else:
            short[row["core"], row["depth"], row["app"]].append(row)
    lines = [f'{sum(r["count"] for r in rows):,} checked responses in {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.', "",
             "### Sequential replay" if followup else "### One-second comparisons", "",
             "| CPU | Depth | Policy | Old req/s | New req/s | Paired change | Faster | CPU ns/request | Batch p99 µs |",
             "|---:|---:|---|---:|---:|---:|---:|---:|---:|"]
    for core, _ in data["groups"]:
        for depth in depths:
            for policy in policies:
                pair = [short[core, depth, f"{policy}-{label}"] for label in ("old", "new")]
                old, new = [list(map(rps, group)) for group in pair]
                wins = sum(b > a for a, b in zip(old, new, strict=True))
                cpu = " → ".join(f'{median(r["cpu_ns"]/r["count"] for r in group):.0f}' for group in pair)
                p99 = " → ".join(f'{median(r["batch_p99_ns"] for r in group)/1000:,.1f}' for group in pair)
                lines.append(f"| {core} | {depth} | {policy} | {median(old):,.0f} | {median(new):,.0f} | "
                             f"{difference(old, new)} | {wins}/{len(new)} | {cpu} | {p99} |")
    if followup:
        return "\n".join(lines)
    lines.extend(["", "### Ten consecutive seconds at depth 32", "",
                  "| CPU | Build | Minimum/s | Median/s | Maximum/s | Seconds ≥ 2M | CPU ns/request | Batch p99 µs |",
                  "|---:|---|---:|---:|---:|---:|---:|---:|"])
    for row in sorted(long, key=lambda r: (int(r["core"]), RESPONSE_BUILDS.index(r["app"]))):
        counts = row["seconds"]
        hits = sum(n >= TARGET for n in counts)
        lines.append(f'| {row["core"]} | {row["app"]} | {min(counts):,} | {median(counts):,.0f} | '
                     f'{max(counts):,} | {hits}/{len(counts)} | {row["cpu_ns"]/row["count"]:,.0f} | '
                     f'{row["batch_p99_ns"]/1000:,.1f} |')
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(stages(json.loads((args.folder / "cpu.json").read_text())))
    print()
    print(http(json.loads((args.folder / "timing.json").read_text())))
    print()
    print(http(json.loads((args.folder / "sequential.json").read_text()), followup=True))
