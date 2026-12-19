"""Verify open-loop arrival totals, timing bounds and balanced trial order."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from paced import PAIR, SERVERS, cpu_list, schedule, validate
from paired import compare

QUANTILES = ("p50_us", "p99_us", "p999_us")


def audit(row, opts):
    n = row["rate"] * opts["measure_ms"] // 1000
    if (row["count"] != n or row["warm_count"] != row["rate"] * opts["warm_ms"] // 1000
            or row["threads"] != len(cpu_list(opts["clients_cpu"])) - 1 or "rps" in row
            or not isfinite(row["load1"]) or row["load1"] < 0):
        raise ValueError("invalid arrival counts or configuration")
    if (type(row["past_end"]) is not int or not 0 <= row["past_end"] <= n
            or not isfinite(row["drain_us"]) or row["drain_us"] < 0
            or (row["past_end"] == 0 and row["drain_us"] != 0)):
        raise ValueError("invalid drain")
    if opts["candidate"] and (type(row["cpu_ns"]) is not int or row["cpu_ns"] <= 0):
        raise ValueError("invalid CPU measurement")
    for prefix in ("", "release_", "lag_", "wire_"):
        a, b, c = (row[prefix + k] for k in QUANTILES)
        if not 0 <= a <= b <= c or not isfinite(c):
            raise ValueError("invalid latency distribution")
    for k in QUANTILES:
        if not (0 < row["wire_" + k] <= row[k] and row["release_" + k] <= row["lag_" + k] <= row[k]):
            raise ValueError("invalid latency bounds")


def render(data):
    opts = data["options"]
    paired = bool(opts["candidate"])
    apps = PAIR if paired else SERVERS
    check_hashes(data, (*apps, "Rust"))
    validate(opts, data["cores"])
    rounds = opts["rounds"]
    rows = data["trials"]
    if [(r["round"], r["rate"], r["app"]) for r in rows] != list(schedule(rounds, opts["rates"], paired)):
        raise ValueError("invalid trial rotation")
    groups = defaultdict(list)
    for row in rows:
        audit(row, opts)
        groups[row["rate"], row["app"]].append(row)
    loads = [row["load1"] for row in rows]
    lines = [f'{sum(r["count"] for r in rows):,} measured responses in {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.']
    for rate in opts["rates"]:
        lines.extend(["", f"#### {rate:,} scheduled requests per second", ""])
        if paired:
            lines.extend(["| Metric | Default | Recheck | Median paired change | Improved pairs |",
                          "|---|---:|---:|---:|---:|"])
            for key, title in [("cpu_ns", "CPU ns/request"), ("p50_us", "p50 µs"), ("p99_us", "p99 µs"),
                               ("p999_us", "p99.9 µs"), ("release_p999_us", "Release p99.9 µs"),
                               ("lag_p999_us", "Send lag p99.9 µs"), ("wire_p999_us", "From send p99.9 µs")]:
                def samples(app):
                    return [r[key] / (r["count"] + r["warm_count"]) if key == "cpu_ns" else r[key]
                            for r in groups[rate, app]]
                lines.append(compare(title, *map(samples, apps), rounds))
        else:
            lines.extend(["| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |",
                          "|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
            best = [min(groups[rate, app][i]["p999_us"] for app in apps) for i in range(rounds)]
            def latency(app):
                return median(r["p999_us"] for r in groups[rate, app])
            for app in sorted(apps, key=latency):
                runs = groups[rate, app]
                cols = (*QUANTILES, "release_p999_us", "lag_p999_us", "wire_p999_us")
                times = " | ".join(f"{median(r[k] for r in runs):,.1f}" for k in cols)
                late = sum(r["past_end"] for r in runs) / sum(r["count"] for r in runs)
                wins = sum(r["p999_us"] == t for r, t in zip(runs, best))
                lines.append(f"| {app} | {times} | {late:.2%} | {wins}/{rounds} |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
