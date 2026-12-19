"""Check the apps, then measure router-only and loopback HTTP on separate CPUs."""
import argparse
import contextlib
import http.client
import json
import os
from pathlib import Path
import platform
import select
import socket
import statistics
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUN = "node_modules/@oven/bun-linux-x64/bin/bun"
APPS = {"Akashi": ["bazel-bin/cli/akashi_cli"], "Hono-Node": ["node", "bench/hono.mjs"],
        "Hono-Bun": [BUN, "bench/hono.mjs"], "Axum": ["bench/rust/target/release/akashi-axum"]}
TABLES = ("overlap", "disjoint")


def workload(table):
    same = table == "overlap"
    return [
        dict(Path="/users/me" if same else "/me", Status=200, Body="me", Id=3),
        dict(Path="/users/42", Status=200, Body="42", Id=4),
        dict(Path="/users/a/b" if same else "/files/a/b", Status=200, Body="fallback", Id=5),
        dict(Path="/missing", Status=404, Body="not found", Id=0),
    ]


@contextlib.contextmanager
def server(command, *, with_pid=False):
    with sp.Popen(command, stdout=sp.PIPE, text=True) as p:
        try:
            if not select.select([p.stdout], [], [], 10)[0]:
                raise TimeoutError(command)
            port = int(p.stdout.readline())
            yield (port, p.pid) if with_pid else port
        finally:
            p.terminate()
            try:
                p.wait(timeout=3)
            except sp.TimeoutExpired:
                p.kill()


def raw(port, *chunks):
    with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
        for chunk in chunks:
            sock.sendall(chunk)
        return sock.makefile("rb").read()


def check_http(port, table, app):
    base = "/users" if table == "overlap" else "/files"
    cases = [(c["Path"], c["Status"], c["Body"]) for c in workload(table)]
    cases += [("/", 200, "Hello, Akashi!"), ("/health", 200, "ok"),
              ("/users/amy?tab=a/b", 200, "amy"), ("/usersX", 404, "not found"),
              (base, 200, "fallback"), (base + "/", 200, "fallback"),
              (base + "/a/", 200, "fallback"), ("/health/", 404, "not found")]
    if table == "disjoint":
        cases += [("/users/", 404, "not found"), ("/users/a/b", 404, "not found")]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        for path, status, body in cases:
            conn.request("GET", path)
            r = conn.getresponse()
            got = r.status, r.read().decode()
            if got != (status, body) or r.will_close:
                raise ValueError((app, table, path, got))
    finally:
        conn.close()
    if app == "Akashi":
        for headers in [b"", b"Host: a\r\nHost: b\r\n", b"Host: a\r\nContent-Length: 1\r\n",
                        b"Host: a\r\nTransfer-Encoding: chunked\r\n"]:
            reply = raw(port, b"GET / HTTP/1.1\r\n" + headers + b"\r\n")
            if not reply.startswith(b"HTTP/1.1 400 "):
                raise ValueError(reply)
        if not raw(port, b"x" * 8192).startswith(b"HTTP/1.1 431 "):
            raise ValueError("header limit")
        reply = raw(port, b"GET /heal", b"th HTTP/1.1\r\nHost: x\r\n\r\n"
                    b"GET /missing HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        if b"\r\n\r\nokHTTP/1.1 404 " not in reply or not reply.endswith(b"not found"):
            raise ValueError(reply)


def router(command, cases, repeats):
    output = sp.check_output([*command, "router", str(repeats), *(c["Path"] for c in cases)],
                             text=True, timeout=30)
    elapsed, checksum = map(int, output.split())
    if checksum != repeats * sum(c["Id"] for c in cases):
        raise ValueError((command, checksum))
    return elapsed / repeats / len(cases)


def median(rows):
    return {k: statistics.median(row[k] for row in rows) for k in rows[0] if rows[0][k] is not None}


@contextlib.contextmanager
def load_client():
    with tempfile.TemporaryDirectory() as tmp:
        client = str(Path(tmp) / "load")
        sp.run([os.environ.get("GO", "go"), "build", "-o", client, "bench/load.go"], check=True)
        yield client


def measure(client, args, port, cases, clients, *, prefix=()):
    cfg = dict(Port=port, Clients=clients, Cases=cases,
               WarmMS=args.warm_ms, MeasureMS=args.measure_ms,
               Meter=getattr(args, "meter", False), ReuseBody=getattr(args, "reuse_body", False))
    return json.loads(sp.check_output(
        [*prefix, "taskset", "-c", args.clients_cpu, client],
        text=True, input=json.dumps(cfg), timeout=15 + (args.warm_ms + args.measure_ms)/1000))


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=1000000)
    parser.add_argument("--warm-ms", type=int, default=1000)
    parser.add_argument("--measure-ms", type=int, default=2000)
    parser.add_argument("--out", type=Path, default=Path("bench/comparison.json"))
    args = parser.parse_args()
    for table in TABLES:
        for app, cmd in APPS.items():
            with server([*cmd, table]) as port:
                check_http(port, table, app)
            if app != "Axum":
                for case in workload(table):
                    router([*cmd, table], [case], 1)
            print(f"{table} {app} checks passed", flush=True)
    if args.check:
        return

    go = os.environ.get("GO", "go")
    data = dict(machine=platform.machine(), kernel=platform.release(),
                cpu_model=next(x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                               if x.startswith("model name")),
                node=sp.check_output(["node", "-v"], text=True).strip(),
                bun=sp.check_output([BUN, "--version"], text=True).strip(),
                cargo=sp.check_output([os.environ.get("CARGO", "cargo"), "--version"], text=True).strip(),
                go=sp.check_output([go, "version"], text=True).strip(),
                versions=json.loads(Path("package.json").read_text())["dependencies"],
                options=vars(args), trials=[], medians={})
    with load_client() as client:
        for i in range(args.rounds):
            for table in TABLES:
                cases = workload(table)
                order = list(APPS)
                shift = i % len(order)
                for app in order[shift:] + order[:shift]:
                    cmd = ["taskset", "-c", args.cpu, *APPS[app], table]
                    ns = None if app == "Axum" else router(cmd, cases, args.repeats)
                    with server(cmd) as port:
                        for clients in (1, 16):
                            http = measure(client, args, port, cases, clients)
                            row = dict(round=i+1, table=table, app=app, clients=clients,
                                       router_ns=ns, **http)
                            data["trials"].append(row)
                            print(row, flush=True)
    for table in TABLES:
        for app in APPS:
            for clients in (1, 16):
                key = f"{table} {app} c{clients}"
                rows = [{k: t[k] for k in ("router_ns", "rps", "p50_us", "p99_us")}
                        for t in data["trials"]
                        if (t["table"], t["app"], t["clients"]) == (table, app, clients)]
                data["medians"][key] = median(rows)
    args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")
    print(json.dumps(data["medians"], indent=2))


if __name__ == "__main__":
    main()
