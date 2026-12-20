"""Compare single POST latency with the same arrival schedule on both servers."""
import argparse
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace

import duel
from fragments import git
from mixed import CLIENTS, WARM_MS, cases
import paced
from pipeline import hashes, request
from placement import cpu_list, topology
from posts import check
from run import ROOT, server
from windows_report import audit_window

RATES = (40000, 80000)


def schedule(groups):
    for i in range(4):
        for j, (core, _) in enumerate(groups):
            for rate in RATES if (i//2+j) % 2 == 0 else RATES[::-1]:
                for name in duel.SERVERS if (i+j) % 2 == 0 else reversed(duel.SERVERS):
                    yield i+1, core, rate, name


def options(groups, core):
    pool = dict(groups)[core]
    return dict(cpu=core, clients_cpu=pool, pacer_cpu=cpu_list(pool)[0], clients=CLIENTS,
                warm_ms=WARM_MS, measure_ms=duel.MS)


def validate(timing, data):
    duel.validate(timing)
    if (any(data[k] != timing[k] for k in ("groups", "cores", "kernel", "sha256", "clients", "warm_ms", "duration_ms"))
            or [(r["round"], r["core"], r["rate"], r["app"]) for r in data["trials"]] != list(schedule(data["groups"]))):
        raise ValueError("unexpected paced settings, binaries or order")
    for row in data["trials"]:
        audit_window(row, options(data["groups"], row["core"]), row["rate"], 1, rotate_cases=True)


def run(timing):
    duel.validate(timing)
    groups = timing["groups"]
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, cores=topology(groups),
                kernel=os.uname().release, sha256=hashes(duel.SERVERS), clients=CLIENTS, warm_ms=WARM_MS,
                duration_ms=duel.MS, trials=[])
    if data["sha256"] != timing["sha256"]:
        raise ValueError("timing binaries changed")
    posts = cases()
    for number, core, rate, name in schedule(groups):
        opts = options(groups, core)
        with server(["taskset", "-c", core, *duel.SERVERS[name]], with_pid=True) as (port, pid):
            if any(len(request(port, c)) != 1152 for c in posts):
                raise ValueError("need five-digit ports")
            check(port, name, posts)
            load = os.getloadavg()[0]
            clock = ((~pid) << 3) | 2
            before = time.clock_gettime_ns(clock)
            result = paced.load(port, name, rate, SimpleNamespace(**opts), posts, window=1, rotate_cases=True)
            cpu = time.clock_gettime_ns(clock) - before
        row = dict(app=name, round=number, core=core, rate=rate, clients=CLIENTS, load1=load, cpu_ns=cpu, **result)
        audit_window(row, opts, rate, 1, rotate_cases=True)
        data["trials"].append(row)
        print(len(data["trials"]), number, core, rate, name, row["p99_us"], flush=True)
    if hashes(duel.SERVERS) != data["sha256"]:
        raise ValueError("paced binaries changed")
    validate(timing, data)
    return data


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(run(json.loads(args.timing.read_text())), indent=2) + "\n")
