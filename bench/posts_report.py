"""Audit JSON POST trials and render the comparison from the recorded samples."""
import argparse
from collections import Counter, defaultdict
import json
import re
from math import isclose, isfinite
from pathlib import Path
from statistics import median

from posts import CLIENTS, HIGH_CLIENTS, schedule


def validate_trial(r, measure_ms, clients=None):
    if not 0 < r["p50_us"] <= r["p99_us"] or not isfinite(r["p99_us"]):
        raise ValueError(("latency", r))
    if type(r["count"]) is not int or r["count"] <= 0 or not isclose(r["rps"] * measure_ms / 1000, r["count"]):
        raise ValueError(("request count", r))
    if clients is not None:
        if not r["p99_us"] <= r["p999_us"] or not isfinite(r["p999_us"]):
            raise ValueError(("p99.9 latency", r))
        n, low, top = clients, r["min_count"], r["max_count"]
        if not (type(low) is type(top) is int and 0 < low <= top and (n - 1) * low + top <= r["count"] <= low + (n - 1) * top):
            raise ValueError(("per-connection counts", r))


def validate(data):
    options = data["options"]
    apps = data["servers"]
    rounds = options["rounds"]
    high = options.get("high", False)
    clients = HIGH_CLIENTS if high else CLIENTS
    metrics = ("rps", "p50_us", "p99_us", "p999_us") if high else ("rps", "p50_us", "p99_us")
    expected_apps = {"Akashi", "Hono-Node", "Hono-Bun", "Axum", "Ohkami"}
    if "actix-web" in data["versions"]:
        expected_apps.add("Actix Web")
    if set(apps) != expected_apps:
        raise ValueError("missing or unexpected benchmark servers")
    if len(set(apps)) != len(apps) or rounds < 1 or rounds % len(apps):
        raise ValueError("unbalanced server list or round count")
    if "sha256" in data:
        hashes = data["sha256"]
        if set(hashes) != expected_apps or not all(re.fullmatch("[0-9a-f]{64}", d) for d in hashes.values()):
            raise ValueError("invalid server executable hashes")
    expected = list(schedule(apps, rounds, high))
    actual = [(r["round"], r["clients"], r["app"]) for r in data["trials"]]
    if actual != expected:
        raise ValueError("missing, duplicated, or out-of-order trials")
    for r in data["trials"]:
        validate_trial(r, options["measure_ms"], r["clients"] if high else None)
    if set(data["medians"]) != {str(n) for n in clients}:
        raise ValueError("unexpected connection counts")
    groups = []
    for n in clients:
        for app in apps:
            trials = [r for r in data["trials"] if r["clients"] == n and r["app"] == app]
            values = {k: median(r[k] for r in trials) for k in metrics}
            if values != data["medians"][str(n)][app]:
                raise ValueError(("median", n, app))
            groups.append((n, app, values, [r["rps"] for r in trials]))
    return sorted(groups, key=lambda group: (group[0], -group[2]["rps"]))


def leaders(trials):
    by_round = defaultdict(list)
    for row in trials:
        by_round[row["clients"], row["round"]].append(row)
    wins = Counter()
    for (clients, _), rows in by_round.items():
        for metric, best in (("rps", max), ("p99_us", min)):
            value = best(row[metric] for row in rows)
            for row in rows:
                if row[metric] == value:
                    wins[clients, row["app"], metric] += 1
    return wins


def summary_table(data):
    groups = validate(data)
    if data["options"].get("high"):
        rows = ["| Server | Req/s at 64 | Req/s at 128 | Req/s at 256 | p99 at 256 (µs) | p99.9 at 256 (µs) |",
                "|---|---:|---:|---:|---:|---:|"]
        for n, app, m, _ in groups:
            if n == HIGH_CLIENTS[-1]:
                rates = " | ".join(f'{data["medians"][str(c)][app]["rps"]:,.1f}' for c in HIGH_CLIENTS)
                rows.append(f'| {app} | {rates} | {m["p99_us"]:,.1f} | {m["p999_us"]:,.1f} |')
        return "\n".join(rows)
    rows = ["| Server | Requests/s at 1 connection | Requests/s at 16 connections | p99 at 16 connections (µs) |",
            "|---|---:|---:|---:|"]
    single = {app: m["rps"] for n, app, m, _ in groups if n == 1}
    for n, app, m, _ in groups:
        if n == 16:
            rows.append(f'| {app} | {single[app]:,.1f} | {m["rps"]:,.1f} | {m["p99_us"]:,.1f} |')
    return "\n".join(rows)


def render(data):
    groups = validate(data)
    opts, versions = data["options"], data["versions"]
    trials = data["trials"]
    count = sum(r["count"] for r in trials)
    loads = [r["load1"] for r in trials]
    rev = data["revision"]
    actix = (f'Actix Web {versions["actix-web"]} used one HTTP worker. '
             if "actix-web" in versions else "")
    high = opts.get("high", False)
    title = "JSON POST at 64, 128 and 256 connections" if high else "Validated JSON POST benchmark"
    print(f"# {title}\n")
    print(f'[Akashi {rev[:7]}](https://github.com/relationalproof/akashi/commit/{rev}) ran with one worker. '
          f'Hono {versions["hono"]} used @hono/node-server {versions["@hono/node-server"]} on '
          f'Node.js {data["node"]} and the native server on Bun {data["bun"]}. '
          f'{actix}Axum {versions["axum"]} and Ohkami {versions["ohkami"]} ran in release mode with '
          f'single-threaded Tokio {versions["tokio"]} and serde_json {versions["serde_json"]}.\n')
    print(f'The client verified the status and body of {count:,} measured requests over '
          f'{len(trials)} trials. Each server ran on CPU {opts["cpu"]} and the client ran on '
          f'CPUs {opts["clients_cpu"]}. Each trial used {opts["warm_ms"]} ms of warmup and '
          f'{opts["measure_ms"]} ms of measurement. Server order rotated across {opts["rounds"]} rounds.\n')
    wins = leaders(trials)
    print("The table shows medians and the observed ranges of throughput and p99 across rounds. "
          "Each connection had one outstanding request. The last two columns count rounds where "
          "the server had the highest throughput or lowest p99 at that connection count. "
          "Ties count for every leader. Servers ran sequentially, so load can vary within a round.\n")
    print("| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) | p99 range (µs) | Top throughput | Lowest p99 |")
    print("|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    for n, app, m, rates in groups:
        tails = [t["p99_us"] for t in trials if t["app"] == app and t["clients"] == n]
        print(f'| {n} | {app} | {m["rps"]:,.1f} | {min(rates):,.1f}–{max(rates):,.1f} '
              f'| {m["p50_us"]:.1f} | {m["p99_us"]:,.1f} | {min(tails):,.1f}–{max(tails):,.1f} '
              f'| {wins[n, app, "rps"]} | {wins[n, app, "p99_us"]} |')
    print(f'\nOther processes shared the host. One-minute load averages at trial start ranged '
          f'from {min(loads):.1f} to {max(loads):.1f}.\n')
    if high:
        print("## Tail latency and connection activity\n")
        print("Each server ran once in every position at each connection count per six rounds. "
              "The three connection counts ran in all six orders. Each request used one persistent "
              "connection. The p99.9 column is the median of the trial percentiles. The final columns "
              "show the smallest and largest request counts completed by any one connection during "
              "a measured interval across all trials for that row.\n")
        print("| Connections | Server | p99.9 (µs) | Fewest requests | Most requests |")
        print("|---:|---|---:|---:|---:|")
        for n, app, m, _ in groups:
            samples = [t for t in trials if t["app"] == app and t["clients"] == n]
            low = min(t["min_count"] for t in samples)
            top = max(t["max_count"] for t in samples)
            print(f'| {n} | {app} | {m["p999_us"]:,.1f} | {low:,} | {top:,} |')
        print()
    raw = "concurrency.json" if high else "posts.json"
    print(f"[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials]({raw})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path, nargs="?", default=Path(__file__).with_name("posts.json"))
    parser.add_argument("--summary", action="store_true", help="render the README table")
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    if args.summary:
        print(summary_table(data))
    else:
        render(data)
