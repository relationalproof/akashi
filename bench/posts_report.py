"""Audit JSON POST trials and render the comparison from the recorded samples."""
import argparse
import json
from math import isclose, isfinite
from pathlib import Path
from statistics import median


def validate(data):
    options = data["options"]
    apps = data["servers"]
    rounds = options["rounds"]
    clients = (1, 16)
    expected_apps = {"Akashi", "Hono-Node", "Hono-Bun", "Axum", "Ohkami"}
    if "actix-web" in data["versions"]:
        expected_apps.add("Actix Web")
    if set(apps) != expected_apps:
        raise ValueError("missing or unexpected benchmark servers")
    if len(set(apps)) != len(apps) or rounds < 1 or rounds % len(apps):
        raise ValueError("unbalanced server list or round count")
    expected = []
    for i in range(rounds):
        shift = i % len(apps)
        for n in clients:
            expected.extend((i + 1, n, app) for app in apps[shift:] + apps[:shift])
    actual = [(r["round"], r["clients"], r["app"]) for r in data["trials"]]
    if actual != expected:
        raise ValueError("missing, duplicated, or out-of-order trials")
    for r in data["trials"]:
        if not 0 < r["p50_us"] <= r["p99_us"] or not isfinite(r["p99_us"]):
            raise ValueError(("latency", r))
        if r["count"] <= 0 or not isclose(r["rps"] * options["measure_ms"] / 1000, r["count"]):
            raise ValueError(("request count", r))
    groups = []
    for n in clients:
        for app in apps:
            trials = [r for r in data["trials"] if r["clients"] == n and r["app"] == app]
            metrics = {k: median(r[k] for r in trials) for k in ("rps", "p50_us", "p99_us")}
            if metrics != data["medians"][str(n)][app]:
                raise ValueError(("median", n, app))
            groups.append((n, app, metrics, [r["rps"] for r in trials]))
    return sorted(groups, key=lambda group: (group[0], -group[2]["rps"]))


def render(data):
    groups = validate(data)
    opts, versions = data["options"], data["versions"]
    trials = data["trials"]
    count = sum(r["count"] for r in trials)
    loads = [r["load1"] for r in trials]
    rev = data["revision"]
    actix = (f'Actix Web {versions["actix-web"]} used one HTTP worker. '
             if "actix-web" in versions else "")
    print("# Validated JSON POST benchmark\n")
    print(f'[Akashi {rev[:7]}](https://github.com/relationalproof/akashi/commit/{rev}) ran with one worker. '
          f'Hono {versions["hono"]} used @hono/node-server {versions["@hono/node-server"]} on '
          f'Node.js {data["node"]} and the native server on Bun {data["bun"]}. '
          f'{actix}Axum {versions["axum"]} and Ohkami {versions["ohkami"]} ran in release mode with '
          f'single-threaded Tokio {versions["tokio"]} and serde_json {versions["serde_json"]}.\n')
    print(f'The client verified the status and body of {count:,} measured requests over '
          f'{len(trials)} trials. Each server ran on CPU {opts["cpu"]} and the client ran on '
          f'CPUs {opts["clients_cpu"]}. Each trial used {opts["warm_ms"]} ms of warmup and '
          f'{opts["measure_ms"]} ms of measurement. Server order rotated across {opts["rounds"]} rounds.\n')
    print("The table shows medians across rounds and the observed throughput range. "
          "Each connection had one outstanding request.\n")
    print("| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) |")
    print("|---:|---|---:|---:|---:|---:|")
    for n, app, m, rates in groups:
        print(f'| {n} | {app} | {m["rps"]:,.1f} | {min(rates):,.1f}–{max(rates):,.1f} '
              f'| {m["p50_us"]:.1f} | {m["p99_us"]:.1f} |')
    print(f'\nOther processes shared the host. One-minute load averages at trial start ranged '
          f'from {min(loads):.1f} to {max(loads):.1f}.\n')
    print("[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials](posts.json)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path, nargs="?", default=Path(__file__).with_name("posts.json"))
    render(json.loads(parser.parse_args().file.read_text()))
