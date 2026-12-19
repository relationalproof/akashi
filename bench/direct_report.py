"""Audit warmed heap traces, thread CPU samples and checked socket traffic."""
import argparse
import json
from pathlib import Path

from cost_report import check_hashes
from paired import compare
from response_report import http
from typed import sizes

NAMES = ("owned", "direct")
LABELS = ("Short title", "Escaped Unicode", "1 KiB ASCII", "Schema error")


def heap(data):
    check_hashes(data, NAMES)
    cases = data["results"]
    if set(cases) != set(NAMES) or len(data["after_send"]) != 3 * len(LABELS):
        raise ValueError("incomplete heap trace")
    for rows in cases.values():
        if [r["body_bytes"] for r in rows] != sizes():
            raise ValueError("unexpected heap workload")
        for row in rows:
            calls = row["allocations"] + row["resizes"]
            if any(n <= 0 for n in calls) or sum(calls) != row["requested_bytes"]:
                raise ValueError("invalid heap totals")
    lines = ["| Case | Owned calls | Direct calls | Owned bytes | Direct bytes | After send begins |",
             "|---|---:|---:|---:|---:|---:|"]
    for i, label in enumerate(LABELS):
        old, new = (cases[name][i] for name in NAMES)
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


def cpu(data):
    check_hashes(data, NAMES)
    runs = data["results"]
    order = [(i, name) for i in range(1, 7) for name in (NAMES if i % 2 else NAMES[::-1])]
    if [(r["round"], r["app"]) for r in runs] != order:
        raise ValueError("incomplete CPU pairs")
    for row in runs:
        if [c["body_bytes"] for c in row["cases"]] != sizes():
            raise ValueError("unexpected CPU workload")
        if any(c["cpu_ns"] < 50_000_000 or c["requests"] < 1 for c in row["cases"]):
            raise ValueError("invalid CPU sample")
    lines = ["| Case | Owned ns/request | Direct ns/request | Paired change | Lower CPU |",
             "|---|---:|---:|---:|---:|"]
    for i, label in enumerate(LABELS):
        def samples(name):
            cases = [r["cases"][i] for r in runs if r["app"] == name]
            return [c["cpu_ns"]/c["requests"] for c in cases]
        lines.append(compare(label, samples("owned"), samples("direct"), 6))
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    for name, render in (("heap", heap), ("cpu", cpu), ("timing", http)):
        print(render(json.loads((args.folder / f"{name}.json").read_text())))
        print()
