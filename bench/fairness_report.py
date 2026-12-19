"""Check the controls, per-connection progress, drain and batch latency."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from fairness import CANDIDATES, configuration, schedule
from fairness_io import verify
from pipeline_report import validate_calls
from placement import validate_groups
from read_budget_report import rps


def validate(data):
    adaptive = data.get("adaptive", False)
    names, _ = configuration(adaptive)
    ids = data["sha256"].copy()
    if ids.pop("repeat") != ids["stock"]:
        raise ValueError("repeat must use the stock executable")
    check_hashes({"sha256": ids}, ("stock", *names[2:], "Rust"))
    groups = data["groups"]
    validate_groups(groups, data["cores"])
    if data["warm_ms"] != 400 or data["measure_ms"] != 1000:
        raise ValueError("unexpected duration")
    trials = data["trials"]
    if [(r["round"], r["core"], r["singles"], r["bursts"], r["app"]) for r in trials] != list(schedule(groups, adaptive)):
        raise ValueError("incomplete fairness rotation")
    rows = defaultdict(list)
    for row in trials:
        if (row["elapsed_ns"] < 10**9 or row["cpu_ns"] <= 0
                or not isfinite(row["load1"]) or row["load1"] < 0):
            raise ValueError("invalid trial")
        total = 0
        for key, width in (("single", 1), ("burst", 32)):
            group, sockets = row[key], row[key+"s"]
            if sockets == 0 and group is None:
                continue
            if group is None or group["depth"] != width or len(group["socket_batches"]) != sockets or not sockets:
                raise ValueError("wrong connection group")
            counts = group["socket_batches"]
            if (any(type(n) is not int or n < 1 or n*width % 4 for n in counts)
                    or sum(counts)*width != group["count"]):
                raise ValueError("missing or incomplete socket cycles")
            if not 0 < group["p50_ns"] <= group["p99_ns"] <= group["p999_ns"] <= group["max_ns"] <= row["elapsed_ns"]:
                raise ValueError("invalid latency order")
            total += group["count"]
        # A socket finishes one outstanding batch, plus at most three
        # singles to complete the four-case cycle it started.
        a, b = row["singles"], row["bursts"] * 32
        if (total != row["count"] or not a+b <= row["outside_seconds"] <= 4*a+b
                or row["seconds"] != [total - row["outside_seconds"]]):
            raise ValueError("invalid window or drain")
        rows[row["core"], a, row["app"]].append(row)
    return rows


def render(data):
    rows = validate(data)
    names, mixes = configuration(data.get("adaptive", False))
    trials = data["trials"]
    loads = [r["load1"] for r in trials]
    progress = []
    for key in ("single", "burst"):
        counts = [r[key]["socket_batches"] for r in trials if r[key]]
        progress.append(f'The least active {key} socket completed {min(map(min, counts)):,} batches. '
                        f'The smallest {key} sample had {min(map(sum, counts)):,} batches.')
    lines = [f'{sum(r["count"] for r in trials):,} checked responses in {len(trials)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.', "",
             " ".join(progress), "",
             "| CPU | Singles + bursts | Build | Total req/s | Single req/s | Single p99 | Single p99.9 | Burst p99 | Burst p99.9 | CPU ns/req |",
             "|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    pairs = []
    for a, b in mixes:
        for core, _ in data["groups"]:
            for name in names:
                group = rows[core, a, name]
                def middle(fn):
                    return median(fn(r) for r in group)
                def tail(key):
                    return " | ".join(f"{middle(lambda r: r[key][p])/1000:,.1f}" for p in ("p99_ns", "p999_ns"))
                singles = middle(lambda r: 1e9*r["single"]["count"]/r["elapsed_ns"])
                burst = tail("burst") if b else "— | —"
                cpu = middle(lambda r: r["cpu_ns"]/r["count"])
                lines.append(f'| {core} | {a} + {b} | {name} | {middle(rps):,.0f} | {singles:,.0f} | '
                             f'{tail("single")} | {burst} | {cpu:,.0f} |')
        for name in names[2:]:
            rounds = [triple for core, _ in data["groups"]
                      for triple in zip(*(rows[core, a, app] for app in ("stock", "repeat", name)), strict=True)]
            for metric, fn, higher in (
                ("Single p99", lambda r: r["single"]["p99_ns"], False),
                ("Single p99.9", lambda r: r["single"]["p999_ns"], False),
                ("Single req/s", lambda r: 1e9*r["single"]["count"]/r["elapsed_ns"], True),
                ("Burst req/s", lambda r: 1e9*r["burst"]["count"]/r["elapsed_ns"], True),
                ("Total req/s", rps, True),
                ("Burst p99.9", lambda r: r["burst"]["p999_ns"], False),
            ):
                if b == 0 and metric in ("Burst p99.9", "Single req/s", "Burst req/s"):
                    continue
                values = [tuple(map(fn, trial)) for trial in rounds]
                gap = median(abs(y/x-1) for x, y, z in values)
                old = median(z/x-1 for x, y, z in values)
                repeat = median(z/y-1 for x, y, z in values)
                wins = sum(z > max(x, y) if higher else z < min(x, y) for x, y, z in values)
                pairs.append(f"| {a} + {b} | {name} | {metric} | {gap:.1%} | {old:+.1%} | {repeat:+.1%} | {wins}/{len(values)} |")
    return "\n".join([*lines, "", "### Within-round changes", "",
                      "| Singles + bursts | Build | Metric | A/A gap | vs. stock | vs. repeat | Beats both |",
                      "|---:|---|---|---:|---:|---:|---:|", *pairs])


def io_table(data, trace):
    ids = {k: v for k, v in data["sha256"].items() if k != "repeat"}
    if trace["sha256"] != ids or set(trace["servers"]) != {"stock", *CANDIDATES}:
        raise ValueError("unexpected traced builds")
    lines = ["| Build | Ready batches with two reads | Reordered | Depth 1 reads / writes | Depth 32 reads / writes |",
             "|---|---:|---:|---:|---:|"]
    sizes = set()
    for name, server in trace["servers"].items():
        events = server["order"]
        verify(name, events)
        both = sum(len(r["ready"]) == 2 for r in events)
        changed = sum(r["ready"] != r["served"] for r in events)
        counts = []
        for depth in ("1", "32"):
            row = server["calls"][depth]
            validate_calls(row)
            sizes.add((row["read_bytes"], row["written_bytes"]))
            counts.append(f'{row["calls"]["read"]} / {row["calls"]["sendto"]}')
        lines.append(f"| {name} | {both} | {changed} | {counts[0]} | {counts[1]} |")
    if len(sizes) != 1:
        raise ValueError("inconsistent trace bytes")
    return "\n".join(lines)


def tables(folder, *, trace_table=io_table):
    def load(name):
        return json.loads((folder / f"{name}.json").read_text())
    first, second = load("timing"), load("replay")
    if first["groups"][::-1] != second["groups"] or any(
            first[k] != second[k] for k in ("sha256", "cores")):
        raise ValueError("expected reversed groups with identical executables")
    adaptive = first.get("adaptive", False)
    if adaptive != second.get("adaptive", False):
        raise ValueError("inconsistent scheduling experiments")
    names, _ = configuration(adaptive)
    parity = [load(name) for name in names[2:]]
    for name, check in zip(names[2:], parity):
        if (check["sha256"] != {"baseline": first["sha256"]["stock"], "Akashi": first["sha256"][name]}
                or any(check[k] != parity[0][k] for k in ("inputs_sha256", "matches"))):
            raise ValueError("mismatched equivalence checks")
    return {"io": trace_table(first, load("io")), "timing": render(first), "replay": render(second)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    for table in tables(args.folder).values():
        print(table)
        print()
