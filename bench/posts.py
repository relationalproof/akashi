"""Exercise the same JSON requests, statuses and response bodies on Akashi and Hono."""
import argparse
import http.client
import json
import os
from pathlib import Path
import platform
import subprocess

from run import APPS, BUN, ROOT, load_client, measure, median, server

SERVERS = ("Akashi", "Hono-Node", "Hono-Bun")
CLIENTS = (1, 16)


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
        for c in cases + extra:
            conn.request("POST", c["Path"], c["JSON"].encode(), {"Content-Type": "application/json"})
            response = conn.getresponse()
            actual = response.status, response.read().decode()
            if actual != (c["Status"], c["Body"]) or response.will_close:
                raise ValueError((app, actual))
            if response.status == 201 and response.getheader("X-Route") != "user-post":
                raise ValueError((app, "missing X-Route"))
    finally:
        conn.close()


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--warm-ms", type=int, default=1000)
    parser.add_argument("--measure-ms", type=int, default=2000)
    parser.add_argument("--out", type=Path, default=Path("bench/posts.json"))
    args = parser.parse_args()
    if args.rounds <= 0 or args.rounds % len(SERVERS):
        parser.error("rounds must be a positive multiple of three to balance the order")
    if args.warm_ms < 0 or args.measure_ms <= 0:
        parser.error("expected nonnegative warmup and positive measurement time")
    cases = workload()
    for app in SERVERS:
        with server([*APPS[app], "json"]) as port:
            check(port, app, cases)
        print(f"JSON POST {app} checks passed", flush=True)
    if args.check:
        return

    trials = []
    with load_client() as client:
        for i in range(args.rounds):
            shift = i % len(SERVERS)
            for clients in CLIENTS:
                for app in SERVERS[shift:] + SERVERS[:shift]:
                    cmd = ["taskset", "-c", args.cpu, *APPS[app], "json"]
                    load = os.getloadavg()[0]
                    with server(cmd) as port:
                        check(port, app, cases)
                        sample = measure(client, args, port, cases, clients)
                    trials.append(dict(round=i + 1, app=app, clients=clients, load1=load, **sample))
                    print(trials[-1], flush=True)
    medians = {n: {app: median([{k: t[k] for k in ("rps", "p50_us", "p99_us")}
                                for t in trials if t["app"] == app and t["clients"] == n])
                   for app in SERVERS} for n in CLIENTS}
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  node=subprocess.check_output(["node", "-v"], text=True).strip(),
                  bun=subprocess.check_output([BUN, "--version"], text=True).strip(),
                  versions=json.loads(Path("package.json").read_text())["dependencies"],
                  kernel=platform.release(), options=vars(args), trials=trials, medians=medians)
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(medians, indent=2))


if __name__ == "__main__":
    main()
