"""Compare two independent load clients at one fixed connection count."""
import argparse
import json
import os
from pathlib import Path

from paired import rotation
from posts import COMMANDS, SERVERS, check, environment, executables, workload
from run import ROOT, load_client, measure, server

DRIVERS = ("Go", "Rust")
RUST = "bench/client/target/release/akashi-load"


def schedule(rounds, baseline):
    if baseline:
        # Rotate all four treatments to balance position and predecessor.
        orders = rotation([(app, client) for app in ("baseline", "Akashi") for client in DRIVERS])
    else:
        # Keep the client comparison adjacent for each server. Both clients
        # see the same server rotation, taking turns going first.
        orders = [[(app, client) for app in apps for client in (DRIVERS if i % 2 == 0 else DRIVERS[::-1])]
                  for i, apps in enumerate(rotation(list(SERVERS)))]
    if rounds <= 0 or rounds % len(orders):
        raise ValueError(f"rounds must be a positive multiple of {len(orders)}")
    for i in range(rounds):
        for app, client in orders[i % len(orders)]:
            yield i + 1, app, client


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--warm-ms", type=int, default=1000)
    parser.add_argument("--measure-ms", type=int, default=2000)
    parser.add_argument("--baseline", type=Path, help="compare two Akashi builds instead of six servers")
    parser.add_argument("--candidate", type=Path, help="override the Akashi executable for this experiment")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.rounds is None:
        args.rounds = 12 if args.baseline else 6
    if min(args.clients, args.measure_ms) <= 0 or args.warm_ms < 0:
        parser.error("invalid connection count or duration")
    orders = list(schedule(args.rounds, args.baseline))
    candidate = [str(args.candidate.resolve())] if args.candidate else COMMANDS["Akashi"]
    servers = {**COMMANDS, "Akashi": candidate}
    if args.baseline:
        servers = {"baseline": [str(args.baseline.resolve())], "Akashi": candidate}
    cases = workload()
    info = environment()
    trials = []
    with load_client() as go:
        clients = {"Go": [go], "Rust": [RUST]}
        commands = {**servers, **clients}
        hashes = executables(commands)
        if args.baseline and hashes["baseline"] == hashes["Akashi"]:
            parser.error("the two Akashi binaries are identical")
        for number, app, client in orders:
            load = os.getloadavg()[0]
            with server(["taskset", "-c", args.cpu, *servers[app], "json"]) as port:
                check(port, app, cases)
                sample = measure(clients[client][0], args, port, cases, args.clients)
            if sample["min_count"] <= 0:
                raise ValueError("a connection completed no requests")
            trials.append(dict(round=number, app=app, client=client, load1=load, **sample))
            print(trials[-1], flush=True)
        if executables(commands) != hashes:
            raise ValueError("a benchmark executable changed during the run")
    data = dict(**info, sha256=hashes, options=vars(args), trials=trials)
    args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
