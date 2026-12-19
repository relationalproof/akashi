"""Compare 1, 2 and 4 Akashi JSON workers on a fixed set of server CPUs."""
import argparse
from itertools import product
import json
import os
from pathlib import Path
import tempfile

from costs import trial
from cross import DRIVERS, RUST
from paired import rotation
from placement import cpu_list
from posts import environment, executables, workload
from run import ROOT, load_client
from workers import WORKERS


def schedule(rounds):
    orders = rotation(list(product(WORKERS, DRIVERS)))
    if rounds <= 0 or rounds % len(orders):
        raise ValueError("use a positive multiple of six rounds")
    for i in range(rounds):
        for n, client in orders[i % len(orders)]:
            yield i + 1, n, client


def main():
    os.chdir(ROOT)
    os.environ["LC_ALL"] = "C"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("bazel-bin/examples/rason/rason_server"))
    parser.add_argument("--cpu", default="2-5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if min(args.clients, args.warm_ms, args.measure_ms) < 1:
        parser.error("expected positive durations and client count")
    if set(cpu_list(args.cpu)).intersection(cpu_list(args.clients_cpu)):
        parser.error("client and worker CPU sets must be disjoint")
    orders = list(schedule(args.rounds))
    data = dict(**environment(), options=vars(args), trials=[])
    cases = workload()
    with tempfile.TemporaryDirectory() as temp, load_client() as go:
        commands = {"server": [str(args.binary)], "Go": [go], "Rust": [RUST]}
        data["sha256"] = executables(commands)
        for number, workers, driver in orders:
            load = os.getloadavg()[0]
            row = trial(str(args.binary), commands[driver][0], args, cases, Path(temp) / "stat",
                        server_args=("--workers", str(workers)))
            if row["tasks"] != workers:
                raise ValueError("unexpected server thread count")
            data["trials"].append(dict(round=number, workers=workers, client=driver, load1=load, **row))
            print(number, workers, driver, row["p999_us"], flush=True)
        if data["sha256"] != executables(commands):
            raise ValueError("binary changed during experiment")
    args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
