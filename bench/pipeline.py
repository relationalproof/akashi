"""Compare HTTP/1.1 JSON batches on persistent loopback sockets."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import time

from cross import RUST
from paired import rotation
from placement import cpu_list, topology
from posts import COMMANDS, check, environment, executables, workload
from run import ROOT, server

DEPTHS = (1, 4, 16, 32)
PROBES = (1, 2, 4, 16, 32)
SERVERS = {app: [*COMMANDS[app], "json"] for app in ("Hono-Node", "Hono-Bun", "Axum", "Ohkami")}
SERVERS["Axum-ND"] = [*SERVERS["Axum"], "--nodelay"]
SERVERS["Akashi"] = ["bazel-bin/examples/rason/rason_server", "json"]


FLUSH = {"Axum-Off": [*SERVERS["Axum"], "--flush-off"],
         "Axum-On": [*SERVERS["Axum"], "--flush-on"], "Akashi": SERVERS["Akashi"]}


def hashes(servers):
    ids = executables({**servers, "Rust": [RUST]})
    if "Hono-Node" in servers:
        ids["script"] = sha256(Path("bench/hono.mjs").read_bytes()).hexdigest()
    return ids


def request(port, case):
    body = case["JSON"].encode()
    return (f'POST {case["Path"]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
            f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n').encode() + body


def receive(source, case):
    status = source.readline()
    if not status.startswith(f'HTTP/1.1 {case["Status"]} '.encode()):
        raise ValueError("unexpected status")
    total = len(status)
    length = None
    while True:
        line = source.readline()
        total += len(line)
        if line == b"\r\n":
            break
        name, sep, value = line.partition(b":")
        if not sep or name.lower() == b"transfer-encoding":
            raise ValueError("unexpected framing")
        if name.lower() == b"connection" and b"close" in value.lower():
            raise ValueError("unexpected close")
        if name.lower() == b"content-length":
            if length is not None or not value.strip().isdigit():
                raise ValueError("bad content length")
            length = int(value)
    expected = case["Body"].encode()
    if length != len(expected) or source.read(length) != expected:
        raise ValueError("wrong response body or order")
    return total + length


def probe(port, cases, depth, offset):
    batch = [cases[(offset+i) % len(cases)] for i in range(depth)]
    with socket.create_connection(("127.0.0.1", port), timeout=1) as sock, sock.makefile("rb") as source:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(b"".join(request(port, c) for c in batch))
        for i, case in enumerate(batch):
            try:
                receive(source, case)
            except TimeoutError:
                return dict(completed=i, error="timeout")
            except (OSError, ValueError) as e:
                return dict(completed=i, error=str(e))
    return dict(completed=depth, error=None)


def eligible(probes, depth):
    return [app for app in probes if all(t["error"] is None and t["completed"] == depth
            for t in probes[app][str(depth)])]


def schedule(probes, flush=False):
    # Each server occupies each position once within every depth.
    orders = {d: rotation(eligible(probes, d)) for d in DEPTHS}
    if flush:
        # With three treatments, reverse the rotations to cover all six orders.
        for choices in orders.values():
            choices.extend([order[::-1] for order in choices])
    levels = rotation(DEPTHS)
    for i in range(max(map(len, orders.values()))):
        for d in levels[i % len(levels)]:
            if i < len(orders[d]):
                for app in orders[d][i]:
                    yield i+1, d, app


def load_batches(port, depth, args, cases, ms, *, cycle=False, singles=None, batch_percent=None):
    config = dict(Port=port, Clients=args.clients, Cases=cases, WarmMS=0, MeasureMS=ms,
                  Meter=False, ReuseBody=False, Pipeline=depth)
    if batch_percent is not None:
        if getattr(args, "driver", None):
            config["Driver"] = args.driver
        config["BatchPercent"] = batch_percent
        if getattr(args, "pin_workers", None) is not None:
            config["PinWorkers"] = args.pin_workers
    if singles is not None:
        config["PipelineSingles"] = singles
    if cycle:
        config["PipelineCycle"] = True
    return json.loads(subprocess.check_output(["taskset", "-c", args.clients_cpu, RUST],
                      input=json.dumps(config).encode(), timeout=10+ms/1000,
                      env=dict(os.environ, TOKIO_WORKER_THREADS=str(len(cpu_list(args.clients_cpu))))))


def trial(command, depth, args, cases, *, cycle=False, singles=None):
    with server(["taskset", "-c", args.cpu, *command], with_pid=True) as (port, pid):
        def run(ms):
            return load_batches(port, depth, args, cases, ms, cycle=cycle, singles=singles)
        run(args.warm_ms)
        # Linux MAKE_PROCESS_CPUCLOCK(pid, CPUCLOCK_SCHED) includes all server
        # threads, even ones that exit before the client finishes.
        clock = ((~pid) << 3) | 2
        before = time.clock_gettime_ns(clock)
        row = run(args.measure_ms)
        row["cpu_ns"] = time.clock_gettime_ns(clock) - before
        return row


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=32)
    parser.add_argument("--cpu", default="14")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--warm-ms", type=int, default=400)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--flush", action="store_true", help="compare Hyper flush policies and Akashi")
    args = parser.parse_args()
    servers = FLUSH if args.flush else SERVERS
    if min(args.clients, args.warm_ms, args.measure_ms) < 1 or len(cpu_list(args.cpu)) != 1:
        parser.error("expected one server core and positive counts and durations")
    cores = topology([(args.cpu, args.clients_cpu)])
    if set(cpu_list(cores[args.cpu]["siblings"])) & set(cpu_list(args.clients_cpu)):
        parser.error("overlapping server and client cores")
    data = dict(**environment(), sha256=hashes(servers), cores=cores, options=vars(args), probes={}, trials=[])
    cases = workload()
    for app, command in servers.items():
        with server(["taskset", "-c", args.cpu, *command]) as port:
            check(port, app, cases)
            data["probes"][app] = {str(d): [probe(port, cases, d, i) for i in range(3)] for d in PROBES}
            print(app, [d for d in PROBES if app in eligible({app: data["probes"][app]}, d)], flush=True)
    for number, depth, app in schedule(data["probes"], args.flush):
        load = os.getloadavg()[0]
        row = trial(servers[app], depth, args, cases)
        data["trials"].append(dict(round=number, depth=depth, app=app, load1=load, **row))
        print(number, depth, app, round(row["count"] * 1e9 / row["elapsed_ns"]), flush=True)
    if hashes(servers) != data["sha256"]:
        raise ValueError("benchmark executable changed")
    args.out.write_text(json.dumps(data, indent=2, default=str)+"\n")


if __name__ == "__main__":
    main()
