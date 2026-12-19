"""Observe read limits on two interleaved persistent connections."""
from contextlib import ExitStack
import re
import socket

from pipeline import request, receive
from pipeline_io import decode, trace_server
from posts import workload

# Both sockets start small. While A is wide, B must still start at 8 KiB.
# Leave B wide while A cools down and then switches back to large batches.
STEPS = (("A", 32), ("B", 1), ("A", 32), ("B", 32), ("A", 1), ("A", 1),
         ("A", 1), ("B", 32), ("A", 32), ("A", 32))
SMALL = 8192


def exercise(port):
    cases = workload()
    with ExitStack() as stack:
        peers = {}
        totals = {}
        for key in ("A", "B"):
            sock = stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=5))
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            peers[key] = sock, stack.enter_context(sock.makefile("rb"))
            totals[key] = [sock.getsockname()[1], 0, 0]
        for key, depth in STEPS:
            sock, source = peers[key]
            batch = [cases[i % len(cases)] for i in range(depth)]
            wire = b"".join(request(port, item) for item in batch)
            sock.sendall(wire)
            totals[key][1] += len(wire)
            totals[key][2] += sum(receive(source, item) for item in batch)
    return totals


def read_sizes(lines, port, remote):
    peer = f"<TCP:[127.0.0.1:{port}->127.0.0.1:{remote}]>"
    sizes = []
    for line in lines:
        if peer not in line or not line.startswith("read("):
            continue
        match = re.search(r", (\d+)\)\s+= (-?\d+)", line)
        if not match:
            raise ValueError("unrecognized socket read")
        if int(match[2]) > 0:
            sizes.append([int(match[1]), int(match[2])])
    return sizes


def validate(peers):
    if set(peers) != {"A", "B"}:
        raise ValueError("missing adaptive socket")
    for key, trace in peers.items():
        sizes = trace["reads"]
        if (len(sizes) != trace["calls"].get("read")
                or sum(n for _, n in sizes) != trace["read_bytes"]):
            raise ValueError("incomplete adaptive read trace")
        # A full small read in either of the last two calls keeps the
        # window open. Use the observed byte counts even if TCP split a batch.
        changes = []
        for i, (limit, n) in enumerate(sizes):
            wide = any(amount >= SMALL for _, amount in sizes[max(0, i-2):i])
            if limit != (2 * SMALL if wide else SMALL) or not 0 < n <= limit:
                raise ValueError("incorrect per-connection read budget")
            if not changes or changes[-1] != limit:
                changes.append(limit)
        if changes != ([SMALL, 2*SMALL] * (2 if key == "A" else 1)):
            raise ValueError("did not exercise expected transitions")


def observe(command, strace):
    port, totals, lines = trace_server(command, strace, exercise)
    peers = {}
    for key, (remote, sent, received) in totals.items():
        peers[key] = decode(lines, port, remote, sent, received)
        peers[key]["reads"] = read_sizes(lines, port, remote)
    validate(peers)
    return peers
