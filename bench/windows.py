"""Vary HTTP pipeline depth and socket count at a fixed scheduled rate."""
import argparse
from itertools import product
import json
import os
from pathlib import Path
from types import SimpleNamespace

from cross import RUST
import paced
from paired import rotation
from placement import topology, validate_groups
from posts import environment, executables, workload
from run import ROOT

CELLS = {f"{n}x{d}": (n, d) for n, d in product((32, 64, 256), (1, 4, 8))}
CONTROLS = ("256x1", "repeat")
CELLS["repeat"] = CELLS[CONTROLS[0]]
COMMANDS = {"Akashi": ["bazel-bin/examples/rason/rason_server"], "Rust": [RUST]}


def schedule(groups):
    # Alternate the CPU order between rounds. Both CPUs see each cell in
    # every position, and every ordered pair of neighbors exactly once.
    for number, order in enumerate(rotation(tuple(CELLS)), 1):
        for core, _ in groups if number % 2 else groups[::-1]:
            for name in order if core == groups[0][0] else order[::-1]:
                yield number, core, name


def settings(data, core, name):
    pool = dict(data["groups"])[core]
    return dict(cpu=core, clients_cpu=pool, pacer_cpu=paced.cpu_list(pool)[0],
                clients=CELLS[name][0], warm_ms=data["warm_ms"], measure_ms=data["measure_ms"],
                rates=[data["rate"]])


def validate(data):
    groups = data["groups"]
    validate_groups(groups, data["cores"])
    if (type(data["rate"]) is not int or data["rate"] <= 0
            or type(data["warm_ms"]) is not int or type(data["measure_ms"]) is not int
            or data["rate"] * data["measure_ms"] < 1_000_000
            or any(data["rate"] * data[key] % 4000 for key in ("warm_ms", "measure_ms"))):
        raise ValueError("expected whole case cycles and at least 1,000 measured requests")
    for core, _ in groups:
        paced.validate(settings(data, core, CONTROLS[0]), data["cores"])


def resume(path, data):
    if not path.exists():
        return
    saved = json.loads(path.read_text())
    if any(saved[k] != data[k] for k in ("cores", "rate", "warm_ms", "measure_ms", "sha256", "kernel")):
        raise ValueError("checkpoint settings or binaries changed")
    rows = saved["trials"]
    order = list(schedule(data["groups"]))
    if (len(rows) % (len(CELLS) * len(data["groups"])) or
            [(r["round"], r["core"], r["app"]) for r in rows] != order[:len(rows)]):
        raise ValueError("invalid checkpoint rotation")
    data["trials"] = rows
    data["resumed_after"] = [*saved.get("resumed_after", []), len(rows)]


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--rate", type=int, default=200_000)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--checkpoint", type=Path, help="save and resume complete rounds at this path")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    groups = args.group or [("14", "8-13"), ("6", "0-5")]
    data = dict(**environment(), groups=groups, cores=topology(groups), rate=args.rate,
                warm_ms=args.warm_ms, measure_ms=args.measure_ms, sha256=executables(COMMANDS), trials=[])
    validate(data)
    cases = workload()
    if args.checkpoint:
        if args.checkpoint.resolve() == args.out.resolve():
            parser.error("use a separate checkpoint path")
        resume(args.checkpoint, data)
    for number, core, name in list(schedule(groups))[len(data["trials"]):]:
        opts = SimpleNamespace(**settings(data, core, name))
        load = os.getloadavg()[0]
        sample = paced.trial(COMMANDS["Akashi"], name, args.rate, opts, cases,
                             window=CELLS[name][1], server_cpu=True)
        data["trials"].append(dict(round=number, core=core, app=name, rate=args.rate,
                                   clients=opts.clients, load1=load, **sample))
        print(number, core, name, sample["p999_us"], sample["past_end"], flush=True)
        if args.checkpoint and len(data["trials"]) % (len(CELLS) * len(groups)) == 0:
            if executables(COMMANDS) != data["sha256"]:
                raise ValueError("executable changed during trial rotation")
            temp = args.checkpoint.with_name(args.checkpoint.name + ".tmp")
            temp.write_text(json.dumps(data))
            temp.replace(args.checkpoint)
    if executables(COMMANDS) != data["sha256"]:
        raise ValueError("executable changed during trial rotation")
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
