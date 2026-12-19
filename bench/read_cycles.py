"""Repeat two depth-32 bursts and four single POSTs on each connection."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
from types import SimpleNamespace

from cost_report import check_hashes
from paired import rotation
from pipeline import hashes, trial
from placement import topology, validate_groups
from posts import environment, workload
from read_budget import commands
from read_budget_build import ADAPTIVE
from read_budget_report import rps
from run import ROOT

WIDTHS = [32, 32, 1, 1, 1, 1]


def schedule(groups):
    for number, order in enumerate(rotation(ADAPTIVE), 1):
        for core, _ in groups:
            for app in order:
                yield number, core, app


def render(data):
    check_hashes(data, (*ADAPTIVE, "Rust"))
    groups, trials = data["groups"], data["trials"]
    validate_groups(groups, data["cores"])
    if [(r["round"], r["core"], r["app"]) for r in trials] != list(schedule(groups)):
        raise ValueError("invalid cycle order")
    clients = data["clients"]
    if clients != 32 or data["warm_ms"] != 400 or data["measure_ms"] != 1000:
        raise ValueError("invalid cycle configuration")
    for r in trials:
        if (r["widths"] != WIDTHS or r["count"] != r["cycles"] * sum(WIDTHS)
                or not 0 < clients * r["min_cycles"] <= r["cycles"] <= clients * r["max_cycles"]
                or len(r["seconds"]) != 1 or r["seconds"][0] < 0
                or r["seconds"][0] + r["outside_seconds"] != r["count"]
                or not clients <= r["outside_seconds"] <= clients * sum(WIDTHS)
                or r["elapsed_ns"] < 10**9 or r["cpu_ns"] <= 0
                or len(r["step_p99_ns"]) != len(WIDTHS)
                or any(not 0 < n <= r["elapsed_ns"] for n in r["step_p99_ns"])):
            raise ValueError("invalid cycle measurements")
    lines = [f'{sum(r["count"] for r in trials):,} checked responses in {len(trials)} mixed trials.', "",
             "| CPU | Build | Requests/s | CPU ns/request | Burst 1 | Burst 2 | Single 1 | Single 2 | Single 3 | Single 4 |",
             "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for core, _ in groups:
        for app in ADAPTIVE:
            rows = [r for r in trials if r["core"] == core and r["app"] == app]
            throughput = median(map(rps, rows))
            cpu = median(r["cpu_ns"]/r["count"] for r in rows)
            p99 = [median(r["step_p99_ns"][i] for r in rows)/1000 for i in range(len(WIDTHS))]
            lines.append(f"| {core} | {app} | {throughput:,.0f} | {cpu:,.0f} | "
                         + " | ".join(f"{v:,.1f}" for v in p99) + " |")
    return "\n".join(lines)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", required=True, type=Path)
    parser.add_argument("--timing", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    fixed = json.loads(args.timing.read_text())
    groups = fixed["groups"]
    cores = topology(groups)
    validate_groups(groups, cores)
    servers = commands(args.bin, ADAPTIVE)
    ids = hashes(servers)
    if cores != fixed["cores"] or any(ids[k] != fixed["sha256"][k] for k in ADAPTIVE):
        raise ValueError("server builds or CPU topology changed")
    data = dict(**environment(), groups=groups, cores=cores, clients=32, warm_ms=400, measure_ms=1000,
                sha256=ids, trials=[])
    cases = workload()
    for number, core, app in schedule(groups):
        opts = SimpleNamespace(cpu=core, clients_cpu=dict(groups)[core], clients=data["clients"],
                               warm_ms=data["warm_ms"], measure_ms=data["measure_ms"])
        load = os.getloadavg()[0]
        row = trial(servers[app], 32, opts, cases, cycle=True)
        data["trials"].append(dict(round=number, core=core, app=app, load1=load, **row))
        print(number, core, app, row["cycles"], flush=True)
    if hashes(servers) != ids:
        raise ValueError("cycle executable changed")
    print(render(data))
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
