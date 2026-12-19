"""Pair Akashi with each peer, measuring server CPU and user instructions separately."""
import argparse
import csv
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

from cross import DRIVERS, RUST
from paired import rotation
from posts import COMMANDS, check, environment, executables, workload
from run import ROOT, load_client, measure, server

PEERS = ("Axum", "Ohkami")


def rejected():
    """All responses are 400, with both syntax and schema errors."""
    boolean = workload()[-1]
    cases = [boolean]
    for payload, field, message in [
        ('{}', 'title', 'required field'),
        (r'{"title":"ok","\u0074itle":"duplicate"}', 'title', 'duplicate field'),
        ('{"title":false,"x":[0,]}', '', 'invalid JSON document'),
        ('{"title":null,"metadata":[' + ','.join(['{"n":42}'] * 64) + ']}', 'title', 'expected a string'),
    ]:
        body = json.dumps(dict(error=message, field=field), separators=(",", ":"))
        cases.append(dict(boolean, JSON=payload, Body=body))
    return cases


def schedule(rounds, baseline):
    peers = ("baseline",) if baseline else PEERS
    if rounds < 1 or rounds % 4:
        raise ValueError("use a positive multiple of four rounds")
    # Rotate the four (peer, client) pairs and reverse the two servers
    # within each pair on alternate rounds.
    orders = rotation([(p, c) for p in peers for c in DRIVERS])
    for i in range(rounds):
        for peer, client in orders[i % len(orders)]:
            for app in ((peer, "Akashi") if i % 2 else ("Akashi", peer)):
                yield i+1, peer, client, app


def counters(raw):
    found = {}
    for row in csv.reader(raw.splitlines()):
        if len(row) < 5 or row[2] not in ("instructions:u", "cycles:u"):
            continue
        name = row[2].split(":")[0]
        if name in found or not row[0].isdigit() or int(row[0]) <= 0 or float(row[4]) != 100:
            raise ValueError(("invalid or multiplexed counter", row))
        found[name] = int(row[0])
    if set(found) != {"instructions", "cycles"}:
        raise ValueError(("missing server counters", raw))
    return found


def stats(pid):
    return {p.name: list(map(int, (p / "schedstat").read_text().split()))
            for p in Path(f"/proc/{pid}/task").iterdir()}


def trial(binary, client, args, cases, output, *, server_args=()):
    with server(["taskset", "-c", args.cpu, binary, "json", *server_args], with_pid=True) as (port, pid):
        check(port, binary, cases)
        cfg = SimpleNamespace(warm_ms=0, measure_ms=args.warm_ms, clients_cpu=args.clients_cpu)
        measure(client, cfg, port, cases, args.clients)
        cfg.measure_ms = args.measure_ms
        prefix = ["perf", "stat", "-x,", "-e", "instructions:u,cycles:u", "-p", str(pid),
                  "--output", str(output), "--"]
        before = stats(pid)
        sample = measure(client, cfg, port, cases, args.clients, prefix=prefix)
        after = stats(pid)
        if before.keys() != after.keys() or sample["min_count"] <= 0:
            raise ValueError("server threads changed or a connection made no progress")
        cpu, wait, slices = [sum(after[k][i] - before[k][i] for k in after) for i in range(3)]
        return dict(**sample, cpu_ns=cpu, wait_ns=wait, slices=slices, tasks=len(after),
                    **counters(output.read_text()))


def main():
    os.chdir(ROOT)
    os.environ["LC_ALL"] = "C"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path, help="override the Akashi executable for this experiment")
    parser.add_argument("--rejected", action="store_true", help="compare two Akashi builds on invalid POST bodies")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if min(args.warm_ms, args.measure_ms, args.clients) <= 0:
        parser.error("all counts and durations must be positive")
    if args.rejected and not args.baseline:
        parser.error("--rejected requires --baseline because server validation policies differ")
    orders = list(schedule(args.rounds, args.baseline))
    binaries = {"baseline": str(args.baseline.resolve())} if args.baseline else {p: COMMANDS[p][0] for p in PEERS}
    binaries["Akashi"] = str(args.candidate.resolve()) if args.candidate else COMMANDS["Akashi"][0]
    info = environment()
    cases = rejected() if args.rejected else workload()
    trials = []
    with tempfile.TemporaryDirectory() as temp, load_client() as go:
        clients = {"Go": go, "Rust": RUST}
        commands = {k: [exe] for k, exe in {**binaries, **clients}.items()}
        hashes = executables(commands)
        if len(set(hashes.values())) != len(hashes):
            parser.error("expected distinct binaries")
        for number, peer, client, app in orders:
            load = os.getloadavg()[0]
            sample = trial(binaries[app], clients[client], args, cases, Path(temp) / "stat")
            trials.append(dict(round=number, peer=peer, client=client, app=app, load1=load, **sample))
            print(trials[-1], flush=True)
        if hashes != executables(commands):
            raise ValueError("benchmark executable changed")
    args.out.write_text(json.dumps(dict(**info, sha256=hashes, options=vars(args), trials=trials),
                                   indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
