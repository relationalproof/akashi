"""Sweep exact shares of large POSTs sent in full batches on every socket."""
import argparse
from itertools import permutations
import json
from math import gcd, isfinite
import os
from pathlib import Path
from types import SimpleNamespace

from cost_report import check_hashes
from fragments import git
from pipeline import hashes, load_batches, request
from placement import topology, validate_groups
from posts import check, workload
from run import ROOT, server
from socket_batch import snapshot
from socket_batch_build import BUDGETS, commands
from socket_batch_control import CLIENTS, WARM_MS, MEASURE_MS
from socket_batch_probe import LARGE

SHARES = (0, 50, 10, 75, 25, 90, 95, 100)
DEPTH = 8
NAMES = ("stock", "repeat", "wide")


def cases():
    # Distinct responses make a reordered full write observable. Preserve
    # the 1,152-byte request boundary from the fixed-batch study.
    base = workload()[LARGE]
    return [{key: value.replace("x"*1024, char*1024) if key in ("JSON", "Body") else value
             for key, value in base.items()} for char in "abcdefgh"]


def schedule(groups):
    # Each share sees every permutation on each CPU. Reverse trial order
    # across placements and rotate the first share of successive sweeps.
    orders = list(permutations(NAMES))
    for i in range(len(orders)):
        for j in range(len(SHARES)):
            pos = (i*3 + j) % len(SHARES)
            order = orders[(i + pos) % len(orders)]
            for core, _ in groups if (i+j) % 2 == 0 else groups[::-1]:
                for name in order if core == groups[0][0] else order[::-1]:
                    yield i+1, core, SHARES[pos], name


def audit_mix(row, share, ms=MEASURE_MS):
    singles, batches = (100-share)*DEPTH, share
    factor = gcd(singles, batches)
    singles, batches = singles // factor, batches // factor
    periods = None
    count = 0
    for key, width, per_cycle in (("single", 1, singles), ("batch", DEPTH, batches)):
        group = row[key]
        if not per_cycle and group is None:
            continue
        if not per_cycle or not group or group["depth"] != width:
            raise ValueError("wrong class for requested share")
        writes = group["socket_batches"]
        if (len(writes) != CLIENTS or any(type(v) is not int or v <= 0 or v % per_cycle for v in writes)
                or sum(writes)*width != group["count"]):
            raise ValueError("invalid socket progress")
        cycles = [n // per_cycle for n in writes]
        if periods is not None and cycles != periods:
            raise ValueError("wrong per-socket mix")
        periods = cycles
        count += group["count"]
        times = [group[k] for k in ("p50_ns", "p99_ns", "p999_ns", "max_ns")]
        if any(type(t) is not int or t <= 0 for t in times) or sorted(times) != times or times[-1] > row["elapsed_ns"]:
            raise ValueError("invalid class latency")
    if (row["percent"] != share or row["count"] != count or row["elapsed_ns"] < ms*10**6
            or ms < 1000 or ms % 1000 or len(row["seconds"]) != ms // 1000
            or any(type(n) is not int or n < 0 for n in row["seconds"])
            or sum(row["seconds"]) != count - row["outside_seconds"]
            or not CLIENTS*(DEPTH if not singles else 1) <= row["outside_seconds"] <= CLIENTS*(singles+DEPTH*batches)):
        raise ValueError("invalid mix or drain")


def audit(data, *, partial=False):
    audit_trials(data, schedule, BUDGETS, partial=partial)


def audit_trials(data, order, sizes, *, partial=False, ms=MEASURE_MS):
    validate_groups(data["groups"], data["cores"])
    check_hashes(data, (*sizes, "Rust"))
    if (data["clients"] != CLIENTS or data["warm_ms"] != WARM_MS or data["measure_ms"] != ms
            or data["depth"] != DEPTH or data["budgets"] != sizes):
        raise ValueError("unexpected mixed settings")
    plan = list(order(data["groups"]))
    rows = data["trials"]
    if [(r["round"], r["core"], r["percent"], r["app"]) for r in rows] != (plan[:len(rows)] if partial else plan):
        raise ValueError("incomplete or reordered mixed trials")
    previous = 0
    for n in data["resumes"]:
        if type(n) is not int or not previous < n <= len(rows):
            raise ValueError("invalid resume boundary")
        previous = n
    for row in rows:
        audit_mix(row, row["percent"], ms)
        if (any(type(row[k]) is not int or row[k] <= 0 for k in ("syscr", "cpu_ns", "slices", "port"))
                or type(row["wait_ns"]) is not int or row["wait_ns"] < 0 or not 10000 <= row["port"] <= 65535
                or row["rchar"] != row["count"]*1152 or not isfinite(row["load1"]) or row["load1"] < 0
                or row["syscr"] * sizes["stock" if row["app"] == "repeat" else row["app"]] < row["rchar"]):
            raise ValueError("invalid read or scheduler counters")


def measure(groups, step, command, ms=MEASURE_MS, counters=snapshot):
    number, core, share, name = step
    opts = SimpleNamespace(clients=CLIENTS, clients_cpu=dict(groups)[core])
    posts = cases()
    with server(["taskset", "-c", core, *command], with_pid=True) as (port, pid):
        if any(len(request(port, case)) != 1152 for case in posts):
            raise ValueError("need 1,152-byte POSTs and a five-digit port")
        check(port, name, posts)
        load_batches(port, DEPTH, opts, posts, WARM_MS, batch_percent=share)
        load1 = os.getloadavg()[0]
        before = counters(pid)
        result = load_batches(port, DEPTH, opts, posts, ms, batch_percent=share)
        delta = {k: v - before[k] for k, v in counters(pid).items()}
    audit_mix(result, share, ms)
    return dict(round=number, core=core, app=name, port=port, load1=load1, **delta, **result)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    apps = commands(args.bin.resolve())
    collect(groups, apps, args.out, schedule, BUDGETS)


def collect(groups, apps, out, order, sizes, *, ms=MEASURE_MS, counters=snapshot, run=measure):
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, cores=topology(groups),
                kernel=os.uname().release, sha256=hashes(apps), clients=CLIENTS, depth=DEPTH,
                warm_ms=WARM_MS, measure_ms=ms, budgets=sizes, trials=[], resumes=[])
    if out.exists():
        saved = json.loads(out.read_text())
        if any(saved[k] != v for k, v in data.items() if k not in ("revision", "trials", "resumes")):
            raise ValueError("output has incompatible settings or builds")
        data = saved
    audit_trials(data, order, sizes, partial=True, ms=ms)
    if data["trials"] and len(data["trials"]) < len(list(order(groups))):
        data["resumes"].append(len(data["trials"]))
    for step in list(order(groups))[len(data["trials"]):]:
        command = apps["stock" if step[-1] == "repeat" else step[-1]]
        row = run(groups, step, command, ms, counters)
        data["trials"].append(row)
        audit_trials(data, order, sizes, partial=True, ms=ms)
        if hashes(apps) != data["sha256"]:
            raise ValueError("benchmark builds changed")
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(out)
        print(len(data["trials"]), *step, row["count"], row["wait_ns"], flush=True)
    audit_trials(data, order, sizes, ms=ms)


if __name__ == "__main__":
    main()
