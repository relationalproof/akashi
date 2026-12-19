"""Compare socket read budgets in balanced bursts and sustained depth-32 runs."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from paired import rotation
from pipeline import DEPTHS, hashes, probe, trial
from placement import topology, validate_groups
from posts import check, environment, workload
from read_budget_build import BUILDS, builds
from run import ROOT, server

SUSTAINED = 10
TARGET = 1_000_000
RESPONSE_BUILDS = ("stock-old", "stock-new", "wide-old", "wide-new")
RESPONSE_DEPTHS = (1, 32)


def commands(folder, names=BUILDS):
    return {name: [str((folder / name / "rason_server").resolve()), "json"] for name in names}


def schedule(groups, names=BUILDS, depths=DEPTHS):
    orders = rotation(names)
    levels = rotation(depths)
    for i in range(len(orders)):
        for depth in levels[i % len(levels)]:
            for core, _ in groups:
                for app in orders[(i + depths.index(depth)) % len(orders)]:
                    yield i + 1, core, depth, app, 1
    for index, (core, _) in enumerate(groups):
        for app in (names if index == 0 else names[::-1]):
            yield 1, core, 32, app, SUSTAINED


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--group", nargs=2, metavar=("SERVER", "CLIENTS"), action="append")
    parser.add_argument("--out", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--response-baseline", type=Path, help="compare two builds with the same socket policies")
    mode.add_argument("--adaptive", action="store_true", help="compare adaptive reads with three fixed controls")
    args = parser.parse_args()
    names = builds(args.adaptive)
    groups = args.group or [("14", "8-13"), ("6", "0-5")]
    cores = topology(groups)
    validate_groups(groups, cores)
    depths = DEPTHS
    if args.response_baseline:
        names, depths = RESPONSE_BUILDS, RESPONSE_DEPTHS
        servers = {}
        for policy, build in [("stock", "private8"), ("wide", "borrowed16")]:
            for label, folder in [("old", args.response_baseline), ("new", args.bin)]:
                servers[f"{policy}-{label}"] = commands(folder, (build,))[build]
    else:
        servers = commands(args.bin, names)
    data = dict(**environment(), groups=groups, cores=cores, clients=32, warm_ms=400,
                adaptive=args.adaptive, sha256=hashes(servers), trials=[])
    if len(set(data["sha256"].values())) != len(servers) + 1:
        raise ValueError("expected distinct builds")
    cases = workload()
    for app, cmd in servers.items():
        with server(["taskset", "-c", groups[0][0], *cmd]) as port:
            check(port, app, cases)
            for depth in depths:
                for offset in range(len(cases)):
                    result = probe(port, cases, depth, offset)
                    if result["completed"] != depth or result["error"]:
                        raise ValueError((app, depth, offset, result))
    for number, core, depth, app, duration in schedule(groups, names, depths):
        options = SimpleNamespace(cpu=core, clients_cpu=dict(groups)[core], clients=data["clients"],
                                  warm_ms=data["warm_ms"], measure_ms=duration * 1000)
        load = os.getloadavg()[0]
        row = trial(servers[app], depth, options, cases)
        data["trials"].append(dict(round=number, core=core, depth=depth, app=app,
                                   duration=duration, load1=load, **row))
        print(number, core, depth, app, row["seconds"], flush=True)
    if hashes(servers) != data["sha256"]:
        raise ValueError("benchmark executable changed")
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
