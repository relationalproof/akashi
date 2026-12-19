"""Repeat 400k POSTs/s one CPU group at a time with two socket credit limits."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

import paced
from paced_report import tail_shares
from pipeline import hashes
from placement import topology
from posts import check, workload
from run import ROOT, server
from saturation_report import full_rate
from sustained import APPS, CLIENTS, SCREEN, STRESS, WARM, replay, settings
from windows_report import audit_window, cpu

COMMANDS = {"Akashi": APPS["Akashi"]}


def schedule(groups):
    for number, order in enumerate(((8, 16), (16, 8)), 1):
        for core, _ in groups if number == 1 else groups[::-1]:
            for depth in order if core == groups[0][0] else order[::-1]:
                yield number, core, depth


def counters(pid):
    path = Path(f"/proc/{pid}")
    if len(list((path / "task").iterdir())) != 1:
        raise ValueError("expected a single server thread")
    run, wait, slices = map(int, (path / "schedstat").read_text().split())
    return dict(cpu_ns=run, wait_ns=wait, slices=slices)


def measure(data, number, core, depth):
    args = SimpleNamespace(**settings(data, core, STRESS, SCREEN))
    cases = workload()
    with server(["taskset", "-c", core, *COMMANDS["Akashi"]], with_pid=True) as (port, pid):
        check(port, "Akashi", cases)
        load1 = os.getloadavg()[0]
        before = counters(pid)
        row = paced.load(port, "Akashi", STRESS, args, cases, window=depth, drain_timeout=60)
        delta = {k: v - before[k] for k, v in counters(pid).items()}
    return dict(app="Akashi", round=number, core=core, rate=STRESS, clients=CLIENTS, load1=load1, **delta, **row)


def render(data, diagnostic):
    replay(data)
    if (any(diagnostic[k] != data[k] for k in ("groups", "cores", "warm_ms", "clients", "kernel"))
            or diagnostic["measure_ms"] != SCREEN or diagnostic["rate"] != STRESS
            or diagnostic["sha256"] != {k: data["sha256"][k] for k in ("Akashi", "Rust")}):
        raise ValueError("mismatched pressure settings or builds")
    rows = diagnostic["trials"]
    if [(r["round"], r["core"], r["window"]) for r in rows] != list(schedule(data["groups"])):
        raise ValueError("unexpected depth order")
    lines = ["| Round | CPU | Depth | Full/s | p99.9 ms | Release p99.9 ms | CPU ns/req | Runnable wait ms | Pending | Credit wait in tail |",
             "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        if (r["app"] != "Akashi" or type(r["wait_ns"]) is not int or r["wait_ns"] < 0
                or type(r["slices"]) is not int or r["slices"] <= 0):
            raise ValueError("invalid single-worker scheduler counters")
        audit_window(r, settings(data, r["core"], STRESS, SCREEN), STRESS, r["window"])
        _, shares = tail_shares([r])
        lines.append(f'| {r["round"]} | {r["core"]} | {r["window"]} | {full_rate(r):,.0f} | '
                     f'{r["p999_us"]/1000:,.2f} | {r["release_p999_us"]/1000:,.2f} | {cpu(r):,.0f} | '
                     f'{r["wait_ns"]/1e6:,.1f} | {r["past_end"]/r["count"]:.2%} | {shares[1]:.2%} |')
    return "\n".join(lines)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    replay(data)
    probe = {k: data[k] for k in ("groups", "cores", "warm_ms", "clients", "kernel")}
    probe.update(rate=STRESS, measure_ms=SCREEN, sha256=hashes(COMMANDS), trials=[])
    if (probe["cores"] != topology(data["groups"]) or os.uname().release != data["kernel"]
            or any(v != data["sha256"][k] for k, v in probe["sha256"].items())):
        raise ValueError("use the same host settings and matching binaries")
    for step in schedule(data["groups"]):
        row = measure(data, *step)
        print(*step, row["p999_us"], row["wait_ns"], flush=True)
        probe["trials"].append(row)
    if hashes(COMMANDS) != probe["sha256"]:
        raise ValueError("benchmark builds changed")
    print(render(data, probe))
    args.out.write_text(json.dumps(probe, indent=2) + "\n")


if __name__ == "__main__":
    main()
