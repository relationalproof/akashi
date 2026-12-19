"""Audit worker snapshots and report paired latency, CPU and load distribution."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from balance import BUILDS, WORKERS, schedule, validate, workload
from cost_report import check_hashes
from paced_report import audit, audit_tail, breakdown
from paired import compare


def distribution(owners, warm, count, lengths, rotate):
    # Each connection receives every nth scheduled request. Count whole payload
    # cycles directly, then replay only the remainder after the warmup offset.
    n = len(owners)
    if not n or n % len(lengths):
        raise ValueError("partial case cycle")
    requests = [0] * WORKERS
    volume = [0] * WORKERS
    for slot, owner in enumerate(owners):
        first = warm + (slot - warm) % n
        size = len(range(first, warm + count, n))
        requests[owner] += size
        if rotate:
            cycles, extra = divmod(size, len(lengths))
            start = slot + first // n
            volume[owner] += cycles * sum(lengths) + sum(lengths[(start+i) % len(lengths)] for i in range(extra))
        else:
            volume[owner] += size * lengths[slot % len(lengths)]
    return requests, volume


def metrics(row, opts, lengths):
    cpu = row["worker_ns"]
    tail = row["tail_by_worker"]
    if (len(cpu) != WORKERS or len(tail) != WORKERS or any(type(v) is not int or v <= 0 for v in cpu)
            or any(type(v) is not int or v < 0 for v in tail) or sum(tail) != row["tail999"]["count"]):
        raise ValueError("invalid worker measurements")
    audit(dict(row, cpu_ns=sum(cpu)), opts)
    audit_tail(row, opts)
    if len(row["owners"]) != opts["clients"] or set(row["owners"]) - set("0123"):
        raise ValueError("invalid owner map")
    owners = list(map(int, row["owners"]))
    requests, volume = distribution(owners, row["warm_count"], row["count"], lengths, opts["rotate_cases"])
    if sum(requests) != row["count"] or any(t > r for t, r in zip(tail, requests)):
        raise ValueError("invalid per-worker request counts")
    return dict(sockets=max(owners.count(i) for i in range(WORKERS)),
                request_share=100 * max(requests) / sum(requests), body_share=100 * max(volume) / sum(volume),
                tail_share=100 * max(tail) / sum(tail), cpu_share=100 * max(cpu) / sum(cpu),
                cost=sum(cpu) / (row["warm_count"] + row["count"]), **row)


def render(data):
    opts = data["options"]
    rows = data["trials"]
    check_hashes(data, (*BUILDS, "Rust"))
    validate(opts, data["cores"])
    orders = list(schedule(opts["rounds"], opts["rates"]))
    if [(r["round"], r["rate"], r["app"]) for r in rows] != orders:
        raise ValueError("unexpected trial rotation")
    lengths = [len(c["JSON"].encode()) + len(c["Body"].encode()) for c in workload()]
    groups = defaultdict(list)
    for row in rows:
        groups[row["rate"], row["app"]].append(metrics(row, opts, lengths))
    loads = [r["load1"] for r in rows]
    lines = [f'{sum(r["count"] for r in rows):,} measured responses in {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.']
    for rate in opts["rates"]:
        lines.extend(["", f"### {rate:,} scheduled requests per second", "",
                      "| Metric | Default | Least connections | Median paired change | Lower pairs |",
                      "|---|---:|---:|---:|---:|"])
        for key, name in [("sockets", "Most sockets"), ("request_share", "Peak request share (%)"),
                          ("body_share", "Peak body byte share (%)"), ("tail_share", "Peak tail share (%)"),
                          ("cpu_share", "Peak CPU share (%)"), ("cost", "Server CPU ns/request"),
                          ("p50_us", "p50 µs"), ("p99_us", "p99 µs"), ("p999_us", "p99.9 µs"),
                          ("wire_p999_us", "From send p99.9 µs")]:
            values = [[r[key] for r in groups[rate, app]] for app in BUILDS]
            lines.append(compare(name, *values, opts["rounds"]))
        lines.extend(breakdown(groups, rate, BUILDS))
        lines.extend(["", "| Build | Past end | Equal connection counts |", "|---|---:|---:|"])
        for name in BUILDS:
            trials = groups[rate, name]
            late = sum(r["past_end"] for r in trials) / sum(r["count"] for r in trials)
            equal = sum(r["sockets"] * WORKERS == opts["clients"] for r in trials)
            lines.append(f"| {name} | {late:.2%} | {equal}/{len(trials)} |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
