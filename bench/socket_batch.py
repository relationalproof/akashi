"""Compare 8 and 9 KiB socket reads at three sliding HTTP pipeline depths."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from cost_report import check_hashes
from fragments import git
import paced
from paired import rotation
from pipeline import hashes, request
from placement import topology, validate_groups
from posts import check, workload
from run import ROOT, server
from socket_batch_build import BUDGETS, commands
from sustained import CLIENTS, SCREEN, STRESS, WARM, settings
from sustained_pressure import counters
from windows_report import audit_window

DEPTHS = (8, 16, 32)


def schedule(groups):
    # Reverse each depth rotation on the second CPU. The two builds stay
    # adjacent and swap order between placements and across rounds.
    for i, depths in enumerate(rotation(DEPTHS)):
        for j, (core, _) in enumerate(groups):
            for k, depth in enumerate(depths if not j else depths[::-1]):
                names = tuple(BUDGETS)
                for name in names if (i+j+k) % 2 == 0 else names[::-1]:
                    yield i+1, core, depth, name


def expected_bytes(port, count):
    cases = workload()
    if not 1 <= port <= 65535 or count % len(cases):
        raise ValueError("invalid port or incomplete case cycle")
    return count // len(cases) * sum(len(request(port, c)) for c in cases)


def validate(data, partial=False):
    validate_groups(data["groups"], data["cores"])
    check_hashes(data, (*BUDGETS, "Rust"))
    if (data["budgets"] != BUDGETS or data["clients"] != CLIENTS or data["rate"] != STRESS
            or data["warm_ms"] != WARM or data["measure_ms"] != SCREEN):
        raise ValueError("unexpected socket batch settings")
    rows = data["trials"]
    plan = list(schedule(data["groups"]))
    keys = [(r["round"], r["core"], r["window"], r["app"]) for r in rows]
    if keys != (plan[:len(rows)] if partial else plan):
        raise ValueError("missing or reordered socket timing")
    for row in rows:
        audit_window(row, settings(data, row["core"], STRESS, SCREEN), STRESS, row["window"])
        count = row["count"] + row["warm_count"]
        if (any(type(row[k]) is not int for k in ("wait_ns", "slices", "syscr", "rchar", "port"))
                or row["wait_ns"] < 0 or row["slices"] < 1
                or row["rchar"] != expected_bytes(row["port"], count)
                or row["syscr"] * BUDGETS[row["app"]] < row["rchar"]):
            raise ValueError("invalid scheduler counters or read totals")


def snapshot(pid):
    io = Path(f"/proc/{pid}/io").read_text().splitlines()
    reads = {k: int(v) for k, v in (line.split(":") for line in io) if k in ("syscr", "rchar")}
    return dict(**counters(pid), **reads)


def measure(data, step, command):
    number, core, depth, name = step
    args = SimpleNamespace(**settings(data, core, STRESS, SCREEN))
    cases = workload()
    with server(["taskset", "-c", core, *command], with_pid=True) as (port, pid):
        check(port, name, cases)
        load1 = os.getloadavg()[0]
        before = snapshot(pid)
        row = paced.load(port, name, STRESS, args, cases, window=depth, drain_timeout=60)
        delta = {k: v - before[k] for k, v in snapshot(pid).items()}
    return dict(app=name, round=number, core=core, port=port, rate=STRESS,
                clients=CLIENTS, load1=load1, **delta, **row)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    apps = commands(args.bin.resolve())
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, cores=topology(groups),
                kernel=os.uname().release, sha256=hashes(apps), clients=CLIENTS, rate=STRESS,
                warm_ms=WARM, measure_ms=SCREEN, budgets=BUDGETS, trials=[])
    if args.out.exists():
        saved = json.loads(args.out.read_text())
        if any(saved[k] != v for k, v in data.items() if k not in ("revision", "trials")):
            parser.error("output has incompatible settings or builds")
        data = saved
    validate(data, partial=True)
    for step in list(schedule(groups))[len(data["trials"]):]:
        row = measure(data, step, apps[step[-1]])
        data["trials"].append(row)
        validate(data, partial=True)
        if hashes(apps) != data["sha256"]:
            raise ValueError("changed timing binary")
        tmp = args.out.with_name(args.out.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(args.out)
        print(len(data["trials"]), *step, row["syscr"], row["cpu_ns"], row["wait_ns"], row["p999_us"], flush=True)
    validate(data)


if __name__ == "__main__":
    main()
