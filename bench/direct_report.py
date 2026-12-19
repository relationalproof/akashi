"""Audit warmed heap traces, thread CPU samples and checked socket traffic."""
import argparse
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from cross_report import render as peers
from direct_output import backfill_cases
from paired import compare
from response_report import http
from typed import sizes

NAMES = ("owned", "direct")
LABELS = ("Short title", "Escaped Unicode", "1 KiB ASCII", "Schema error")


def comparison(backfill):
    if backfill:
        names = ("two-pass", "single-pass")
        labels = LABELS + ("99 → 100 bytes", "999 → 1,004 bytes")
        return names, labels, [len(case["JSON"].encode()) for case in backfill_cases()]
    return NAMES, LABELS, sizes()


def heap(data, backfill=False):
    names, labels, expected = comparison(backfill)
    check_hashes(data, names)
    cases = data["results"]
    if set(cases) != set(names) or len(data["after_send"]) != 3 * len(labels):
        raise ValueError("incomplete heap trace")
    for rows in cases.values():
        if [r["body_bytes"] for r in rows] != expected:
            raise ValueError("unexpected heap workload")
        for row in rows:
            calls = row["allocations"] + row["resizes"]
            if any(n <= 0 for n in calls) or sum(calls) != row["requested_bytes"]:
                raise ValueError("invalid heap totals")
    a, b = (name.capitalize() for name in names)
    lines = [f"| Case | {a} calls | {b} calls | {a} bytes | {b} bytes | After send begins |",
             "|---|---:|---:|---:|---:|---:|"]
    for i, label in enumerate(labels):
        old, new = (cases[name][i] for name in names)
        sends = data["after_send"][3*i:3*i+3]
        if any(r != sends[0] for r in sends):
            raise ValueError("inconsistent response samples")
        for k in ("allocations", "resizes"):
            if not 0 <= sends[0][k] <= len(new[k]):
                raise ValueError("invalid response count")
        def counts(row):
            return f'{len(row["allocations"])} / {len(row["resizes"])}'
        lines.append(f'| {label} | {counts(old)} | {counts(new)} | {old["requested_bytes"]:,} | '
                     f'{new["requested_bytes"]:,} | {sends[0]["allocations"]} / {sends[0]["resizes"]} |')
    return "\n".join(lines)


def cpu(data, backfill=False):
    names, labels, expected = comparison(backfill)
    check_hashes(data, names)
    runs = data["results"]
    order = [(i, name) for i in range(1, 7) for name in (names if i % 2 else names[::-1])]
    if [(r["round"], r["app"]) for r in runs] != order:
        raise ValueError("incomplete CPU pairs")
    for row in runs:
        if [c["body_bytes"] for c in row["cases"]] != expected:
            raise ValueError("unexpected CPU workload")
        if any(c["cpu_ns"] < 50_000_000 or c["requests"] < 1 for c in row["cases"]):
            raise ValueError("invalid CPU sample")
    a, b = (name.capitalize() for name in names)
    lines = [f"| Case | {a} ns/request | {b} ns/request | Paired change | Lower CPU |",
             "|---|---:|---:|---:|---:|"]
    for i, label in enumerate(labels):
        def samples(name):
            cases = [r["cases"][i] for r in runs if r["app"] == name]
            return [c["cpu_ns"]/c["requests"] for c in cases]
        lines.append(compare(label, samples(names[0]), samples(names[1]), 6))
    return "\n".join(lines)


def replay(first, second):
    if (any(first[k] != second[k] for k in ("baseline", "revision", "sha256"))
            or first["cpu"] == second["cpu"]):
        raise ValueError("expected identical probes on a different CPU")
    return cpu(second, backfill=True)


def paired_cpu(timing):
    # http() checks the round order, workload, and one-second windows.
    costs = {}
    for r in timing["trials"]:
        if r["duration"] == 1:
            app, version = r["app"].rsplit("-", 1)
            key = r["core"], r["depth"], app, r["round"], version
            costs[key] = r["cpu_ns"] / r["count"]
    rows, all_changes = [], []
    for core, _ in timing["groups"]:
        for depth in (1, 32):
            for policy in ("stock", "wide"):
                changes = [costs[core, depth, policy, i, "new"] / costs[core, depth, policy, i, "old"] - 1
                           for i in range(1, 5)]
                all_changes.extend(changes)
                rows.append(f"| {core} | {depth} | {policy} | {median(changes):+.1%} | "
                            f"{sum(c < 0 for c in changes)}/{len(changes)} |")
    return "\n".join([
        f"Server CPU time per request fell in {sum(c < 0 for c in all_changes)} of {len(all_changes)} "
        f"short pairs. The median change across pairs was {median(all_changes):+.1%}.", "",
        "| CPU | Depth | Policy | Paired CPU change | Lower CPU |", "|---:|---:|---|---:|---:|", *rows])


def tables(folder, backfill=False):
    def load(name):
        return json.loads((folder / f"{name}.json").read_text())

    memory, first, timing = load("heap"), load("cpu"), load("timing")
    if memory["baseline"] != first["baseline"]:
        raise ValueError("inconsistent baseline")
    result = {"heap": heap(memory, backfill), "cpu": cpu(first, backfill)}
    if backfill:
        result["replay"] = replay(first, load("replay"))
    result["timing"] = http(timing)
    if backfill:
        result["paired"] = paired_cpu(timing)
        stock, wide, cross = load("private8"), load("borrowed16"), load("peers")
        for key in ("inputs_sha256", "matches"):
            if stock[key] != wide[key]:
                raise ValueError("inconsistent equivalence checks")
        hashes = timing["sha256"]
        for policy, data in (("stock", stock), ("wide", wide)):
            if data["sha256"] != {"baseline": hashes[policy+"-old"], "Akashi": hashes[policy+"-new"]}:
                raise ValueError("unexpected server in equivalence check")
        if (cross["sha256"]["Akashi"] != hashes["stock-new"]
                or cross["sha256"]["Rust"] != hashes["Rust"] or cross["options"]["baseline"]):
            raise ValueError("expected the same stock server and Rust client")
        result["peers"] = peers(cross)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--backfill", action="store_true")
    args = parser.parse_args()
    for table in tables(args.folder, args.backfill).values():
        print(table)
        print()
