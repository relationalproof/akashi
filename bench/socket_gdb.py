"""GDB Python helper for socket_events.py on Linux x86-64."""
from collections import Counter
import json
from pathlib import Path
import socket
import subprocess

import gdb


def run(command):
    return gdb.execute(command, to_string=True)


class Allocation(gdb.Breakpoint):
    def __init__(self, name, operation, register):
        super().__init__(f"*'{name}'", internal=True)
        self.operation = operation
        self.register = register

    def stop(self):
        size = int(gdb.parse_and_eval(self.register))
        heap[self.operation, size] += 1
        return False


def breakpoints(app):
    if app == "Akashi":
        Allocation("heap::alloc::impl-Allocator-for-Heap::allocate", "alloc", "$rsi")
        Allocation("heap::alloc::impl-Heaps::reallocate", "resize", "$rcx")
    else:
        symbols = subprocess.check_output(["nm", gdb.current_progspace().filename], text=True)
        for suffix, kind, register in [("alloc", "alloc", "$rdi"), ("alloc_zeroed", "zero", "$rdi"),
                                       ("realloc", "resize", "$rcx")]:
            name, = [line.split()[-1] for line in symbols.splitlines() if line.endswith("___rust_" + suffix)]
            Allocation(name, kind, register)


def received(sock, buf, case):
    try:
        block = sock.recv(8192, socket.MSG_DONTWAIT)
    except BlockingIOError:
        return False
    if not block:
        raise ValueError("peer closed")
    buf.extend(block)
    head, sep, body = bytes(buf).partition(b"\r\n\r\n")
    if not sep:
        return False
    status = int(head.split()[1])
    length, = [int(line.split(b":", 1)[1]) for line in head.lower().split(b"\r\n")
               if line.startswith(b"content-length:")]
    if len(body) < length:
        return False
    if length != len(body) or status != case["Status"] or body != case["Body"].encode():
        raise ValueError(("wrong response", buf))
    return True


def burst(sockets, case):
    payload = case["JSON"].encode()
    wire = (f'POST {case["Path"]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
            f'Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n\r\n').encode() + payload
    pending = {s: bytearray() for s in sockets}
    # The server is stopped just before entering epoll. Queue one request
    # on every connection, then count through the next idle poll boundary.
    for sock in sockets:
        sock.sendall(wire)
    calls = Counter()
    heap.clear()
    while pending:
        run("continue")
        # Linux x86-64 sets rax to -ENOSYS on a syscall-entry stop.
        if int(gdb.parse_and_eval("$rax")) != -38:
            continue
        nr = int(gdb.parse_and_eval("$orig_rax"))
        name = SYSCALLS.get(nr, str(nr))
        calls[name] += 1
        if name in POLLS:
            for sock in list(pending):
                if received(sock, pending[sock], case):
                    del pending[sock]
    return dict(body_bytes=len(payload), calls=dict(calls),
                heap=[[op, size, count] for (op, size), count in sorted(heap.items())])


SYSCALLS = {0: "read", 1: "write", 16: "ioctl", 43: "accept", 54: "setsockopt", 72: "fcntl",
            288: "accept4", 19: "readv", 20: "writev", 44: "sendto", 45: "recvfrom",
            46: "sendmsg", 47: "recvmsg", 202: "futex", 228: "clock_gettime", 232: "epoll_wait",
            233: "epoll_ctl", 281: "epoll_pwait", 441: "epoll_pwait2"}
POLLS = ("epoll_wait", "epoll_pwait", "epoll_pwait2")
heap = Counter()
cfg = json.loads(Path("config").read_text())
run("set confirm off")
run("starti json > port")
run("catch syscall " + " ".join(POLLS))
run("continue")
if int(gdb.parse_and_eval("$rax")) != -38 or SYSCALLS[int(gdb.parse_and_eval("$orig_rax"))] not in POLLS:
    raise ValueError("expected poll entry")
port = int(Path("port").read_text().splitlines()[0])
sockets = []
while len(sockets) < cfg["clients"]:
    batch = [socket.create_connection(("127.0.0.1", port), timeout=5)
             for _ in range(min(64, cfg["clients"] - len(sockets)))]
    for sock in batch:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setblocking(False)
    if not cfg.get("cold"):
        for case in cfg["cases"]:
            burst(batch, case)
    sockets.extend(batch)
run("delete breakpoints")
run("catch syscall")
breakpoints(cfg["app"])
events = [burst(sockets, case) for _ in range(cfg["repeats"]) for case in cfg["cases"]]
Path("events").write_text(json.dumps(events))
