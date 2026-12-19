"""Measure fresh socket setup, burst syscalls and private buffer retention."""
import argparse
from contextlib import ExitStack
from http.client import HTTPResponse
import itertools
import json
import os
from pathlib import Path
import socket
import time

from costs import stats
from pipeline import receive as receive_frame, request
from posts import environment, executables, workload
from run import ROOT, server
from socket_events import probe

BUILDS = ("base", "accept", "shared")


def builds(opts):
    return ("accept", "shared", "borrowed") if opts.get("borrowed") else BUILDS


def schedule(rounds, names=BUILDS):
    if rounds < 1 or rounds % 6:
        raise ValueError("use complete permutations of three builds")
    orders = list(itertools.permutations(names))
    for i in range(rounds):
        for app in orders[i % len(orders)]:
            yield i + 1, app


def rss(proc):
    for line in (proc / "smaps_rollup").read_text().splitlines():
        if line.startswith("Rss:"):
            return int(line.split()[1])
    raise ValueError("missing RSS")


def drained(proc, port, clients):
    # No response exists for an incomplete request. Wait for delivery to
    # userspace on every established socket before measuring retained buffers.
    deadline = time.monotonic() + 5
    while True:
        rows = [line.split() for line in (proc / "net/tcp").read_text().splitlines()[1:]]
        queued = [int(row[4].split(":")[1], 16) for row in rows
                  if row[1] == f"0100007F:{port:04X}" and row[3] == "01"]
        if len(queued) == clients and not any(queued):
            return
        if time.monotonic() >= deadline:
            raise ValueError("some request bytes remain in the kernel")
        time.sleep(.01)


def receive(peers, case):
    for peer in peers:
        with HTTPResponse(peer) as response:
            response.begin()
            if (response.will_close or response.status != case["Status"]
                    or response.read() != case["Body"].encode()):
                raise ValueError("unexpected HTTP response")


def snapshot(binary, args, *, pipeline_depth=0):
    cases = workload()
    case = cases[2]
    with server(["taskset", "-c", args.cpu, binary, "json"], with_pid=True) as (port, pid), ExitStack() as stack:
        proc = Path(f"/proc/{pid}")
        wire = request(port, case)
        before = stats(pid)[str(pid)][0]
        peers = [stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=5))
                 for _ in range(args.clients)]
        deadline = time.monotonic() + 5
        while sum(p.read_text().count("tfd:") for p in (proc / "fdinfo").iterdir()) != args.clients + 1:
            if time.monotonic() >= deadline:
                raise ValueError("incomplete accept batch")
            time.sleep(.01)
        idle = rss(proc)
        for peer in peers:
            peer.sendall(wire)
        receive(peers, case)
        after = stats(pid)[str(pid)][0]
        complete = rss(proc)
        for peer in peers:
            peer.sendall(wire[:-1])
        drained(proc, port, args.clients)
        partial = rss(proc)
        for peer in peers:
            peer.sendall(wire[-1:])
        receive(peers, case)
        result = dict(idle=idle, complete=complete, partial=partial, resumed=rss(proc),
                      cpu_ns=after-before, responses=2*len(peers))
        if pipeline_depth:
            batch = [cases[i % len(cases)] for i in range(pipeline_depth)]
            wire = b"".join(request(port, item) for item in batch)
            for peer in peers:
                peer.sendall(wire)
            for peer in peers:
                with peer.makefile("rb") as source:
                    for item in batch:
                        receive_frame(source, item)
            result["pipeline"] = rss(proc)
            result["responses"] += pipeline_depth * len(peers)
        return result


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    variant = parser.add_mutually_exclusive_group(required=True)
    variant.add_argument("--base", type=Path)
    variant.add_argument("--borrowed", type=Path)
    parser.add_argument("--accept", type=Path, default=Path("bazel-bin/examples/rason/rason_server"))
    parser.add_argument("--shared", required=True, type=Path)
    parser.add_argument("--clients", type=int, default=1024)
    parser.add_argument("--cpu", default="14")
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if not 1 <= args.clients <= 4000:
        parser.error("use 1 to 4000 clients")
    names = builds(vars(args))
    orders = list(schedule(args.rounds, names))
    binaries = {name: str(vars(args)[name].resolve()) for name in names}
    cmds = {name: [path] for name, path in binaries.items()}
    info = dict(**environment(), sha256=executables(cmds), options=vars(args), trials=[], bursts={})
    if len(set(info["sha256"].values())) != len(names):
        parser.error("expected three different executables")
    for number, app in orders:
        load1 = os.getloadavg()[0]
        row = snapshot(binaries[app], args)
        info["trials"].append(dict(round=number, app=app, load1=load1, **row))
        print(number, app, row, flush=True)
    for app in names:
        info["bursts"][app] = probe("Akashi", binaries[app], 32, 2, cold=True)
    if executables(cmds) != info["sha256"]:
        raise ValueError("server executable changed")
    args.out.write_text(json.dumps(info, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
