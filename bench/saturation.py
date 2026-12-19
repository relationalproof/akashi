"""Sweep scheduled POST rates across six single-core servers."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

from cross import RUST
import paced
from paired import rotation
from placement import cpu_list, topology
from posts import COMMANDS, SERVERS, environment, executables, workload
from run import ROOT

# Bound the drain on slower servers. Every comparison uses all the listed
# rates, independent of results in this run.
NATIVE = ("Akashi", "Axum", "Ohkami", "Actix Web")
BANDS = (
    ((10_000, 30_000), SERVERS),
    ((60_000, 100_000), (*NATIVE, "Hono-Bun")),
    ((150_000, 200_000, 250_000, 300_000), NATIVE),
)
RATES = [rate for rates, _ in BANDS for rate in rates]


def schedule(reverse=False):
    # Interleave bands, rotating server position at every load. The replay
    # reverses the entire schedule, including predecessor order for odd sizes.
    trials = []
    for i, order in enumerate(rotation(RATES)[:len(SERVERS)]):
        for rate in order:
            apps, = [apps for rates, apps in BANDS if rate in rates]
            if i < len(apps):
                trials.extend((i + 1, rate, app) for app in rotation(apps)[i])
    return trials[::-1] if reverse else trials


def validate(opts, cores):
    if (opts["rates"] != RATES or type(opts["reverse"]) is not bool
            or opts["cpu"] != str(int(opts["cpu"])) or opts["pacer_cpu"] is None
            or opts["clients"] % 4 or opts["candidate"] is not None):
        raise ValueError("invalid sweep settings")
    paced.validate(opts, cores)
    cache = set(cpu_list(cores[opts["cpu"]]["l3"]))
    for cpu in [int(opts["cpu"]), *cpu_list(opts["clients_cpu"])]:
        if cpu not in cache or set(cpu_list(cores[str(cpu)]["l3"])) != cache:
            raise ValueError("client and server must share L3")
    for rate in RATES:
        if (rate * opts["measure_ms"] % 4000 or rate * opts["warm_ms"] % 4000
                or rate * opts["measure_ms"] < 1_000_000):
            raise ValueError("need whole case cycles and at least 1,000 measured slots")


def overloaded(row):
    # More than 5% still pending, and fewer than 95% of the second
    # half's scheduled count completed during that half.
    half, end = (sum(row["backlog"][i].values()) for i in (1, 3))
    return 20 * end > row["count"] and 40 * (end - half) > row["count"]


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", default="14")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--pacer-cpu", type=int, default=8)
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.candidate = None
    args.rates = RATES
    cores = topology([(args.cpu, args.clients_cpu)])
    validate(vars(args), cores)
    commands = {**COMMANDS, "Akashi": ["bazel-bin/examples/rason/rason_server"], "Rust": [RUST]}
    cases = workload()
    hashes = executables(commands)
    script = Path("bench/hono.mjs")
    data = dict(**environment(), options=vars(args), sha256=hashes, cores=cores,
                hono_sha256=sha256(script.read_bytes()).hexdigest(), trials=[])
    for number, rate, app in schedule(args.reverse):
        load = os.getloadavg()[0]
        sample = paced.trial(commands[app], app, rate, args, cases)
        row = dict(round=number, rate=rate, app=app, load1=load, **sample)
        data["trials"].append(row)
        print(number, rate, app, sample["p999_us"], sample["past_end"], overloaded(row), flush=True)
    if executables(commands) != hashes or data["hono_sha256"] != sha256(script.read_bytes()).hexdigest():
        raise ValueError("a benchmark executable or script changed during the run")
    args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
