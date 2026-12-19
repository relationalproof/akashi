"""Audit fixed-rate sweeps and compare the two CPU placements."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median

from cost_report import check_hashes
from paced_report import audit, audit_tail
from placement import validate_groups
from saturation import RATES, SERVERS, overloaded, schedule, validate


def check_backlog(row, clients):
    snapshots = row["backlog"]
    if len(snapshots) != 4:
        raise ValueError("expected four backlog snapshots")
    previous = (0, 0, 0)
    for q, snapshot in enumerate(snapshots, 1):
        if (set(snapshot) != {"unreleased", "queued", "in_flight"}
                or any(type(n) is not int or n < 0 for n in snapshot.values())
                or snapshot["in_flight"] > clients):
            raise ValueError("invalid backlog counts")
        released = q * row["count"] // 4 - snapshot["unreleased"]
        sent = released - snapshot["queued"]
        done = sent - snapshot["in_flight"]
        current = released, sent, done
        if any(a < b for a, b in zip(current, previous)):
            raise ValueError("backlog implies decreasing progress")
        previous = current
    if sum(snapshots[-1].values()) != row["past_end"]:
        raise ValueError("backlog and drain disagree")


def group(data):
    opts = data["options"]
    validate(opts, data["cores"])
    check_hashes(data, (*SERVERS, "Rust"))
    if not re.fullmatch("[a-f0-9]{64}", data["hono_sha256"]):
        raise ValueError("invalid Hono script digest")
    rows = data["trials"]
    if [(r["round"], r["rate"], r["app"]) for r in rows] != schedule(opts["reverse"]):
        raise ValueError("incomplete or out-of-order sweep")
    groups = defaultdict(list)
    for row in rows:
        audit(row, opts)
        audit_tail(row, opts)
        check_backlog(row, opts["clients"])
        groups[row["rate"], row["app"]].append(row)
    return groups


def check_pair(first, second):
    if any(first[k] != second[k] for k in ("sha256", "hono_sha256", "versions", "node", "bun", "kernel")):
        raise ValueError("sweep builds or environments differ")
    a, b = first["options"], second["options"]
    if a["reverse"] or not b["reverse"] or any(a[k] != b[k] for k in ("warm_ms", "measure_ms", "clients")):
        raise ValueError("expected matched forward and reverse settings")
    validate_groups([(o["cpu"], o["clients_cpu"]) for o in (a, b)], {**first["cores"], **second["cores"]})


def progress(row):
    # A completion of a first-half request counts if it occurs in the
    # second half. Warmup responses do not enter these counters.
    half = sum(row["backlog"][1].values())
    return (row["count"] // 2 + half - row["past_end"]) * 2 / row["count"]


def first_majority(groups, app):
    for rate in RATES:
        runs = groups.get((rate, app))
        if runs and 2 * sum(map(overloaded, runs)) > len(runs):
            return f"{rate:,}"
    return "None"


def overview(runs):
    rows = [row for data, _ in runs for row in data["trials"]]
    yield f'{sum(r["count"] for r in rows):,} checked responses in {len(rows)} timed trials.'
    yield ""
    cpus = [data["options"]["cpu"] for data, _ in runs]
    yield "| First majority overload | " + " | ".join(f"CPU {c}" for c in cpus) + " |"
    yield "|---|" + "---:|" * len(runs)
    for app in SERVERS:
        yield f"| {app} | " + " | ".join(first_majority(g, app) for _, g in runs) + " |"


def details(data, groups):
    loads = [r["load1"] for r in data["trials"]]
    yield f"Host load ranged from {min(loads):.1f} to {max(loads):.1f}."
    yield ""
    yield "| Offered/s | Server | p99 ms | p99.9 ms | Release p99.9 ms | Completed/s | Pending | Drain ms | Overload |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|---:|"
    for (rate, app), rows in sorted(groups.items(), key=lambda g: (g[0][0], SERVERS.index(g[0][1]))):
        times = [median(r[k] for r in rows) / 1000 for k in ("p99_us", "p999_us", "release_p999_us", "drain_us")]
        p99, p999, release, drain = times
        completed = rate * median(map(progress, rows))
        pending = median(r["past_end"] / r["count"] for r in rows)
        yield (f"| {rate:,} | {app} | {p99:,.2f} | {p999:,.2f} | {release:,.2f} | "
               f"{completed:,.0f} | {pending:.2%} | {drain:,.2f} | {sum(map(overloaded, rows))}/{len(rows)} |")


def queues(runs):
    yield "| CPU | Akashi offered/s | 25% | 50% | 75% | 100% | Unreleased | Queued | In flight |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    for data, groups in runs:
        for rate in RATES:
            rows = groups[rate, "Akashi"]
            total = sum(r["count"] for r in rows)
            snapshots = [sum(sum(r["backlog"][i].values()) for r in rows) for i in range(4)]
            components = [sum(r["backlog"][-1][k] for r in rows) for k in ("unreleased", "queued", "in_flight")]
            cells = " | ".join(f"{n / total:.2%}" for n in snapshots + components)
            yield f'| {data["options"]["cpu"]} | {rate:,} | {cells} |'


def tables(folder):
    runs = []
    for name in ("forward", "reverse"):
        data = json.loads((folder / f"{name}.json").read_text())
        runs.append((data, group(data)))
    check_pair(runs[0][0], runs[1][0])
    return ["\n".join(lines) for lines in [overview(runs), queues(runs), *(details(*run) for run in runs)]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print("\n\n".join(tables(parser.parse_args().folder)))
