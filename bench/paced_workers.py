"""Measure worker scaling and thread placement at a fixed offered rate."""
import argparse
import json
import os
import time
from pathlib import Path

from costs import stats
from cross import RUST
from paced import cpu_list, load, validate
from paired import rotation
from placement import topology
from posts import check, environment, executables, workload
from run import ROOT, server

MODES = {"one": 1, "two": 2, "four": 4, "pinned": 4}


def schedule(rounds, rates):
    if rounds <= 0 or rounds % 8 or len(rates) != 2 or not 0 < rates[0] < rates[1]:
        raise ValueError("expected two increasing rates and eight-round cycles")
    orders = rotation(list(MODES))
    for i in range(rounds):
        # Repeat each order with the opposite rate first.
        for rate in (rates[::-1] if (i % 2) ^ ((i // 4) % 2) else rates):
            for mode in orders[i % len(orders)]:
                yield i + 1, rate, mode


def masks(mode, cpus):
    if len(cpus) != 4:
        raise ValueError("expected four server CPUs")
    return [[c] for c in cpus] if mode == "pinned" else [sorted(cpus)] * MODES[mode]


def wait_for_workers(pid, expected):
    # The server publishes its port before spawning the other listeners' threads.
    deadline = time.monotonic() + 5
    while True:
        threads = sorted(stats(pid), key=int)
        if len(threads) == expected:
            return threads
        if len(threads) > expected or time.monotonic() >= deadline:
            raise ValueError(f"expected {expected} server threads, found {len(threads)}")
        time.sleep(0.001)


def trial(binary, mode, rate, args, cases):
    expected = masks(mode, cpu_list(args.cpu))
    command = ["taskset", "-c", args.cpu, binary, "json", "--workers", str(MODES[mode])]
    with server(command, with_pid=True) as (port, pid):
        threads = wait_for_workers(pid, len(expected))
        if mode == "pinned":
            for tid, cpus in zip(threads, expected):
                os.sched_setaffinity(int(tid), cpus)
        observed = [sorted(os.sched_getaffinity(int(tid))) for tid in threads]
        if observed != expected:
            raise ValueError("unexpected server affinity")
        check(port, mode, cases)
        before = stats(pid)
        sample = load(port, mode, rate, args, cases)
        after = stats(pid)
        if set(threads) != before.keys() or before.keys() != after.keys():
            raise ValueError("worker set changed")
        cpu = [after[t][0] - before[t][0] for t in threads]
        return dict(**sample, server_masks=observed, worker_ns=cpu)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", default="2-5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--pacer-cpu", type=int)
    parser.add_argument("--rounds", type=int, default=8)
    parser.add_argument("--rates", type=int, nargs=2, default=[30000, 90000])
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cpus = cpu_list(args.cpu)
    masks("one", cpus)
    cores = topology([(str(cpu), args.clients_cpu) for cpu in cpus])
    validate(vars(args), cores)
    orders = list(schedule(args.rounds, args.rates))
    cases = workload()
    binary = "bazel-bin/examples/rason/rason_server"
    cmds = {"Akashi": [binary], "Rust": [RUST]}
    info = dict(**environment(), experiment="paced-workers", options=vars(args), sha256=executables(cmds), cores=cores, trials=[])
    for number, rate, mode in orders:
        load1 = os.getloadavg()[0]
        sample = trial(binary, mode, rate, args, cases)
        info["trials"].append(dict(round=number, rate=rate, app=mode, load1=load1, **sample))
        print(number, rate, mode, sample["p999_us"], sample["past_end"], flush=True)
    if info["sha256"] != executables(cmds):
        raise ValueError("executable changed during experiment")
    args.out.write_text(json.dumps(info, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
