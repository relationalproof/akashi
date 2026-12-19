"""Audit the p99.9 phase, CPU placement and worker experiments."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path

from cost_report import check_hashes
from cross import DRIVERS
from paired import compare
import phases
import placement
from posts_report import validate_trial
import worker_costs


def phase_table(data):
    opts = data["options"]
    expected = list(phases.schedule(opts["rounds"], opts["both"]))
    rows = data["trials"]
    if [(r["round"], r["client"]) for r in rows] != expected:
        raise ValueError("invalid phase order")
    clients = DRIVERS if opts["both"] else ("Go",)
    check_hashes({"sha256": dict(data["clients_sha256"], server=data["sha256"])}, (*clients, "server"))
    lines = ["| Client | Group | Requests | To poll | In batch | Read | Dispatch | Write | Until first read | Receive |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        if not 0 < row["p50_us"] <= row["p99_us"] <= row["p999_us"] or not isfinite(row["p999_us"]):
            raise ValueError("invalid phase quantiles")
        n = row["all"]["count"]
        prev = row["all"]
        for name, divisor in (("all", 1), ("tail", 100), ("tail999", 1000)):
            part = row[name]
            stages = part["stages_ns"]
            if (not 0 < (n + divisor - 1) // divisor <= part["count"] <= prev["count"]
                    or not 0 <= part["clipped"] <= part["count"]
                    or set(stages) != set(phases.STAGES)
                    or not 0 < part["total_ns"] == sum(stages.values())
                    or any(not 0 <= stages[k] <= prev["stages_ns"][k] for k in phases.STAGES)):
                raise ValueError("inconsistent phase totals")
            prev = part
    for client in clients:
        for name, label in (("all", "All"), ("tail", "≥ p99"), ("tail999", "≥ p99.9")):
            parts = [r[name] for r in rows if r["client"] == client]
            count = sum(p["count"] for p in parts)
            total = sum(p["total_ns"] for p in parts)
            fractions = [sum(p["stages_ns"][k] for p in parts) / total for k in phases.STAGES]
            lines.append(f"| {client} | {label} | {count:,} | " + " | ".join(f"{f:.2%}" for f in fractions) + " |")
    return "\n".join(lines)


def paired_table(data):
    opts, rows = data["options"], data["trials"]
    rounds = opts["rounds"]
    check_hashes(data, ("server", *DRIVERS))
    affinity = "groups" in data
    if affinity:
        placement.validate_groups(data["groups"], data["cores"])
        expected = list(placement.schedule(data["groups"], rounds))
        keys = ("round", "cpu", "client", "placement", "pool")
        base, alternatives = "separate", ["shared"]
        headings = "Separate L3 | Shared L3"
    else:
        expected = list(worker_costs.schedule(rounds))
        keys = ("round", "workers", "client")
        base, alternatives = 1, [2, 4]
        headings = "1 worker | More workers"
    if [tuple(r[k] for k in keys) for r in rows] != expected:
        raise ValueError("unexpected trial order or placement")
    groups = defaultdict(list)
    for r in rows:
        validate_trial(r, opts["measure_ms"], opts["clients"])
        if (r["tasks"] != r.get("workers", 1) or r["cpu_ns"] <= 0
                or not isfinite(r["load1"]) or r["load1"] < 0):
            raise ValueError("invalid server measurements")
        label = r["placement"] if affinity else r["workers"]
        groups[r.get("cpu"), r["client"], label].append(r)
    loads = [r["load1"] for r in rows]
    lines = [f'{sum(r["count"] for r in rows):,} responses across {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.', "",
             f"| Server and client | {headings} | Median paired change | Improved pairs |",
             "|---|---:|---:|---:|---:|"]
    for cpu in ([g[0] for g in data["groups"]] if affinity else [None]):
        for client in DRIVERS:
            for variant in alternatives:
                prefix = f"CPU {cpu}" if affinity else f"{variant} workers"
                for key, title in [("rps", "req/s"), ("cpu_ns", "CPU ns/req"),
                                   ("p99_us", "p99 µs"), ("p999_us", "p99.9 µs")]:
                    def values(label):
                        return [r[key] / r["count"] if key == "cpu_ns" else r[key]
                                for r in groups[cpu, client, label]]
                    lines.append(compare(f"{prefix}, {client} {title}", values(base), values(variant),
                                         rounds, higher=key == "rps"))
    return "\n".join(lines)


def render(data):
    return phase_table(data) if "clients_sha256" in data else paired_table(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
