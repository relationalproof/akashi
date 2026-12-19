"""Compare simultaneous single-request and pipelined connections on one worker."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fairness_build import CANDIDATES
from paired import rotation
from pipeline import hashes, trial
from placement import topology, validate_groups
from posts import environment, workload
from read_budget import commands
from run import ROOT

NAMES = ("stock", "repeat", *CANDIDATES)
# (connections with one outstanding request, connections with 32 outstanding)
MIXES = ((32, 0), (24, 8), (96, 32))


def schedule(groups):
    for index, order in enumerate(rotation(NAMES)):
        for offset in range(len(MIXES)):
            singles, bursts = MIXES[(index + offset) % len(MIXES)]
            for core, _ in groups:
                for name in order:
                    yield index + 1, core, singles, bursts, name


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--group", nargs=2, metavar=("SERVER", "CLIENTS"), action="append")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    groups = args.group or [("14", "8-13"), ("6", "0-5")]
    cores = topology(groups)
    validate_groups(groups, cores)
    servers = commands(args.bin, ("stock", *CANDIDATES))
    servers["repeat"] = servers["stock"]
    ids = hashes(servers)
    if len(set(ids.values())) != len(servers):
        raise ValueError("expected three distinct servers and the load client")
    data = dict(**environment(), groups=groups, cores=cores, warm_ms=400, measure_ms=1000,
                sha256=ids, trials=[])
    cases = workload()
    for number, core, singles, bursts, app in schedule(groups):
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
