"""Compare Akashi worker counts with the same loopback client and fixed CPU sets."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess

from run import APPS, ROOT, check_http, load_client, measure, median, server, workload

WORKERS = (1, 2, 4)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--cpu", default="2-5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=64)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--warm-ms", type=int, default=750)
    parser.add_argument("--measure-ms", type=int, default=1250)
    parser.add_argument("--out", type=Path, default=Path("bench/workers.json"))
    args = parser.parse_args()
    if args.rounds <= 0 or args.rounds % len(WORKERS):
        parser.error("rounds must be a positive multiple of three to balance the order")
    if not 1 <= args.clients <= 1024 or args.warm_ms < 0 or args.measure_ms <= 0:
        parser.error("expected 1–1024 clients, nonnegative warmup and positive measurement time")

    trials = []
    cases = workload("overlap")
    with load_client() as client:
        for i in range(args.rounds):
            shift = i % len(WORKERS)
            for n in WORKERS[shift:] + WORKERS[:shift]:
                cmd = ["taskset", "-c", args.cpu, *APPS["Akashi"], "overlap", "--workers", str(n)]
                with server(cmd) as port:
                    check_http(port, "overlap", "Akashi")
                    sample = measure(client, args, port, cases, args.clients)
                if not 0 < sample["p50_us"] <= sample["p99_us"] or sample["count"] <= 0:
                    raise ValueError(sample)
                trials.append(dict(round=i+1, workers=n, **sample))
                print(trials[-1], flush=True)
    medians = {n: median([{k: t[k] for k in ("rps", "p50_us", "p99_us")}
                          for t in trials if t["workers"] == n]) for n in WORKERS}
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  kernel=platform.release(), table="overlap", options=vars(args),
                  trials=trials, medians=medians)
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(medians, indent=2))


if __name__ == "__main__":
    main()
