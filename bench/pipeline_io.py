"""Reconcile server socket calls with the bytes in fixed, untimed HTTP batches."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import tempfile

from pipeline import DEPTHS, FLUSH, SERVERS, eligible, hashes, receive, request
from posts import workload
from run import ROOT

READ = ("read", "readv", "recvfrom", "recvmsg")
WRITE = ("write", "writev", "sendto", "sendmsg")
COUNT = 128


def decode(lines, port, remote, sent, received):
    # With -ff each thread has its own trace file. Only this accepted socket
    # counts. Check byte totals to catch omissions or unrecognized operations.
    peer = f"<TCP:[127.0.0.1:{port}->127.0.0.1:{remote}]>"
    calls = Counter()
    inbound = outbound = retries = 0
    for line in lines:
        if peer not in line:
            continue
        match = re.match(r"^(\w+)\(\d+<TCP:.*\)\s+= (-?\d+)", line)
        if not match or match[1] not in READ + WRITE:
            raise ValueError("unexpected socket record")
        name, n = match[1], int(match[2])
        if n < 0:
            if "EAGAIN" not in line and "EINTR" not in line:
                raise ValueError("socket error in trace")
            retries += 1
        elif n > 0:
            calls[name] += 1
            if name in READ:
                inbound += n
            else:
                outbound += n
    if (inbound, outbound) != (sent, received) or min(inbound, outbound) <= 0:
        raise ValueError(("incomplete socket trace", inbound, outbound, sent, received))
    return dict(calls=dict(calls), retries=retries, read_bytes=inbound, written_bytes=outbound)


def exercise(port, depth):
    cases = workload()
    sent = received = 0
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock, sock.makefile("rb") as source:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        remote = sock.getsockname()[1]
        for index in range(0, COUNT, depth):
            batch = [cases[(index+j) % len(cases)] for j in range(depth)]
            wire = b"".join(request(port, case) for case in batch)
            sock.sendall(wire)
            sent += len(wire)
            for case in batch:
                received += receive(source, case)
    return remote, sent, received


def trace_server(command, strace, exercise_server, *, delay_poll=False):
    with tempfile.TemporaryDirectory() as folder:
        prefix = Path(folder) / "socket"
        # For untimed ordering checks only. Give both local peers time to
        # queue their data before the worker enters the next epoll_wait.
        extra = ["-e", "inject=epoll_wait:delay_enter=10ms"] if delay_poll else []
        calls = READ + WRITE + (("epoll_wait",) if delay_poll else ())
        cmd = [strace, "--kill-on-exit", "-qq", "-ff", "-s", "64" if delay_poll else "0", "-yy", "-o", prefix,
               "-e", "trace="+",".join(calls), *extra, *command]
        with subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.PIPE) as proc:
            try:
                if not select.select([proc.stdout], [], [], 15)[0]:
                    raise TimeoutError("traced server did not start")
                port = int(proc.stdout.readline())
                peers = exercise_server(port)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=5)
        lines = [line for path in Path(folder).glob("socket.*") for line in path.read_text().splitlines()
                 if "<TCP:" in line or (delay_poll and line.startswith("epoll_wait("))]
        return port, peers, lines


def trace(command, depths, strace):
    port, peers, lines = trace_server(command, strace, lambda p: {d: exercise(p, d) for d in depths})
    return {str(d): decode(lines, port, *peer) for d, peer in peers.items()}


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strace", default="strace")
    parser.add_argument("--trials", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    trials = json.loads(args.trials.read_text())
    servers = FLUSH if trials["options"].get("flush") else SERVERS
    if hashes(servers) != trials["sha256"]:
        raise ValueError("timed executables changed")
    version = subprocess.check_output([args.strace, "-V"], text=True).splitlines()[0]
    rows = {}
    for name, command in servers.items():
        depths = [d for d in DEPTHS if name in eligible(trials["probes"], d)]
        rows[name] = trace(command, depths, args.strace)
        print(name, rows[name], flush=True)
    if hashes(servers) != trials["sha256"]:
        raise ValueError("traced executables changed")
    data = dict(strace=version, sha256=trials["sha256"], requests=COUNT, servers=rows)
    args.out.write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
