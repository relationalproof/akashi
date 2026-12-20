"""Pair unmodified Akashi and Ohkami on single outstanding POSTs per socket."""
import argparse
import json
import os
from pathlib import Path

from cost_report import check_hashes
from drivers import APPS, CLIENTS, ORDERS, WARM_MS, measure, validate_rows
from pipeline import hashes
from placement import topology, validate_groups
from posts import environment
from run import ROOT

SERVERS = {name: APPS[name] for name in ("Akashi", "Ohkami")}
MS = 2000
GROUPS = [["14", "8-13"], ["6", "0-5"]]


def schedule(groups):
    for i, order in enumerate(ORDERS):
        for j, (core, _) in enumerate(groups):
            for driver in order if not j else order[::-1]:
                for app in SERVERS if (i+j) % 2 == 0 else reversed(SERVERS):
                    yield "comparison", i+1, core, 0, app, driver


def snapshot(pid):
    # Both HTTP loops run on the main thread. Ohkami also parks a
    # signal thread, which is included only in the process CPU clock.
    _, wait, slices = map(int, Path(f"/proc/{pid}/schedstat").read_text().split())
    return dict(wait_ns=wait, slices=slices)


def validate(data, partial=False):
    groups = data["groups"]
    validate_groups(groups, data["cores"])
    check_hashes(data, (*SERVERS, "Rust"))
    if (len(groups) != 2 or data["clients"] != CLIENTS or data["warm_ms"] != WARM_MS
            or data["duration_ms"] != MS):
        raise ValueError("unexpected paired study settings")
    rows = data["trials"]
    validate_rows(groups, rows, list(schedule(groups)), partial, ms=MS)
    for r in rows:
        if (type(r["wait_ns"]) is not int or r["wait_ns"] < 0
                or type(r["slices"]) is not int or r["slices"] < 1):
            raise ValueError("invalid scheduling counters")


def run(out, groups):
    info = dict(**environment(), groups=groups, cores=topology(groups), sha256=hashes(SERVERS),
                clients=CLIENTS, warm_ms=WARM_MS, duration_ms=MS)
    data = json.loads(out.read_text()) if out.exists() else dict(**info, trials=[])
    if any(data[k] != v for k, v in info.items() if k != "revision"):
        raise ValueError("settings or binaries changed")
    validate(data, partial=True)
    for step in list(schedule(groups))[len(data["trials"]):]:
        row = measure(groups, step, SERVERS, ms=MS, snapshot=snapshot)
        data["trials"].append(row)
        validate(data, partial=True)
        if hashes(SERVERS) != data["sha256"]:
            raise ValueError("benchmark binaries changed")
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2)+"\n")
        tmp.replace(out)
        print(len(data["trials"]), *step, row["count"], row["single"]["p99_ns"], flush=True)
    validate(data)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.out, args.group or GROUPS)
