"""Check whether the Axum server's TCP_NODELAY setting changes mixed POST results."""
import argparse
import json
import os
from pathlib import Path

from drivers import DRIVERS, SHARE, measure, validate, validate_rows
from fragments import git
from paired import rotation
from pipeline import SERVERS, hashes
from placement import topology
from run import ROOT

APPS = {name: SERVERS[name] for name in ("Akashi", "Axum", "Axum-ND")}


def schedule(groups):
    orders = dict(zip(DRIVERS, rotation(tuple(APPS))))
    for i, (core, _) in enumerate(groups):
        for driver in DRIVERS if i == 0 else DRIVERS[::-1]:
            for name in orders[driver] if i == 0 else orders[driver][::-1]:
                yield "comparison", i+1, core, SHARE, name, driver


def audit(main, data, partial=False):
    validate(main)
    if (any(data[k] != main[k] for k in ("groups", "cores", "kernel", "duration_ms", "warm_ms", "clients", "depth"))
            or data["commands"] != APPS
            or data["sha256"] != {k: main["sha256"]["Axum" if k == "Axum-ND" else k] for k in (*APPS, "Rust")}):
        raise ValueError("control placement or builds differ")
    validate_rows(data["groups"], data["trials"], list(schedule(data["groups"])), partial)


def run(main, out):
    groups = main["groups"]
    data = dict(groups=groups, cores=topology(groups), kernel=os.uname().release, commands=APPS,
                sha256=hashes(APPS), revision=git("rev-parse", "HEAD"), trials=[],
                **{k: main[k] for k in ("duration_ms", "warm_ms", "clients", "depth")})
    if out.exists():
        saved = json.loads(out.read_text())
        if any(saved[k] != v for k, v in data.items() if k not in ("revision", "trials")):
            raise ValueError("changed control settings")
        data = saved
    audit(main, data, partial=True)
    for step in list(schedule(groups))[len(data["trials"]):]:
        row = measure(groups, step, APPS)
        data["trials"].append(row)
        audit(main, data, partial=True)
        if hashes(APPS) != data["sha256"]:
            raise ValueError("control binaries changed")
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2)+"\n")
        tmp.replace(out)
        print(len(data["trials"]), *step, row["count"], flush=True)
    audit(main, data)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("main", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(json.loads(args.main.read_text()), args.out)
