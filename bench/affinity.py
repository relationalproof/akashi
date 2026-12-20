"""Compare pooled and individually pinned Tokio workers with a same-build repeat."""
import argparse
from functools import partial
from itertools import permutations
import json
import os
from pathlib import Path

from cost_report import check_hashes
from drivers import measure, validate_rows
from duel import CLIENTS, GROUPS, MS, SERVERS, WARM_MS, snapshot
from pipeline import hashes
from placement import cpu_list, topology, validate_groups
from posts import environment
from run import ROOT

MODES = ("pool", "repeat", "pinned")
MASKS = ("/sys/devices/system/cpu/isolated", "/sys/fs/cgroup/cpuset.cpus.isolated")


def isolation():
    masks = []
    for path in map(Path, MASKS):
        value = path.read_text().strip() if path.exists() else ""
        masks.append(cpu_list(value) if value else [])
    return masks


def siblings(cores, cpus):
    return {s for c in cpus for s in cpu_list(cores[str(c)]["siblings"])} - set(cpus)


def isolated(info):
    cpus = set(map(int, info["cores"]))
    return cpus | siblings(info["cores"], cpus) <= set().union(*info["isolation"])


def schedule(groups):
    for i, order in enumerate(permutations(MODES)):
        for j, (core, _) in enumerate(groups):
            for mode in order if not j else order[::-1]:
                for app in SERVERS if (i+j) % 2 == 0 else reversed(SERVERS):
                    yield ("comparison", i+1, core, 0, app, "tokio"), mode


def counters(cores, pool, core, pid):
    if os.sched_getaffinity(pid) != {int(core)}:
        raise ValueError("HTTP thread moved")
    out = snapshot(pid)
    ticks = {}
    for line in Path("/proc/stat").read_text().splitlines():
        name, *values = line.split()
        if name.startswith("cpu") and name[3:].isdigit():
            fields = list(map(int, values[:8]))
            ticks[int(name[3:])] = (sum(fields), sum(fields)-fields[3]-fields[4])
    for label, selected in (("server", [int(core)]), ("client", cpu_list(pool))):
        peers = siblings(cores, selected)
        out[label+"_ticks"] = sum(ticks[s][0] for s in peers)
        out[label+"_busy"] = sum(ticks[s][1] for s in peers)
    return out


def check_workers(row, pool, mode):
    cpus = sorted(cpu_list(pool))
    workers = row["placement"]
    expected = [[c] for c in cpus] if mode == "pinned" else [cpus]*len(cpus)
    if ([w["mask"] for w in workers] != expected or len({w["tid"] for w in workers}) != len(cpus)
            or any(type(w["tid"]) is not int or w["tid"] < 1 or
                   any(type(w[k]) is not int or w[k] < 0 for k in ("run_ns", "wait_ns", "slices"))
                   for w in workers)):
        raise ValueError("invalid worker affinity or counters")


def validate(data, incomplete=False):
    groups, cores, rows = data["groups"], data["cores"], data["trials"]
    validate_groups(groups, cores)
    check_hashes(data, (*SERVERS, "Rust"))
    if (data["clients"] != CLIENTS or data["duration_ms"] != MS or data["warm_ms"] != WARM_MS
            or len(data["isolation"]) != len(MASKS)
            or any(type(cpu) is not int or cpu < 0 for mask in data["isolation"] for cpu in mask)):
        raise ValueError("invalid affinity settings")
    plan, modes = zip(*schedule(groups))
    validate_rows(groups, rows, list(plan), incomplete, ms=MS)
    for r, mode in zip(rows, modes):
        if (r["mode"] != mode or type(r["wait_ns"]) is not int or r["wait_ns"] < 0
                or type(r["slices"]) is not int or r["slices"] < 1):
            raise ValueError("invalid mode or server scheduling")
        check_workers(r, dict(groups)[r["core"]], mode)
        for label in ("server", "client"):
            total, busy = r[label+"_ticks"], r[label+"_busy"]
            if type(total) is not int or type(busy) is not int or not 0 <= busy <= total:
                raise ValueError("invalid sibling activity")


def run(groups, out, require_isolated):
    info = dict(**environment(), groups=groups, cores=topology(groups), isolation=isolation(),
                clients=CLIENTS, duration_ms=MS, warm_ms=WARM_MS, sha256=hashes(SERVERS))
    if require_isolated and not isolated(info):
        raise ValueError("isolation masks must cover benchmark CPUs and SMT siblings")
    data = json.loads(out.read_text()) if out.exists() else dict(**info, trials=[])
    if any(data[k] != v for k, v in info.items() if k != "revision"):
        raise ValueError("host or executables changed")
    validate(data, incomplete=True)
    for step, mode in list(schedule(groups))[len(data["trials"]):]:
        core = step[2]
        stats = partial(counters, info["cores"], dict(groups)[core], core)
        row = measure(groups, step, SERVERS, ms=MS, snapshot=stats, pin_workers=mode == "pinned")
        data["trials"].append(dict(mode=mode, **row))
        validate(data, incomplete=True)
        if hashes(SERVERS) != info["sha256"] or isolation() != info["isolation"]:
            raise ValueError("executables or isolation changed")
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2)+"\n")
        tmp.replace(out)
        print(len(data["trials"]), core, mode, row["app"], row["count"], row["single"]["p99_ns"], flush=True)
    validate(data)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--require-isolated", action="store_true")
    args = parser.parse_args()
    run(args.group or GROUPS, args.out, args.require_isolated)
