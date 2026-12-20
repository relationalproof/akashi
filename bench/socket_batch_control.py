"""Check the 7-to-8 large POST boundary with complete batches on unmodified timing builds."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fragments import git
from pipeline import hashes, load_batches, request
from pipeline_report import validate_trial
from placement import topology
from posts import check, workload
from run import ROOT, server
from socket_batch import snapshot, validate
from socket_batch_build import BUDGETS, commands
from socket_batch_probe import LARGE

CLIENTS = 32
WARM_MS = 300
MEASURE_MS = 1000


def schedule(groups):
    for i in range(4):
        for j, (core, _) in enumerate(groups):
            for depth in ((7, 8) if (i//2+j) % 2 == 0 else (8, 7)):
                names = tuple(BUDGETS)
                for name in names if (i+j) % 2 == 0 else names[::-1]:
                    yield i+1, core, depth, name


def audit(timing, data):
    validate(timing)
    if (data["sha256"] != timing["sha256"] or data["groups"] != timing["groups"]
            or data["clients"] != CLIENTS or data["warm_ms"] != WARM_MS or data["measure_ms"] != MEASURE_MS):
        raise ValueError("inconsistent batch control")
    trials = data["trials"]
    if [(r["round"], r["core"], r["depth"], r["app"]) for r in trials] != list(schedule(data["groups"])):
        raise ValueError("invalid control rotation")
    for r in trials:
        validate_trial(r, CLIENTS, MEASURE_MS)
        width = len(request(r["port"], workload()[LARGE]))
        if (not 1 <= r["port"] <= 65535 or r["rchar"] != width*r["count"]
                or r["syscr"] * BUDGETS[r["app"]] < r["rchar"]
                or r["wait_ns"] < 0 or r["slices"] < 1 or len(r["seconds"]) != 1
                or r["seconds"][0] < 0 or r["seconds"][0] % r["depth"]
                or r["outside_seconds"] < CLIENTS*r["depth"]
                or r["seconds"][0] + r["outside_seconds"] != r["count"]):
            raise ValueError("invalid control counts or scheduler measurements")


def measure(groups, step, command):
    number, core, depth, name = step
    args = SimpleNamespace(clients=CLIENTS, clients_cpu=dict(groups)[core])
    # Retain the four-case cycle and its accounting, but keep wire lengths constant.
    cases = [workload()[LARGE]] * 4
    with server(["taskset", "-c", core, *command], with_pid=True) as (port, pid):
        check(port, name, workload())
        load_batches(port, depth, args, cases, WARM_MS)
        load1 = os.getloadavg()[0]
        before = snapshot(pid)
        result = load_batches(port, depth, args, cases, MEASURE_MS)
        delta = {k: v - before[k] for k, v in snapshot(pid).items()}
    return dict(round=number, core=core, app=name, depth=depth, port=port, load1=load1, **delta, **result)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    validate(timing)
    groups = timing["groups"]
    apps = commands(args.bin.resolve())
    if (topology(groups) != timing["cores"] or os.uname().release != timing["kernel"]
            or hashes(apps) != timing["sha256"]):
        raise ValueError("use the same builds and host topology")
    data = dict(groups=groups, sha256=hashes(apps), revision=git("rev-parse", "HEAD"),
                clients=CLIENTS, warm_ms=WARM_MS, measure_ms=MEASURE_MS, trials=[])
    for step in schedule(groups):
        row = measure(groups, step, apps[step[-1]])
        data["trials"].append(row)
        print(*step, row["count"], row["cpu_ns"], row["wait_ns"], flush=True)
    if hashes(apps) != data["sha256"]:
        raise ValueError("timing binaries changed")
    audit(timing, data)
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
