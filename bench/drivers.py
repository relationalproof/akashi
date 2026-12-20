"""Cross Tokio, blocking sockets and epoll under the same checked POST workload."""
import argparse
from itertools import permutations
import json
from math import isfinite
import os
from pathlib import Path
import resource
import time
from types import SimpleNamespace

from cost_report import check_hashes
from mixed import CLIENTS, DEPTH, WARM_MS, audit_mix, cases
from paired import rotation
from pipeline import SERVERS, eligible, hashes, load_batches, probe, request
from placement import cpu_list, topology, validate_groups
from posts import COMMANDS, check, environment
from run import ROOT, server

APPS = {k: SERVERS.get(k, [*v, "json"]) for k, v in COMMANDS.items()}
DRIVERS = ("tokio", "blocking", "epoll")
ORDERS = list(permutations(DRIVERS))
SHARE = 95
DURATION = {"calibration": 2000, "comparison": 1000}


def preflight(core):
    out = {}
    for name, command in APPS.items():
        with server(["taskset", "-c", core, *command]) as port:
            check(port, name, cases())
            out[name] = {str(d): [probe(port, cases(), d, i) for i in (0, 3, 7)] for d in (1, DEPTH)}
    return out


def schedule(groups, probes):
    # Try each driver order on each placement before comparing servers.
    for i, order in enumerate(ORDERS):
        for core, _ in groups if i % 2 == 0 else groups[::-1]:
            for driver in order if core == groups[0][0] else order[::-1]:
                yield "calibration", i+1, core, SHARE, "Akashi", driver
    # Each driver sees every eligible server in every position. Compare
    # only within a round, on the same CPU and with the same traffic.
    for percent, depth in ((0, 1), (SHARE, DEPTH)):
        apps = eligible(probes, depth)
        if not apps:
            continue
        orders = rotation(apps)
        for i in range(len(orders)):
            core = groups[i % 2][0]
            for driver in ORDERS[i % len(ORDERS)]:
                for app in orders[(i+DRIVERS.index(driver)) % len(orders)]:
                    yield "comparison", i+1, core, percent, app, driver


def child_cpu():
    u = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((u.ru_utime+u.ru_stime)*1e9)


def measure(groups, step, commands=APPS, *, ms=None, snapshot=None, pin_workers=None):
    stage, number, core, share, name, driver = step
    pool = dict(groups)[core]
    opts = SimpleNamespace(clients=CLIENTS, clients_cpu=pool, pin_workers=pin_workers,
                           driver=None if driver == "tokio" else driver)
    posts = cases()
    if ms is None:
        ms = DURATION[stage]
    with server(["taskset", "-c", core, *commands[name]], with_pid=True) as (port, pid):
        if any(len(request(port, c)) != 1152 for c in posts):
            raise ValueError("need five-digit ports")
        check(port, name, posts)
        load_batches(port, DEPTH, opts, posts, WARM_MS, batch_percent=share)
        load1 = os.getloadavg()[0]
        clock = ((~pid) << 3) | 2
        # Only the measured load process exits between the child counters.
        if snapshot:
            counters = snapshot(pid)
        before = time.clock_gettime_ns(clock)
        started = child_cpu()
        result = load_batches(port, DEPTH, opts, posts, ms, batch_percent=share)
        client = child_cpu() - started
        cpu = time.clock_gettime_ns(clock) - before
        if snapshot:
            result.update({k: v - counters[k] for k, v in snapshot(pid).items()})
    audit_mix(result, share, ms)
    return dict(stage=stage, round=number, core=core, app=name, driver=driver, load1=load1,
                port=port, cpu_ns=cpu, client_ns=client, **result)


def validate(data, partial=False):
    groups, probes = data["groups"], data["probes"]
    validate_groups(groups, data["cores"])
    check_hashes(data, (*APPS, "Rust", "script"))
    if (list(probes) != list(APPS) or data["duration_ms"] != DURATION or data["clients"] != CLIENTS
            or data["warm_ms"] != WARM_MS or data["depth"] != DEPTH):
        raise ValueError("unexpected driver study settings")
    for app, depths in probes.items():
        for d in (1, DEPTH):
            checks = depths[str(d)]
            if len(checks) != 3 or any(not 0 <= p["completed"] <= d
                                       or (p["completed"] == d) != (p["error"] is None) for p in checks):
                raise ValueError("invalid preflight")
    if "Akashi" not in eligible(probes, DEPTH):
        raise ValueError("Akashi failed preflight")
    plan = list(schedule(groups, probes))
    validate_rows(groups, data["trials"], plan, partial)


def validate_rows(groups, rows, plan, partial=False, *, ms=None):
    keys = ("stage", "round", "core", "percent", "app", "driver")
    if [tuple(r[k] for k in keys) for r in rows] != (plan[:len(rows)] if partial else plan):
        raise ValueError("unbalanced driver order")
    for r in rows:
        audit_mix(r, r["percent"], ms if ms is not None else DURATION[r["stage"]])
        workers = {"tokio": None, "blocking": CLIENTS, "epoll": min(CLIENTS, len(cpu_list(dict(groups)[r["core"]])))}
        if (r.get("workers") != workers[r["driver"]] or not 10000 <= r["port"] <= 65535
                or not isfinite(r["load1"]) or r["load1"] < 0
                or any(type(r[k]) is not int or r[k] <= 0 for k in ("cpu_ns", "client_ns"))):
            raise ValueError("invalid driver counters or worker count")


def run(out, groups):
    info = dict(**environment(), groups=groups, cores=topology(groups), sha256=hashes(APPS),
                clients=CLIENTS, depth=DEPTH, warm_ms=WARM_MS, duration_ms=DURATION)
    if out.exists():
        data = json.loads(out.read_text())
        if any(data[key] != value for key, value in info.items() if key != "revision"):
            raise ValueError("host settings or binaries changed")
    else:
        data = dict(**info, probes=preflight(groups[0][0]), trials=[])
    validate(data, partial=True)
    for step in list(schedule(groups, data["probes"]))[len(data["trials"]):]:
        row = measure(groups, step)
        data["trials"].append(row)
        validate(data, partial=True)
        if hashes(APPS) != data["sha256"]:
            raise ValueError("benchmark binaries changed")
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2)+"\n")
        tmp.replace(out)
        print(len(data["trials"]), *step, row["count"], row["single"]["p999_ns"], flush=True)
    validate(data)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.out, args.group or [["14", "8-13"], ["6", "0-5"]])
