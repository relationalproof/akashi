"""Repeat the 95% batch workload for five seconds per trial on disjoint CPU pools."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import pipeline

from mixed import audit_trials, collect, measure
from placement import cpu_list
from run import ROOT
from socket_batch import snapshot
from turns import SIZES, commands, schedule as full_schedule

MS = 5000
SHARE = 95


def schedule(groups):
    return (step for step in full_schedule(groups) if step[2] == SHARE)


def counters(pid):
    result = snapshot(pid)
    core, = os.sched_getaffinity(pid)
    path = Path(f"/sys/devices/system/cpu/cpu{core}/topology/thread_siblings_list")
    siblings = set(cpu_list(path.read_text().strip())) - {core}
    result.update(sibling_ticks=0, busy_ticks=0)
    for line in Path("/proc/stat").read_text().splitlines():
        cpu, *fields = line.split()
        if cpu.startswith("cpu") and cpu[3:].isdigit() and int(cpu[3:]) in siblings:
            # guest and guest_nice are already in user and nice.
            ticks = list(map(int, fields[:8]))
            result["sibling_ticks"] += sum(ticks)
            result["busy_ticks"] += sum(ticks) - ticks[3] - ticks[4]
    return result


CONTROL = {name: SIZES[name] for name in ("wide", "two")}


def pressure_order(groups):
    for i in range(4):
        for core, _ in groups if i % 2 == 0 else groups[::-1]:
            names = list(CONTROL)
            if (i % 2 == 0) == (core == groups[0][0]):
                names.reverse()
            for name in names:
                yield i+1, core, SHARE, name


def pressure(groups, step, command, ms, counters):
    core = int(step[1])
    path = Path(f"/sys/devices/system/cpu/cpu{core}/topology/thread_siblings_list")
    sibling, = set(cpu_list(path.read_text().strip())) - {core}
    # Limit the child lifetime even if the controller is interrupted.
    script = "import time\nend = time.monotonic()+30\nwhile time.monotonic() < end: pass"
    with subprocess.Popen(["taskset", "-c", str(sibling), sys.executable, "-c", script]) as load:
        try:
            row = measure(groups, step, command, ms, counters)
            if load.poll() is not None or os.sched_getaffinity(load.pid) != {sibling}:
                raise ValueError("SMT load failed")
            return dict(row, busy_cpu=sibling)
        finally:
            load.terminate()


def audit(data, control=False):
    audit_trials(data, pressure_order if control else schedule, CONTROL if control else SIZES, ms=MS)
    for r in data["trials"]:
        siblings = cpu_list(data["cores"][r["core"]]["siblings"])
        if control and set(siblings) - {int(r["core"])} != {r["busy_cpu"]}:
            raise ValueError("incorrect pressure placement")
        if (any(type(r[k]) is not int for k in ("busy_ticks", "sibling_ticks"))
                or not 0 <= r["busy_ticks"] <= r["sibling_ticks"]
                or bool(r["sibling_ticks"]) != (len(siblings) > 1)):
            raise ValueError("inconsistent SMT counters")


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--client", help="use a previously built, uninstrumented Rust client")
    parser.add_argument("--pressure", action="store_true", help="run a busy loop on the worker SMT sibling")
    args = parser.parse_args()
    if args.client:
        pipeline.RUST = args.client
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    apps = commands(args.bin)
    if args.pressure:
        collect(groups, {k: apps[k] for k in CONTROL}, args.out, pressure_order, CONTROL,
                ms=MS, counters=counters, run=pressure)
    else:
        collect(groups, apps, args.out, schedule, SIZES, ms=MS, counters=counters)
    audit(json.loads(args.out.read_text()), args.pressure)
