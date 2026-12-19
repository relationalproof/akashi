"""Match scheduled sliding HTTP windows across Akashi, Hono and Rust servers."""
import argparse
from itertools import product
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace

import paced
from paired import rotation
from pipeline import SERVERS, eligible, hashes, probe
from placement import topology, validate_groups
from posts import COMMANDS, check, environment, workload
from run import ROOT, server

APPS = {name: SERVERS[name] for name in ("Akashi", "Hono-Node", "Hono-Bun", "Axum-ND", "Ohkami")}
APPS["Actix Web"] = [*COMMANDS["Actix Web"], "json"]
DEPTHS = (1, 4, 8)
RATES = (200_000, 400_000)
CELLS = tuple(product(RATES, DEPTHS))
CLIENTS = 64


def preflight(core, cases):
    results = {}
    for app, command in APPS.items():
        with server(["taskset", "-c", core, *command]) as port:
            check(port, app, cases)
            results[app] = {str(d): [probe(port, cases, d, i) for i in range(len(cases))] for d in DEPTHS}
        print(app, [d for d in DEPTHS if app in eligible(results, d)], flush=True)
    return results


def schedule(groups, probes):
    # Complete one rotation on each CPU. Reversing server order on the
    # second group balances directed neighbors even for odd cohort sizes.
    orders = {d: rotation(eligible(probes, d)) for d in DEPTHS}
    for i, cells in enumerate(rotation(CELLS)):
        for j, (rate, depth) in enumerate(cells):
            if i >= len(orders[depth]):
                continue
            apps = orders[depth][i]
            for core, _ in groups if (i+j) % 2 == 0 else groups[::-1]:
                for app in apps if core == groups[0][0] else apps[::-1]:
                    yield i+1, core, rate, depth, app


def options(data, core):
    pool = dict(data["groups"])[core]
    return dict(cpu=core, clients_cpu=pool, pacer_cpu=paced.cpu_list(pool)[0],
                clients=CLIENTS, warm_ms=data["warm_ms"], measure_ms=data["measure_ms"], rates=RATES)


def validate(data):
    validate_groups(data["groups"], data["cores"])
    if (data["clients"] != CLIENTS or type(data["warm_ms"]) is not int
            or type(data["measure_ms"]) is not int or data["measure_ms"] < 5):
        raise ValueError("invalid cross-server window settings")
    for core, _ in data["groups"]:
        paced.validate(options(data, core), data["cores"])


def trial(data, key, cases):
    number, core, rate, depth, app = key
    opts = SimpleNamespace(**options(data, core))
    with server(["taskset", "-c", core, *APPS[app]], with_pid=True) as (port, pid):
        check(port, app, cases)
        # Count the complete server process, including helper threads.
        clock = ((~pid) << 3) | 2
        load1 = os.getloadavg()[0]
        start = time.clock_gettime_ns(clock)
        sample = paced.load(port, app, rate, opts, cases, window=depth, drain_timeout=60)
        cpu = time.clock_gettime_ns(clock) - start
    return dict(round=number, core=core, rate=rate, app=app, clients=CLIENTS,
                cpu_ns=cpu, load1=load1, **sample)


def order(rows):
    return [(r["round"], r["core"], r["rate"], r["window"], r["app"]) for r in rows]


def restore(saved, data):
    if any(saved[k] != data[k] for k in ("cores", "groups", "kernel", "sha256", "versions", "clients",
                                         "warm_ms", "measure_ms")):
        raise ValueError("checkpoint settings or binaries changed")
    rows = saved["trials"]
    plan = list(schedule(data["groups"], saved["probes"]))
    if order(rows) != plan[:len(rows)]:
        raise ValueError("invalid checkpoint order")
    data.update(probes=saved["probes"], trials=rows, resumed_after=[*saved["resumed_after"], len(rows)])


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--warm-ms", type=int, default=75)
    parser.add_argument("--measure-ms", type=int, default=250)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args()
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    data = dict(**environment(), groups=groups, cores=topology(groups), clients=CLIENTS,
                warm_ms=args.warm_ms, measure_ms=args.measure_ms, sha256=hashes(APPS),
                resumed_after=[], trials=[])
    validate(data)
    cases = workload()
    if args.checkpoint and args.checkpoint.resolve() == args.out.resolve():
        parser.error("use a separate checkpoint path")
    if args.checkpoint and args.checkpoint.exists():
        restore(json.loads(args.checkpoint.read_text()), data)
    else:
        data["probes"] = preflight(groups[0][0], cases)
    plan = list(schedule(groups, data["probes"]))
    if any("Akashi" not in eligible(data["probes"], d) or len(eligible(data["probes"], d)) < 2 for d in DEPTHS):
        raise ValueError("need Akashi and at least one peer at each depth")
    for key in plan[len(data["trials"]):]:
        row = trial(data, key, cases)
        data["trials"].append(row)
        print(len(data["trials"]), len(plan), *key, row["p999_us"], row["past_end"], flush=True)
        if args.checkpoint:
            temp = args.checkpoint.with_name(args.checkpoint.name + ".tmp")
            temp.write_text(json.dumps(data))
            temp.replace(args.checkpoint)
    if hashes(APPS) != data["sha256"]:
        raise ValueError("executable changed during comparison")
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
