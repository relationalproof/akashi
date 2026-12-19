"""Observe a pair of readers in the same epoll batch, independently of timing."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import socket
import subprocess

from fairness_build import CANDIDATES
from pipeline import hashes, receive, request
from pipeline_io import decode, trace, trace_server
from posts import workload
from read_budget import commands
from run import ROOT


def exercise(port):
    cases = workload()
    with ExitStack() as stack:
        peers, totals = {}, {}
        for key in "AB":
            sock = stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=5))
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            peers[key] = sock, stack.enter_context(sock.makefile("rb"))
            totals[key] = [sock.getsockname()[1], 0, 0]
        for first, depth in (("AB", 1), ("A", 16), ("AB", 1), ("AB", 1), ("B", 16), ("BA", 1), ("AB", 16), ("AB", 1)):
            batch = (cases * 4)[:depth]
            wire = b"".join(request(port, case) for case in batch)
            for key in first:
                peers[key][0].sendall(wire)
                totals[key][1] += len(wire)
            for key in first:
                totals[key][2] += sum(receive(peers[key][1], case) for case in batch)
        return totals


def parse(port, totals, lines):
    # Associate descriptors with client endpoints before reading epoll arrays.
    keys = {}
    for key, (remote, sent, received) in totals.items():
        decode(lines, port, remote, sent, received)
        peer = f"<TCP:[127.0.0.1:{port}->127.0.0.1:{remote}]>"
        for line in lines:
            if peer in line and line.startswith("read("):
                keys[int(line.split("(")[1].split("<")[0])] = key
    rows = []
    for line in lines:
        if line.startswith("epoll_wait("):
            fds = [int(n, 16) for n in re.findall(r"data=(0x[0-9a-f]+)", line)]
            ready = "".join(keys[fd] for fd in fds if fd in keys)
            rows.append(dict(ready=ready, served="", sizes=[]))
        elif line.startswith("read("):
            match = re.match(r"read\((\d+)<TCP:.*\)\s+= (\d+)", line)
            if not match:
                raise ValueError("unexpected read")
            if int(match[2]):
                rows[-1]["served"] += keys[int(match[1])]
                rows[-1]["sizes"].append(int(match[2]))
    return [r for r in rows if r["served"]]


def verify(name, rows):
    previous = {"A": 0, "B": 0}
    deferred = set()
    for row in rows:
        ready = row["ready"]
        if not ready or len(set(ready)) != len(ready) or not set(ready) <= set(previous):
            raise ValueError("invalid ready set")
        order = "".join(sorted(ready, key=lambda key: previous[key] >= 4096))
        if order != ready:
            deferred.add(ready[0])
        if row["served"] != (order if name == "priority" else ready):
            raise ValueError("unexpected service order")
        for key, size in zip(row["served"], row["sizes"], strict=True):
            if not 0 < size <= (2048 if name == "cap" else 8192):
                raise ValueError("invalid read size")
            previous[key] = size
    if name != "cap" and deferred != {"A", "B"}:
        raise ValueError("missing opportunity to defer each reader")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--strace", default="strace")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    servers = commands(args.bin, ("stock", *CANDIDATES))
    data = dict(sha256=hashes(servers), servers={},
                strace=subprocess.check_output([args.strace, "-V"], text=True).splitlines()[0])
    for name, command in servers.items():
        rows = parse(*trace_server(command, args.strace, exercise, delay_poll=True))
        verify(name, rows)
        calls = trace(command, [1, 32], args.strace)
        data["servers"][name] = dict(order=rows, calls=calls)
        print(name, calls["32"])
    if hashes(servers) != data["sha256"]:
        raise ValueError("traced binaries changed")
    args.out.write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
