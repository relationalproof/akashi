"""Offer the same scheduled JSON arrivals to each HTTP server."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from cross import RUST
from paired import rotation
from placement import cpu_list, topology
from posts import COMMANDS, SERVERS, check, environment, executables, workload
from run import ROOT, server

PAIR = ("Akashi", "candidate")
TRIO = ("Akashi", "intermediate", "candidate")
PACERS = ("shared", "split")


def schedule(rounds, rates, paired, compare_pacer=False, intermediate=False):
    if intermediate:
        if not paired or compare_pacer or rounds <= 0 or rounds % 6 or len(rates) != 2 or not 0 < rates[0] < rates[1]:
            raise ValueError("expected a candidate, two increasing rates and six-round blocks")
        # Cross each position with each rate order by alternating forward and reverse rotations.
        orders = rotation(TRIO)
        for i in range(rounds):
            order = orders[(i // 2) % 3]
            for rate in (rates[::-1] if i % 2 else rates):
                for app in (order[::-1] if i % 2 else order):
                    yield i + 1, rate, app
        return
    apps = PACERS if compare_pacer else PAIR if paired else SERVERS
    paired = paired or compare_pacer
    if rounds <= 0 or rounds % (4 if paired else len(apps)) or len(rates) != 2 or not 0 < rates[0] < rates[1]:
        raise ValueError("expected two increasing rates and complete rotations")
    orders = rotation(apps)
    for i in range(rounds):
        # Cross both binary orders with both rate orders in each four-round pair study.
        reverse = (i // 2 if paired else i) % 2
        for rate in (rates[::-1] if reverse else rates):
            for app in orders[i % len(apps)]:
                yield i + 1, rate, app


def validate(opts, cores):
    pool = cpu_list(opts["clients_cpu"])
    if opts.get("baseline") and not opts.get("candidate"):
        raise ValueError("--baseline requires a paired candidate")
    if opts.get("compare_pacer") and (opts.get("pacer_cpu") is None or opts["candidate"]):
        raise ValueError("compare pacing with --pacer-cpu on a single server build")
    if opts.get("pacer_cpu") is not None and opts["pacer_cpu"] not in pool:
        raise ValueError("pacer CPU must be in the client pool")
    used = set()
    for core in [*cpu_list(opts["cpu"]), *pool]:
        siblings = set(cpu_list(cores[str(core)]["siblings"]))
        if core not in siblings or siblings & used:
            raise ValueError("overlapping physical cores")
        used.update(siblings)
    if len(pool) < 2 or opts["clients"] <= 0 or opts["warm_ms"] < 0 or opts["measure_ms"] <= 0:
        raise ValueError("need separate pacing and I/O cores, connections and a measurement window")
    for rate in opts["rates"]:
        for window in ("warm_ms", "measure_ms"):
            count, remainder = divmod(rate * opts[window], 1000)
            if remainder or count > 10000000 or (window == "measure_ms" and count < opts["clients"]):
                raise ValueError("invalid arrival count")


def layout(opts, app):
    pool = cpu_list(opts["clients_cpu"])
    pacer = None if app == "shared" else opts.get("pacer_cpu")
    return pacer, [c for c in pool if c != pacer]


def check_affinity(sample, opts, app):
    pacer, workers = layout(opts, app)
    masks = sample["affinity"]
    expected = set(workers) if pacer is None else {pacer}
    if (set(cpu_list(masks["pacer"])) != expected
            or len(masks["workers"]) != len(cpu_list(opts["clients_cpu"])) - 1
            or any(set(cpu_list(mask)) != set(workers) for mask in masks["workers"])):
        raise ValueError("unexpected client affinity")


def load(port, app, rate, args, cases, *, window=None, drain_timeout=15, stderr=None, rotate_cases=False):
    cfg = dict(Port=port, Clients=args.clients, Cases=cases, WarmMS=args.warm_ms,
               MeasureMS=args.measure_ms, Rate=rate, Meter=False, ReuseBody=False)
    if window is not None:
        cfg["Window"] = window
    if rotate_cases:
        cfg["RotateCases"] = True
    threads = len(cpu_list(args.clients_cpu)) - 1
    pacer, pool = layout(vars(args), app)
    cfg["PacerCpu"] = pacer
    sample = json.loads(subprocess.check_output(
        ["taskset", "-c", ",".join(map(str, pool)), RUST], input=json.dumps(cfg), text=True,
        env=dict(os.environ, TOKIO_WORKER_THREADS=str(threads)),
        stderr=stderr, timeout=drain_timeout + (args.warm_ms + args.measure_ms) / 1000))
    check_affinity(sample, vars(args), app)
    return sample


def trial(command, app, rate, args, cases, *, window=None, server_cpu=False):
    with server(["taskset", "-c", args.cpu, *command, "json"], with_pid=True) as (port, pid):
        check(port, app, cases)
        # Only compare schedstat for the single-threaded Akashi builds.
        stats = Path(f"/proc/{pid}/schedstat")
        measure_cpu = server_cpu or bool(getattr(args, "candidate", None))
        if measure_cpu:
            before = int(stats.read_text().split()[0])
        sample = load(port, app, rate, args, cases, window=window)
        if measure_cpu:
            if len(list(Path(f"/proc/{pid}/task").iterdir())) != 1:
                raise ValueError("expected one server thread")
            sample["cpu_ns"] = int(stats.read_text().split()[0]) - before
    return sample


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", default="14")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--pacer-cpu", type=int, help="reserve one of the client CPUs for pacing")
    parser.add_argument("--compare-pacer", action="store_true", help="pair shared and split client CPUs on Akashi")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--rates", type=int, nargs=2, default=[10000, 30000])
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--baseline", type=Path, help="override the reference build for a candidate pair")
    parser.add_argument("--intermediate", type=Path, help="compare three builds in six-round blocks")
    parser.add_argument("--candidate", type=Path, help="pair another build with the Rason example")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.rounds is None:
        args.rounds = 8 if (args.candidate and not args.intermediate) or args.compare_pacer else 6
    cores = topology([(args.cpu, args.clients_cpu)])
    validate(vars(args), cores)
    orders = list(schedule(args.rounds, args.rates, args.candidate, args.compare_pacer, args.intermediate))
    reference = str(args.baseline.resolve()) if args.baseline else "bazel-bin/examples/rason/rason_server"
    servers = {"Akashi": [reference]}
    if args.candidate:
        if args.intermediate:
            servers["intermediate"] = [str(args.intermediate.resolve())]
        servers["candidate"] = [str(args.candidate.resolve())]
    elif not args.compare_pacer:
        servers = {**COMMANDS, **servers}
    commands = {**servers, "Rust": [RUST]}
    hashes = executables(commands)
    if args.candidate and len(set(hashes.values())) != len(hashes):
        parser.error("identical Akashi binaries")
    cases = workload()
    data = dict(**environment(), options=vars(args), sha256=hashes, cores=cores, trials=[])
    for number, rate, app in orders:
        load = os.getloadavg()[0]
        sample = trial(servers["Akashi" if args.compare_pacer else app], app, rate, args, cases)
        data["trials"].append(dict(round=number, rate=rate, app=app, load1=load, **sample))
        print(number, rate, app, sample["p999_us"], sample["past_end"], flush=True)
    if executables(commands) != hashes:
        raise ValueError("a benchmark executable changed during the run")
    args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
