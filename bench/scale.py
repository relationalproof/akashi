"""Median lookup time for increasingly large exact-route tables."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument("--cpu", default="5")
parser.add_argument("--rounds", type=int, default=5)
args = parser.parse_args()
report = {}
for n in (10, 100, 1000, 10000):
    trials = []
    for _ in range(args.rounds):
        line = subprocess.check_output(["taskset", "-c", args.cpu, "bazel-bin/cli/akashi_cli", "scale", str(n)])
        build, linear, radix, checksum = map(int, line.split())
        expected = sum((j * 7919) % n + 1 for j in range(128) if j % 4 != 3)
        if checksum != expected:
            raise ValueError((n, checksum, expected))
        trials.append(dict(build_us=build / 1000, linear_ns=linear / (128 * (200000 // n)),
                           radix_ns=radix / (128 * 5000)))
    medians = {k: statistics.median(row[k] for row in trials) for k in trials[0]}
    report[n] = dict(trials=trials, medians=medians)
    print(n, medians, flush=True)
Path("bench/scale.json").write_text(json.dumps(dict(cpu=args.cpu, results=report), indent=2) + "\n")
