"""Compare simultaneous single-request and pipelined connections on one worker."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fairness_build import ADAPTIVE, CANDIDATES
from paired import rotation
from pipeline import hashes, trial
from placement import topology, validate_groups
from posts import environment, workload
from read_budget import commands
from run import ROOT

NAMES = ("stock", "repeat", *CANDIDATES)
# (connections with one outstanding request, connections with 32 outstanding)
MIXES = ((32, 0), (24, 8), (96, 32))


def configuration(adaptive):
    if adaptive:
        return ("stock", "repeat", *ADAPTIVE), ((32, 0), (24, 8), (48, 16), (96, 32))
    return NAMES, MIXES


def schedule(groups, adaptive=False):
    names, mixes = configuration(adaptive)
    for index, order in enumerate(rotation(names)):
        for offset in range(len(mixes)):
            singles, bursts = mixes[(index + offset) % len(mixes)]
            for core, _ in groups:
                for name in order:
                    yield index + 1, core, singles, bursts, name


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--group", nargs=2, metavar=("SERVER", "CLIENTS"), action="append")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--adaptive", action="store_true", help="test the occupancy threshold at 32, 64 and 128 sockets")
    args = parser.parse_args()
    groups = args.group or [("14", "8-13"), ("6", "0-5")]
    cores = topology(groups)
    validate_groups(groups, cores)
    names, _ = configuration(args.adaptive)
    servers = commands(args.bin, ("stock", *names[2:]))
    servers["repeat"] = servers["stock"]
    ids = hashes(servers)
    if len(set(ids.values())) != len(servers):
        raise ValueError("expected three distinct servers and the load client")
    data = dict(**environment(), groups=groups, cores=cores, warm_ms=400, measure_ms=1000,
                adaptive=args.adaptive, sha256=ids, trials=[])
    cases = workload()
    for number, core, singles, bursts, app in schedule(groups, args.adaptive):
        opts = SimpleNamespace(cpu=core, clients_cpu=dict(groups)[core], clients=singles+bursts,
                               warm_ms=data["warm_ms"], measure_ms=data["measure_ms"])
        load = os.getloadavg()[0]
        row = trial(servers[app], 32, opts, cases, singles=singles)
        data["trials"].append(dict(round=number, core=core, singles=singles, bursts=bursts,
                                   app=app, load1=load, **row))
        print(number, core, singles, bursts, app, row["count"], row["single"]["p999_ns"], flush=True)
    if hashes(servers) != ids:
        raise ValueError("executables changed during benchmark")
    args.out.write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
