"""Audit and summarize the fixed-concurrency Go and Rust client experiments."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
import re
from statistics import median

from cross import DRIVERS, SERVERS, schedule
from paired import compare
from posts_report import validate_trial

METRICS = {"rps": "Requests/s", "p50_us": "p50 µs", "p99_us": "p99 µs", "p999_us": "p99.9 µs"}


def validate(data):
    opts = data["options"]
    trials = data["trials"]
    apps = ("baseline", "Akashi") if opts["baseline"] else SERVERS
    hashes = data["sha256"]
    if set(hashes) != set(apps + DRIVERS) or any(not re.fullmatch("[a-f0-9]{64}", h) for h in hashes.values()):
        raise ValueError("missing or invalid executable digest")
    if hashes["Go"] == hashes["Rust"] or (opts["baseline"] and hashes["baseline"] == hashes["Akashi"]):
        raise ValueError("identical builds")
    if min(opts["clients"], opts["measure_ms"]) <= 0 or opts["warm_ms"] < 0:
        raise ValueError("invalid timing or connection count")
    actual = [(t["round"], t["app"], t["client"]) for t in trials]
    if actual != list(schedule(opts["rounds"], opts["baseline"])):
        raise ValueError("missing, duplicated or out-of-order trials")
    threads = {t.get("threads") for t in trials if t["client"] == "Rust"}
    if len(threads) != 1 or not all(type(n) is int and n > 0 for n in threads):
        raise ValueError("inconsistent Rust worker counts")
    groups = defaultdict(list)
    for t in trials:
        validate_trial(t, opts["measure_ms"], opts["clients"])
        if not isfinite(t["load1"]) or t["load1"] < 0:
            raise ValueError("invalid load average")
        groups[t["client"], t["app"]].append(t)
    return groups


def scorecard(groups):
    for client in DRIVERS:
        by_server = {app: trials for (driver, app), trials in groups.items() if driver == client}
        best = {metric: [(max if metric == "rps" else min)(t[metric] for t in group)
                         for group in zip(*by_server.values())]
                for metric in ("rps", "p99_us", "p999_us")}
        for app, trials in sorted(by_server.items(), key=lambda pair: -median(t["rps"] for t in pair[1])):
            medians = {key: median(t[key] for t in trials) for key in METRICS}
            wins = {k: sum(t[k] == value for t, value in zip(trials, top)) for k, top in best.items()}
            yield client, app, medians, wins


def render(data):
    groups = validate(data)
    opts = data["options"]
    trials = data["trials"]
    loads = [t["load1"] for t in trials]
    lines = [f'{sum(t["count"] for t in trials):,} responses across {len(trials)} trials at '
             f'{opts["clients"]} connections. The host load average ranged from {min(loads):.1f} to {max(loads):.1f}.',
             ""]
    if opts["baseline"]:
        lines.extend(["| Client and metric | Baseline | Current | Median paired change | Improved pairs |",
                      "|---|---:|---:|---:|---:|"])
        for client in DRIVERS:
            for metric, name in METRICS.items():
                lines.append(compare(f"{client} {name}", [t[metric] for t in groups[client, "baseline"]],
                                     [t[metric] for t in groups[client, "Akashi"]], opts["rounds"],
                                     higher=metric == "rps"))
    else:
        lines.extend(["| Client | Server | Req/s | Req/s range | p50 µs | p99 µs | p99.9 µs | p99.9 range µs | Leads (rate / p99 / p99.9) |",
                      "|---|---|---:|---:|---:|---:|---:|---:|---:|"])
        for client, app, m, wins in scorecard(groups):
            rates = [t["rps"] for t in groups[client, app]]
            tails = [t["p999_us"] for t in groups[client, app]]
            lines.append(f'| {client} | {app} | {m["rps"]:,.1f} | {min(rates):,.0f}–{max(rates):,.0f} '
                         f'| {m["p50_us"]:,.1f} | {m["p99_us"]:,.1f} | {m["p999_us"]:,.1f} '
                         f'| {min(tails):,.0f}–{max(tails):,.0f} '
                         f'| {wins["rps"]} / {wins["p99_us"]} / {wins["p999_us"]} |')
        lines.extend(["", "| Server | Go p99.9 µs | Rust p99.9 µs | Median paired change | Lower with Rust |",
                      "|---|---:|---:|---:|---:|"])
        for app in SERVERS:
            lines.append(compare(app, [t["p999_us"] for t in groups["Go", app]],
                                 [t["p999_us"] for t in groups["Rust", app]], opts["rounds"]))
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
