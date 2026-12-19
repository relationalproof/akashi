"""Cross the same client CPU pools with two server cores in separate L3 groups."""
import argparse
from itertools import product
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile

from costs import trial
from cross import DRIVERS, RUST
from paired import rotation
from posts import environment, executables, workload
from run import ROOT, load_client

PLACEMENTS = ("separate", "shared")


def cpu_list(spec):
    values = []
    for chunk in spec.split(","):
        start, sep, stop = chunk.partition("-")
        lo, hi = int(start), int(stop) if sep else int(start)
        if lo < 0 or lo > hi:
            raise ValueError("invalid CPU range")
        values.extend(range(lo, hi + 1))
    if not values or len(values) != len(set(values)):
        raise ValueError("empty or repeated CPUs")
    return values


def topology(groups):
    records = {}
    for core, pool in groups:
        for cpu in [int(core), *cpu_list(pool)]:
            if cpu not in os.sched_getaffinity(0):
                raise ValueError(f"CPU {cpu} unavailable")
            root = Path(f"/sys/devices/system/cpu/cpu{cpu}")
            l3, = [p for p in (root / "cache").glob("index*") if (p / "level").read_text().strip() == "3"]
            records[str(cpu)] = dict(l3=(l3 / "shared_cpu_list").read_text().strip(),
                                     siblings=(root / "topology/thread_siblings_list").read_text().strip())
    return records


def validate_groups(groups, records):
    if len(groups) != 2 or len(cpu_list(groups[0][1])) != len(cpu_list(groups[1][1])):
        raise ValueError("expected two equal-size client pools")
    used, caches = set(), set()
    for core, pool in groups:
        cache = set(cpu_list(records[core]["l3"]))
        if caches & cache:
            raise ValueError("expected separate L3 groups")
        caches.update(cache)
        for cpu in [int(core), *cpu_list(pool)]:
            record = records[str(cpu)]
            siblings = set(cpu_list(record["siblings"]))
            if cpu not in cache or cache != set(cpu_list(record["l3"])):
                raise ValueError("pool does not share server L3")
            if cpu not in siblings or used & siblings:
                raise ValueError("overlapping physical cores")
            used.update(siblings)


def schedule(groups, rounds):
    pairs = list(product(range(2), DRIVERS))
    if rounds <= 0 or rounds % len(pairs):
        raise ValueError("use a positive multiple of four rounds")
    orders = rotation(pairs)
    for i in range(rounds):
        for group, driver in orders[i % len(orders)]:
            for placement in (PLACEMENTS if i % 2 == 0 else PLACEMENTS[::-1]):
                pool = group if placement == "shared" else 1 - group
                yield i + 1, groups[group][0], driver, placement, groups[pool][1]


def main():
    os.chdir(ROOT)
    os.environ["LC_ALL"] = "C"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("bazel-bin/examples/rason/rason_server"))
    parser.add_argument("--group", nargs=2, metavar=("SERVER", "CLIENTS"), action="append")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--rounds", type=int, default=8)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if min(args.clients, args.warm_ms, args.measure_ms) < 1:
        parser.error("expected positive durations and client count")
    groups = args.group or [("5", "0-4,6"), ("14", "8-13")]
    cores = topology(groups)
    validate_groups(groups, cores)
    orders = list(schedule(groups, args.rounds))
    data = dict(**environment(), options=vars(args), groups=groups, cores=cores, trials=[])
    cases = workload()
    with tempfile.TemporaryDirectory() as temp, load_client() as go:
        commands = {"server": [str(args.binary)], "Go": [go], "Rust": [RUST]}
        data["sha256"] = executables(commands)
        for number, cpu, driver, placement, pool in orders:
            cfg = SimpleNamespace(**vars(args), cpu=cpu, clients_cpu=pool)
            load = os.getloadavg()[0]
            row = trial(str(args.binary), commands[driver][0], cfg, cases, Path(temp) / "stat")
            data["trials"].append(dict(round=number, cpu=cpu, client=driver, placement=placement,
                                       pool=pool, load1=load, **row))
            print(number, cpu, driver, placement, row["p999_us"], flush=True)
        if data["sha256"] != executables(commands) or topology(groups) != cores:
            raise ValueError("binary or CPU topology changed during experiment")
    args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
