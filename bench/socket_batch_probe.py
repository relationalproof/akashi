"""Audit read histograms and positive write counts outside the timed runs."""
import argparse
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace

from cost_report import check_hashes
from fragments import git
from pipeline import hashes, receive, request
from placement import topology
from posts import workload
from run import ROOT
from socket_batch import DEPTHS, expected_bytes, schedule, validate
from socket_batch_build import BUDGETS, commands
from sustained import CLIENTS, STRESS, settings
from windows_probe import count_exchange, count_window, response_sizes

FIXED = (7, *DEPTHS)
REPEATS = 128
WARM_MS = 300
MEASURE_MS = 1000
LARGE = 2


def fixed_schedule(groups):
    for i, (core, _) in enumerate(groups):
        for depth in FIXED:
            for name in tuple(BUDGETS)[::1 if not i else -1]:
                yield core, depth, name


def fixed(binary, core, name, depth):
    case = workload()[LARGE]

    def exchange(port):
        batch = request(port, case) * depth
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock, sock.makefile("rb") as source:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for _ in range(REPEATS):
                sock.sendall(batch)
                for _ in range(depth):
                    receive(source, case)
        return REPEATS * depth

    return dict(depth=depth, **count_exchange(binary, core, name, exchange))


def audit_counts(row, sizes, burst):
    reads, writes, port, depth = (row[k] for k in ("reads", "writes", "port", "depth"))
    if any(type(row[k]) is not int or row[k] <= 0 for k in
           ("clients", "count", "port", "writes", "incoming", "outgoing")) or port > 65535:
        raise ValueError("invalid socket totals")
    if burst:
        n, clients = REPEATS * depth, 1
        incoming = n * len(request(port, workload()[LARGE]))
        outgoing = n * sizes[LARGE]
    else:
        n, clients = STRESS * (WARM_MS + MEASURE_MS) // 1000, CLIENTS
        incoming = expected_bytes(port, n)
        outgoing = n // len(sizes) * sum(sizes)
    if (row["count"] != n or row["clients"] != clients or row["incoming"] != incoming
            or row["outgoing"] != outgoing or len(reads) != max(DEPTHS)+1
            or any(type(x) is not int or x < 0 for x in reads) or any(reads[depth+1:])
            or sum(i*v for i, v in enumerate(reads)) != n
            or not sum(reads) <= incoming <= sum(reads) * BUDGETS[row["app"]]
            or not sum(reads[1:]) <= writes <= outgoing):
        raise ValueError("inconsistent calls, bytes or histogram")


def audit(timing, data):
    validate(timing)
    check_hashes(data, (*BUDGETS, "Rust"))
    sizes = data["response_sizes"]
    if (data["sha256"]["Rust"] != timing["sha256"]["Rust"]
            or any(data["sha256"][k] in timing["sha256"].values() for k in BUDGETS)
            or data["groups"] != timing["groups"] or data["repeats"] != REPEATS
            or data["warm_ms"] != WARM_MS or data["measure_ms"] != MEASURE_MS
            or data["clients"] != CLIENTS or data["rate"] != STRESS
            or len(sizes) != len(workload()) or any(type(x) is not int or x <= 0 for x in sizes)):
        raise ValueError("mismatched probe settings or binaries")
    if ([(r["core"], r["depth"], r["app"]) for r in data["fixed"]] != list(fixed_schedule(data["groups"]))
            or [(r["round"], r["core"], r["depth"], r["app"]) for r in data["sliding"]]
            != list(schedule(data["groups"]))):
        raise ValueError("unexpected probe order")
    for key in ("fixed", "sliding"):
        for row in data[key]:
            audit_counts(row, sizes, key == "fixed")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    validate(timing)
    groups = timing["groups"]
    if (topology(groups) != timing["cores"] or os.uname().release != timing["kernel"]
            or hashes(commands(args.bin.resolve())) != timing["sha256"]):
        raise ValueError("use the same builds and host topology")
    apps = commands(args.bin.resolve(), counted=True)
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, repeats=REPEATS, sha256=hashes(apps),
                warm_ms=WARM_MS, measure_ms=MEASURE_MS, clients=CLIENTS, rate=STRESS,
                response_sizes=response_sizes(), fixed=[], sliding=[])
    for core, depth, name in fixed_schedule(groups):
        row = fixed(apps[name][0], core, name, depth)
        audit_counts(row, data["response_sizes"], True)
        data["fixed"].append(row)
        print("fixed", core, depth, name, sum(row["reads"]), row["writes"], flush=True)
    for number, core, depth, name in schedule(groups):
        opts = SimpleNamespace(**settings(dict(timing, warm_ms=WARM_MS), core, STRESS, MEASURE_MS))
        row = count_window(apps[name][0], core, name, STRESS, opts, depth)
        row.update(round=number, depth=depth)
        audit_counts(row, data["response_sizes"], False)
        data["sliding"].append(row)
        print("sliding", number, core, depth, name, sum(row["reads"]), row["writes"], flush=True)
    if hashes(apps) != data["sha256"]:
        raise ValueError("probe binaries changed")
    audit(timing, data)
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
