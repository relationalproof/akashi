"""Exercise the same JSON requests, statuses and response bodies on Akashi, Hono, Axum, Ohkami, and Actix Web."""
import argparse
from hashlib import sha256
import http.client
from itertools import permutations
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess

from paired import rotation
from run import APPS, BUN, ROOT, load_client, measure, median, server

COMMANDS = {**APPS, "Ohkami": ["bench/rust/target/release/akashi-ohkami"],
            "Actix Web": ["bench/rust/target/release/akashi-actix"]}
SERVERS = tuple(COMMANDS)
CLIENTS = (1, 16)
HIGH_CLIENTS = (64, 128, 256)


def schedule(servers, rounds, high):
    if high:
        # Each concurrency runs first, second and last twice. For each
        # concurrency, every server follows each other server exactly once.
        levels = list(permutations(HIGH_CLIENTS))
        orders = rotation(list(servers))
        if rounds % len(levels) or rounds % len(orders):
            raise ValueError("incomplete high-concurrency rotation")
        for i in range(rounds):
            for n in levels[i % len(levels)]:
                for app in orders[i % len(orders)]:
                    yield i + 1, n, app
    else:
        for i in range(rounds):
            shift = i % len(servers)
            for n in CLIENTS:
                for app in servers[shift:] + servers[:shift]:
                    yield i + 1, n, app


def workload():
    path = "/v1/users/42/posts/7"
    cases = []
    for title in ["First post", '台灣 "hello"\n😀', "x" * 1024]:
        body = json.dumps(dict(user="42", post="7", title=title), ensure_ascii=False, separators=(",", ":"))
        cases.append(dict(Path=path, JSON=json.dumps(dict(title=title)), Status=201, Body=body))
    cases.append(dict(Path=path, JSON='{"title":false}', Status=400,
                      Body='{"error":"expected a string","field":"title"}'))
    return cases


def check(port, app, cases):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        extra = [
            dict(Path=cases[0]["Path"], JSON=payload, Status=400,
                 Body=json.dumps(dict(error=reason, field=field), separators=(",", ":")))
            for payload, reason, field in [
                ("{", "invalid JSON document", ""),
                ("[]", "expected a JSON object", ""),
                ("{}", "required field", "title"),
            ]
        ]
        extra.append(dict(Path="/v1/users/abc/posts/99", JSON='{"meta":1,"title":"other"}', Status=201,
                          Body='{"user":"abc","post":"99","title":"other"}'))
        for c in cases + extra:
            conn.request("POST", c["Path"], c["JSON"].encode(), {"Content-Type": "application/json"})
            response = conn.getresponse()
            actual = response.status, response.read().decode()
            if actual != (c["Status"], c["Body"]) or response.will_close:
                raise ValueError((app, actual))
            if response.headers.get_content_type() != "application/json":
                raise ValueError((app, response.getheader("Content-Type")))
            if response.status == 201 and response.getheader("X-Route") != "user-post":
                raise ValueError((app, "missing X-Route"))
    finally:
        conn.close()


def executables(commands=COMMANDS):
    hashes = {}
    for name, command in commands.items():
        path = shutil.which(command[0])
        if path is None:
            raise FileNotFoundError(command[0])
        with open(path, "rb") as binary:
            digest = sha256()
            for chunk in iter(lambda: binary.read(1024 * 1024), b""):
                digest.update(chunk)
            hashes[name] = digest.hexdigest()
    return hashes


def environment():
    cargo = os.environ.get("CARGO", "cargo")
    deps = subprocess.check_output([cargo, "tree", "--locked", "--manifest-path", "bench/rust/Cargo.toml",
                                    "--prefix", "none", "--depth", "1"], text=True)
    versions = json.loads(Path("package.json").read_text())["dependencies"]
    for line in deps.splitlines()[1:]:
        name, version, *_ = line.split()
        versions[name] = version.lstrip("v")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    return dict(revision=revision,
                node=subprocess.check_output(["node", "-v"], text=True).strip(),
                bun=subprocess.check_output([BUN, "--version"], text=True).strip(),
                cargo=subprocess.check_output([cargo, "--version"], text=True).strip(),
                go=subprocess.check_output([os.environ.get("GO", "go"), "version"], text=True).strip(),
                versions=versions, kernel=platform.release())


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--high", action="store_true", help="run 64, 128 and 256 connections in balanced order")
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--rounds", type=int, default=len(SERVERS))
    parser.add_argument("--warm-ms", type=int, default=1000)
    parser.add_argument("--measure-ms", type=int, default=2000)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out is None:
        args.out = Path("bench/concurrency.json" if args.high else "bench/posts.json")
    if args.rounds <= 0 or args.rounds % len(SERVERS):
        parser.error(f"rounds must be a positive multiple of {len(SERVERS)} to balance the order")
    if args.warm_ms < 0 or args.measure_ms <= 0:
        parser.error("expected nonnegative warmup and positive measurement time")
    cases = workload()
    for app in SERVERS:
        with server([*COMMANDS[app], "json"]) as port:
            check(port, app, cases)
        print(f"JSON POST {app} checks passed", flush=True)
    if args.check:
        return

    info = environment()
    hashes = executables()
    trials = []
    with load_client() as client:
        for number, clients, app in schedule(SERVERS, args.rounds, args.high):
            cmd = ["taskset", "-c", args.cpu, *COMMANDS[app], "json"]
            load = os.getloadavg()[0]
            with server(cmd) as port:
                check(port, app, cases)
                sample = measure(client, args, port, cases, clients)
            trials.append(dict(round=number, app=app, clients=clients, load1=load, **sample))
            print(trials[-1], flush=True)
    counts = HIGH_CLIENTS if args.high else CLIENTS
    metrics = ("rps", "p50_us", "p99_us", "p999_us") if args.high else ("rps", "p50_us", "p99_us")
    medians = {n: {app: median([{k: t[k] for k in metrics}
                                for t in trials if t["app"] == app and t["clients"] == n])
                   for app in SERVERS} for n in counts}
    if hashes != executables():
        raise ValueError("a server executable changed during the trials")
    report = dict(**info, sha256=hashes, servers=SERVERS, options=vars(args), trials=trials, medians=medians)
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(medians, indent=2))


if __name__ == "__main__":
    main()
