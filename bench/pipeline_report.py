"""Audit the pipeline eligibility, timed trials and independent socket traces."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from pipeline import DEPTHS, FLUSH, PROBES, SERVERS, eligible, schedule
from pipeline_io import READ, WRITE
from placement import cpu_list


def validate_calls(counts):
    calls = counts["calls"]
    if (set(calls)-set(READ+WRITE) or not set(calls).intersection(READ)
            or not set(calls).intersection(WRITE) or counts["retries"] < 0
            or min(*calls.values(), counts["read_bytes"], counts["written_bytes"]) <= 0):
        raise ValueError("invalid socket calls")


def validate_trial(r, clients, measure_ms):
    if (not 0 < r["min_batches"] * clients <= r["batches"] <= r["max_batches"] * clients
            or r["count"] != r["batches"] * r["depth"] or r["count"] % 4
            or r["elapsed_ns"] < measure_ms * 10**6 or r["cpu_ns"] <= 0
            or not 0 < r["batch_p50_ns"] <= r["batch_p99_ns"] <= r["elapsed_ns"]
            or not isfinite(r["load1"]) or r["load1"] < 0):
        raise ValueError("invalid pipeline measurements")


def validate(data, trace):
    opts, probes, rows = data["options"], data["probes"], data["trials"]
    flush = opts.get("flush", False)
    servers = FLUSH if flush else SERVERS
    alias, reference = ("Axum-On", "Axum-Off") if flush else ("Axum-ND", "Axum")
    ids = data["sha256"].copy()
    if trace["sha256"] != ids or ids.pop(alias) != ids[reference]:
        raise ValueError("mismatched executables")
    check_hashes({"sha256": ids}, (set(servers)-{alias}) | ({"Rust"} if flush else {"script", "Rust"}))
    if list(probes) != list(servers) or set(trace["servers"]) != set(servers):
        raise ValueError("missing server")
    for app, results in probes.items():
        if set(results) != set(map(str, PROBES)):
            raise ValueError("incomplete depth checks")
        for depth, attempts in results.items():
            if len(attempts) != 3 or any(not 0 <= r["completed"] <= int(depth)
                    or (r["error"] is None) != (r["completed"] == int(depth)) for r in attempts):
                raise ValueError("invalid preflight")
        expected = {str(d) for d in DEPTHS if app in eligible(probes, d)}
        if set(trace["servers"][app]) != expected:
            raise ValueError("unexpected socket traces")
        for counts in trace["servers"][app].values():
            validate_calls(counts)
    if trace["requests"] <= 0 or any(trace["requests"] % d for d in DEPTHS):
        raise ValueError("incomplete socket batch")
    if [(r["round"], r["depth"], r["app"]) for r in rows] != list(schedule(probes, flush)):
        raise ValueError("invalid pipeline rotation")
    clients = opts["clients"]
    siblings = cpu_list(data["cores"][opts["cpu"]]["siblings"])
    if min(clients, opts["warm_ms"], opts["measure_ms"]) <= 0 or set(siblings) & set(cpu_list(opts["clients_cpu"])):
        raise ValueError("invalid trial configuration")
    groups = defaultdict(list)
    for r in rows:
        validate_trial(r, clients, opts["measure_ms"])
        groups[r["depth"], r["app"]].append(r)
    return groups


def render(data, trace):
    groups = validate(data, trace)
    rows, probes = data["trials"], data["probes"]
    loads = [r["load1"] for r in rows]
    lines = [f'{sum(r["count"] for r in rows):,} checked responses in {len(rows)} timed trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.', "",
             "| Server | " + " | ".join(f"Depth {d}" for d in PROBES) + " |",
             "|---|" + "---:|"*len(PROBES)]
    for name in sorted(probes):
        completions = []
        for d in PROBES:
            attempts = probes[name][str(d)]
            completions.append(f'{sum(r["error"] is None for r in attempts)}/{len(attempts)}')
        lines.append(f"| {name} | " + " | ".join(completions) + " |")

    def rates(group):
        return [r["count"] * 1e9 / r["elapsed_ns"] for r in group]

    lines.extend(["", "### Timed results", "",
                  "| Depth | Server | Requests/s | vs. depth 1 | CPU ns/request | Batch p99 µs | Fastest rounds |",
                  "|---:|---|---:|---:|---:|---:|---:|"])
    for depth in DEPTHS:
        speeds = {app: rates(groups[depth, app]) for app in eligible(probes, depth)}
        fastest = list(map(max, zip(*speeds.values())))
        for app in sorted(speeds, key=lambda a: median(speeds[a]), reverse=True):
            group = groups[depth, app]
            rps = median(speeds[app])
            ratio = f"{rps/median(rates(groups[1, app])):.2f}×" if groups[1, app] else "—"
            cpu = median(r["cpu_ns"]/r["count"] for r in group)
            latency = median(r["batch_p99_ns"] for r in group)/1000
            wins = sum(a == b for a, b in zip(speeds[app], fastest))
            lines.append(f"| {depth} | {app} | {rps:,.0f} | {ratio} | {cpu:,.0f} | {latency:,.1f} | {wins}/{len(group)} |")
    lines.extend(["", "### Successful socket calls per request", "",
                  f'{trace["requests"]} requests on a single connection per server and depth. '
                  'Each cell shows reads / writes.', "",
                  "| Server | " + " | ".join(f"Depth {d}" for d in DEPTHS) + " |",
                  "|---|" + "---:|"*len(DEPTHS)])
    for app in sorted(probes):
        values = []
        for depth in DEPTHS:
            entry = trace["servers"][app].get(str(depth))
            if entry is None:
                values.append("—")
                continue
            values.append(" / ".join(f'{sum(entry["calls"].get(k, 0) for k in keys)/trace["requests"]:.4f}'
                                     for keys in (READ, WRITE)))
        lines.append(f"| {app} | " + " | ".join(values) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials", type=Path)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    print(render(json.loads(args.trials.read_text()), json.loads(args.trace.read_text())))
