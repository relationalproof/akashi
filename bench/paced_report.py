"""Verify open-loop arrival totals, timing bounds and balanced trial order."""
import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from paced import PACERS, PAIR, SERVERS, TRIO, check_affinity, cpu_list, schedule, validate
from paired import compare
import paced_workers

QUANTILES = ("p50_us", "p99_us", "p999_us")


STAGES = ("release_ns", "busy_ns", "dispatch_ns", "response_ns")


def audit_tail(row, opts):
    check_affinity(row, opts, row["app"])
    tail = row["tail999"]
    if (set(tail) != {*STAGES, "count", "cutoff_ns", "total_ns"}
            or any(type(v) is not int or v < 0 for v in tail.values())
            or not (row["count"] + 999) // 1000 <= tail["count"] <= row["count"]
            or tail["cutoff_ns"] / 1000 != row["p999_us"]
            or tail["total_ns"] < tail["cutoff_ns"] * tail["count"]
            or tail["total_ns"] != sum(tail[k] for k in STAGES)):
        raise ValueError("invalid p99.9 tail accounting")


def tail_shares(rows):
    tails = [r["tail999"] for r in rows]
    count = sum(t["count"] for t in tails)
    total = sum(t["total_ns"] for t in tails)
    return count, [sum(t[k] for t in tails) / total for k in STAGES]


def breakdown(groups, rate, apps):
    yield ""
    yield "| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |"
    yield "|---|---:|---:|---:|---:|---:|"
    for app in apps:
        count, shares = tail_shares(groups[rate, app])
        yield f"| {app} | {count:,} | " + " | ".join(f"{v:.1%}" for v in shares) + " |"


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
    if opts.get("candidate") and (type(row["cpu_ns"]) is not int or row["cpu_ns"] <= 0):
        raise ValueError("invalid CPU measurement")
    for prefix in ("", "release_", "lag_", "wire_"):
        a, b, c = (row[prefix + k] for k in QUANTILES)
        if not 0 <= a <= b <= c or not isfinite(c):
            raise ValueError("invalid latency distribution")
    for k in QUANTILES:
        if not (0 < row["wire_" + k] <= row[k] and row["release_" + k] <= row["lag_" + k] <= row[k]):
            raise ValueError("invalid latency bounds")


def worker_rows(groups, rate, rounds):
    yield "| Change | Baseline | Alternative | Median paired change | Improved pairs |"
    yield "|---|---:|---:|---:|---:|"
    for base, alt in [("one", "two"), ("one", "four"), ("four", "pinned")]:
        for key, title in [("cpu", "CPU ns/request"), ("p50_us", "p50 µs"), ("p99_us", "p99 µs"),
                           ("p999_us", "p99.9 µs"), ("wire_p999_us", "From send p99.9 µs")]:
            def values(label):
                return [sum(r["worker_ns"]) / (r["count"] + r["warm_count"]) if key == "cpu" else r[key]
                        for r in groups[rate, label]]
            yield compare(f"{base} → {alt}, {title}", values(base), values(alt), rounds)
    yield ""
    yield "| Server | Past end | Median drain (ms) |"
    yield "|---|---:|---:|"
    for label in paced_workers.MODES:
        batch = groups[rate, label]
        late = sum(r["past_end"] for r in batch) / sum(r["count"] for r in batch)
        drain = median(r["drain_us"] for r in batch) / 1000
        yield f"| {label} | {late:.2%} | {drain:,.2f} |"


def trial_metrics(groups, rate, apps, pacers=False):
    for key, title in [("cpu_ns", "CPU ns/request"), ("p50_us", "p50 µs"), ("p99_us", "p99 µs"),
                       ("p999_us", "p99.9 µs"), ("release_p999_us", "Release p99.9 µs"),
                       ("lag_p999_us", "Send lag p99.9 µs"), ("wire_p999_us", "From send p99.9 µs")]:
        if pacers and key == "cpu_ns":
            continue
        def samples(app):
            return [r[key] / (r["count"] + r["warm_count"]) if key == "cpu_ns" else r[key]
                    for r in groups[rate, app]]
        yield title, list(map(samples, apps))


def trio_rows(groups, rate):
    yield "| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |"
    yield "|---|---:|---:|---:|---:|---:|"
    for title, columns in trial_metrics(groups, rate, TRIO):
        values = [f"{median(col):,.2f}" for col in columns]
        for baseline in columns[:2]:
            if min(baseline) <= 0:
                values.append("n/a")
                continue
            ratios = [c / b for b, c in zip(baseline, columns[2])]
            values.append(f"{median(ratios)-1:+.1%} ({sum(r < 1 for r in ratios)}/{len(ratios)})")
        yield f"| {title} | " + " | ".join(values) + " |"


def render(data):
    opts = data["options"]
    pacers = opts.get("compare_pacer", False)
    paired = bool(opts.get("candidate"))
    trio = bool(opts.get("intermediate"))
    workers = data.get("experiment") == "paced-workers"
    if workers:
        apps = paced_workers.MODES
        orders = paced_workers.schedule(opts["rounds"], opts["rates"])
    else:
        apps = TRIO if trio else PACERS if pacers else PAIR if paired else SERVERS
        orders = schedule(opts["rounds"], opts["rates"], paired, pacers, trio)
    check_hashes(data, ("Akashi", "Rust") if pacers or workers else (*apps, "Rust"))
    validate(opts, data["cores"])
    rounds = opts["rounds"]
    rows = data["trials"]
    if [(r["round"], r["rate"], r["app"]) for r in rows] != list(orders):
        raise ValueError("invalid trial rotation")
    groups = defaultdict(list)
    for row in rows:
        audit(row, opts)
        if workers:
            expected = paced_workers.masks(row["app"], cpu_list(opts["cpu"]))
            if (row["server_masks"] != expected or len(row["worker_ns"]) != len(expected)
                    or any(type(ns) is not int or ns <= 0 for ns in row["worker_ns"])):
                raise ValueError("invalid worker measurements")
        if "pacer_cpu" in opts:
            audit_tail(row, opts)
        groups[row["rate"], row["app"]].append(row)
    loads = [row["load1"] for row in rows]
    lines = [f'{sum(r["count"] for r in rows):,} measured responses in {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.']
    for rate in opts["rates"]:
        lines.extend(["", f"#### {rate:,} scheduled requests per second", ""])
        if workers:
            lines.extend(worker_rows(groups, rate, rounds))
        elif trio:
            lines.extend(trio_rows(groups, rate))
        elif paired or pacers:
            headings = "Shared | Split" if pacers else "Default | Recheck"
            if opts.get("baseline"):
                headings = "Baseline | Candidate"
            lines.extend([f"| Metric | {headings} | Median paired change | Improved pairs |",
                          "|---|---:|---:|---:|---:|"])
            for title, columns in trial_metrics(groups, rate, apps, pacers):
                lines.append(compare(title, *columns, rounds))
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
        if "pacer_cpu" in opts:
            lines.extend(breakdown(groups, rate, apps))
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
