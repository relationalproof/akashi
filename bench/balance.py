"""Attribute requests to live worker epoll sets before starting scheduled traffic."""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

from costs import stats
from cross import RUST
from paced import check_affinity, cpu_list, validate
from paced_workers import wait_for_workers
from placement import topology
from posts import check, environment, executables, workload
from run import ROOT, server

BUILDS = ("default", "least")
WORKERS = 4


def schedule(rounds, rates):
    if rounds <= 0 or rounds % 4 or len(rates) != 2 or not 0 < rates[0] < rates[1]:
        raise ValueError("expected complete four-round cycles and two increasing rates")
    for i in range(rounds):
        for rate in (rates if i % 4 < 2 else rates[::-1]):
            for name in (BUILDS if i % 2 == 0 else BUILDS[::-1]):
                yield i + 1, rate, name


def match(ports, tcp, pollers, port):
    if len(set(ports)) != len(ports) or len(pollers) != WORKERS:
        raise ValueError("invalid sockets or pollers")
    # Join accepted TCP sockets to each poller's target inodes. Ignore listeners
    # and the separate HTTP preflight. Keep no port or inode numbers in results.
    local = f"0100007F:{port:04X}"
    by_inode = {}
    for line in tcp.splitlines()[1:]:
        fields = line.split()
        if fields[1] == local and fields[3] == "01" and fields[9] != "0":
            by_inode[int(fields[9])] = int(fields[2].split(":")[1], 16)
    owners = {}
    for index, entries in enumerate(pollers):
        for inode in re.findall(r"^tfd:.*? ino:([0-9a-fA-F]+)\b", entries, re.M):
            remote = by_inode.get(int(inode, 16))
            if remote is None:
                continue
            if remote in owners:
                raise ValueError("socket registered twice")
            owners[remote] = index
    if not set(ports).issubset(owners):
        return None
    return [owners[p] for p in ports]


def snapshot(pid, port, ports):
    proc = Path(f"/proc/{pid}")
    end = time.monotonic() + 5
    while True:
        targets = sorted((proc / "fdinfo").iterdir(), key=lambda p: int(p.name))
        try:
            pollers = [p.read_text() for p in targets
                       if os.readlink(proc / "fd" / p.name) == "anon_inode:[eventpoll]"]
            ids = match(ports, (proc / "net/tcp").read_text(), pollers, port)
            if ids is not None:
                return ids
        except FileNotFoundError:
            pass  # Preflight socket closed while enumerating descriptors.
        if time.monotonic() >= end:
            raise ValueError("incomplete epoll registration snapshot")
        time.sleep(0.01)


def trial(binary, args, rate, cases, path):
    cmd = ["taskset", "-c", args.cpu, binary, "json", "--workers", str(WORKERS)]
    with server(cmd, with_pid=True) as (port, pid), socket.socket(socket.AF_UNIX) as control:
        wait_for_workers(pid, WORKERS)
        check(port, binary, cases)
        path.unlink(missing_ok=True)
        control.bind(str(path))
        control.listen(1)
        control.settimeout(10)
        cfg = dict(Port=port, Clients=args.clients, Cases=cases, WarmMS=args.warm_ms,
                   MeasureMS=args.measure_ms, Rate=rate, Meter=False, ReuseBody=False,
                   SocketMap=str(path), RotateCases=args.rotate_cases)
        threads = len(cpu_list(args.clients_cpu)) - 1
        with subprocess.Popen(["taskset", "-c", args.clients_cpu, RUST], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, env=dict(os.environ, TOKIO_WORKER_THREADS=str(threads))) as proc:
            try:
                proc.stdin.write(json.dumps(cfg).encode())
                proc.stdin.close()
                proc.stdin = None
                with control.accept()[0] as conn:
                    conn.settimeout(10)
                    with conn.makefile("rb") as source:
                        ports = json.load(source)
                    if len(ports) != args.clients:
                        raise ValueError("missing client sockets")
                    ids = snapshot(pid, port, ports)
                    before = stats(pid)
                    conn.sendall(json.dumps(ids).encode())
                output, _ = proc.communicate(timeout=15 + (args.warm_ms + args.measure_ms) / 1000)
                after = stats(pid)
                if proc.returncode or before.keys() != after.keys() or len(before) != WORKERS:
                    raise ValueError("failed load or unstable workers")
            finally:
                if proc.poll() is None:
                    proc.kill()
        row = json.loads(output)
        check_affinity(row, vars(args), "shared")
        tail = row.pop("tail_by_worker")
        if len(tail) != 64 or any(tail[WORKERS:]) or sum(tail) != row["tail999"]["count"]:
            raise ValueError("inconsistent tail count")
        return dict(**row, owners="".join(map(str, ids)), tail_by_worker=tail[:WORKERS],
                    worker_ns=sorted(after[k][0] - before[k][0] for k in before))


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--cpu", default="2-5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--rotate-cases", action="store_true")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--rates", type=int, nargs=2, default=[30000, 90000])
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cores = topology([(str(cpu), args.clients_cpu) for cpu in cpu_list(args.cpu)])
    validate(vars(args), cores)
    cases = workload()
    if args.clients % len(cases):
        parser.error("expected whole case cycles across sockets")
    builds = {"default": "bazel-bin/examples/rason/rason_server", "least": str(args.candidate.resolve())}
    commands = {k: [v] for k, v in dict(builds, Rust=RUST).items()}
    info = dict(**environment(), options=vars(args), sha256=executables(commands), cores=cores, trials=[])
    if info["sha256"]["default"] == info["sha256"]["least"]:
        parser.error("identical Akashi binaries")
    with tempfile.TemporaryDirectory() as temp:
        for number, rate, app in schedule(args.rounds, args.rates):
            load = os.getloadavg()[0]
            sample = trial(builds[app], args, rate, cases, Path(temp) / "ports")
            info["trials"].append(dict(round=number, app=app, rate=rate, load1=load, **sample))
            print(number, rate, app, [sample["owners"].count(str(i)) for i in range(WORKERS)],
                  sample["p999_us"], flush=True)
    if info["sha256"] != executables(commands):
        raise ValueError("executable changed during run")
    args.out.write_text(json.dumps(info, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
