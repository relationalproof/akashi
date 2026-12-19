"""Audit scheduling thresholds and compare the adaptive policy to both controls and priority."""
import argparse
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from fairness import configuration
from fairness_report import metrics, tables as fairness_tables, validate
from scheduling_io import WIDTHS, verify

NAMES, MIXES = configuration(True)


def trace_table(data, trace):
    ids = {k: v for k, v in data["sha256"].items() if k != "repeat"}
    policies = ("stock", "priority", "adaptive")
    if trace["sha256"] != ids or set(trace["servers"]) != set(policies):
        raise ValueError("unexpected traced builds")
    lines = ["| Policy | " + " | ".join(str(w) for w in WIDTHS) + " | After a small read |",
             "|---|" + "---:|" * (len(WIDTHS)+1)]
    for name in policies:
        rows = trace["servers"][name]
        verify(name, rows)
        changes = ["defer" if r["served"] != r["ready"] else "keep" for r in rows[1::3]]
        lines.append(f'| {name} | {" | ".join(changes)} | keep |')
    return "\n".join(lines)


def occupancy(data, probe):
    check_hashes(probe, ("probe", "Rust"))
    if (probe["groups"] != data["groups"] or probe["sha256"]["Rust"] != data["sha256"]["Rust"]
            or probe["sha256"]["probe"] in data["sha256"].values()):
        raise ValueError("expected a separate probe with matching client and cores")
    rows = probe["observations"]
    if [(r["core"], r["singles"], r["bursts"]) for r in rows] != [
            (core, a, b) for a, b in MIXES for core, _ in data["groups"]]:
        raise ValueError("missing occupancy observations")
    lines = ["| CPU | Singles + bursts | Nonempty polls | 2–32 events | 33–64 events | Deferred events | Polls reordered |",
             "|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        a, b = row["singles"], row["bursts"]
        if row["count"] % 4 or row["count"] < 4*a+32*b:
            raise ValueError("invalid probe traffic")
        previous = -1
        total = eligible = large = deferred = changed = 0
        for n, polls, saved, reordered in row["histogram"]:
            if (not all(type(k) is int for k in (n, polls, saved, reordered))
                    or not previous < n <= 64 or polls < 1 or not 0 <= reordered <= polls
                    or not reordered <= saved <= n*polls-reordered):
                raise ValueError("invalid histogram bucket")
            previous = n
            if 2 <= n <= 32:
                eligible += polls
            elif saved:
                raise ValueError("deferral outside the threshold")
            if n > 32:
                large += polls
            if n:
                total += polls
            deferred += saved
            changed += reordered
        if not total or (not b and deferred):
            raise ValueError("unexpected probe activity")
        lines.append(f'| {row["core"]} | {a} + {b} | {total:,} | {eligible/total:.1%} | {large/total:.1%} '
                     f'| {deferred:,} | {changed/total:.1%} |')
    return "\n".join(lines)


def paired(first, replay):
    if not first.get("adaptive") or not replay.get("adaptive"):
        raise ValueError("expected adaptive runs")
    groups = [validate(run) for run in (first, replay)]
    lines = [f'{sum(r["count"] for run in (first, replay) for r in run["trials"]):,} checked responses '
             f'in {len(first["trials"])+len(replay["trials"])} timed trials.', "",
             "| Singles + bursts | Metric | vs. stock | vs. repeat | Beats both | vs. priority | Beats priority |",
             "|---:|---|---:|---:|---:|---:|---:|"]
    for a, b in MIXES:
        trials = [trial for group in groups for core, _ in first["groups"]
                  for trial in zip(*(group[core, a, name] for name in NAMES), strict=True)]
        for metric, fn, higher in metrics(b):
            values = [dict(zip(NAMES, map(fn, t))) for t in trials]
            def change(name):
                return median(t["adaptive"]/t[name]-1 for t in values)
            def wins(*controls):
                return sum(all((t["adaptive"] > t[c] if higher else t["adaptive"] < t[c])
                               for c in controls) for t in values)
            lines.append(f'| {a} + {b} | {metric} | {change("stock"):+.1%} | {change("repeat"):+.1%} '
                         f'| {wins("stock", "repeat")}/{len(values)} | {change("priority"):+.1%} '
                         f'| {wins("priority")}/{len(values)} |')
    return "\n".join(lines)


def tables(folder):
    def load(name):
        return json.loads((folder / f"{name}.json").read_text())
    first = load("timing")
    parts = fairness_tables(folder, trace_table=trace_table)
    return {"paired": paired(first, load("replay")), "occupancy": occupancy(first, load("probe")), **parts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    for table in tables(args.folder).values():
        print(table)
        print()
