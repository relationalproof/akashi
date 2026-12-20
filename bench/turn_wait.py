"""Repeat the 95% batch workload for five seconds per trial on disjoint CPU pools."""
import argparse
import json
import os
from pathlib import Path

from mixed import audit_trials, collect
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


def audit(data):
    audit_trials(data, schedule, SIZES, ms=MS)
    for r in data["trials"]:
        siblings = cpu_list(data["cores"][r["core"]]["siblings"])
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
    args = parser.parse_args()
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    collect(groups, commands(args.bin), args.out, schedule, SIZES, ms=MS, counters=counters)
    audit(json.loads(args.out.read_text()))
