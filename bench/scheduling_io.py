"""Exercise both sides of the ready-count and previous-read thresholds."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import string
import subprocess

from fairness_build import ADAPTIVE
from fairness_io import parse
from pipeline import hashes, receive, request
from pipeline_io import trace_server
from posts import workload
from read_budget import commands
from run import ROOT

KEYS = string.ascii_uppercase + string.ascii_lowercase + string.digits + "-_"
WIDTHS = (2, 32, 33, 64, 32)
# B falls just below the threshold. A and C are tied for last.
SIZES = {"A": 4096, "B": 4095, "C": 4096}


def padded(port, case, size):
    # Keep the decoded object constant and pad only trailing JSON whitespace.
    # A body near 4 KiB also needs a four-digit Content-Length.
    probe = dict(case, JSON=case["JSON"] + " " * size)
    padding = size * 2 - len(request(port, probe))
    wire = request(port, dict(case, JSON=case["JSON"] + " " * padding))
    if len(wire) != size:
        raise ValueError("unexpected HTTP request length")
    return wire


def exercise(port):
    case = workload()[0]
    small = request(port, case)
    large = {key: padded(port, case, size) for key, size in SIZES.items()}
    with ExitStack() as stack:
        peers, totals = {}, {}
        for key in KEYS:
            sock = stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=10))
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            peers[key] = sock, stack.enter_context(sock.makefile("rb"))
            totals[key] = [sock.getsockname()[1], 0, 0]

        def exchange(keys, wires):
            for key in keys:
                wire = wires.get(key, small)
                peers[key][0].sendall(wire)
                totals[key][1] += len(wire)
            for key in keys:
                totals[key][2] += receive(peers[key][1], case)

        exchange(KEYS, {})  # finish all accepts before exercising readiness
        for width in WIDTHS:
            keys = KEYS[:width]
            exchange(keys[:3], large)
            exchange(keys, {})
            exchange(keys, {})  # large-reader history must now be clear
    return totals


def verify(name, rows):
    if name not in ("stock", *ADAPTIVE) or len(rows) != len(WIDTHS)*3:
        raise ValueError("incomplete policy trace")
    for i, width in enumerate(WIDTHS):
        probe, active, cleared = rows[3*i:3*i+3]
        keys = KEYS[:width]
        for row, expected in ((probe, keys[:3]), (active, keys), (cleared, keys)):
            if sorted(row["ready"]) != sorted(expected):
                raise ValueError("expected one complete ready batch")
            order = row["ready"]
            if row is active:
                preferred = "".join(sorted(order, key=lambda k: SIZES.get(k, 0) >= 4096))
                if order == preferred:
                    raise ValueError("no opportunity to defer")
                if name == "priority" or (name == "adaptive" and width <= 32):
                    order = preferred
            if row["served"] != order:
                raise ValueError("unexpected read order")
            for key, size in zip(order, row["sizes"], strict=True):
                valid = size == SIZES[key] if row is probe else 0 < size < 4095
                if not valid:
                    raise ValueError("unexpected read length")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--strace", default="strace")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    servers = commands(args.bin, ("stock", *ADAPTIVE))
    data = dict(sha256=hashes(servers), servers={},
                strace=subprocess.check_output([args.strace, "-V"], text=True).splitlines()[0])
    for name, command in servers.items():
        rows = parse(*trace_server(command, args.strace, exercise, delay_poll=True))
        # All 64 setup responses complete before the first size probe.
        rows = rows[-3*len(WIDTHS):]
        verify(name, rows)
        data["servers"][name] = rows
        print(name, [len(r["ready"]) for r in rows if r["ready"] != r["served"]])
    if hashes(servers) != data["sha256"]:
        raise ValueError("traced binaries changed")
    args.out.write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
