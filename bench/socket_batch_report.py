"""Reconcile the depth sweep, untimed probes and fixed-size batch controls."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from saturation_report import full_rate
from socket_batch import DEPTHS, validate
from socket_batch_build import BUDGETS
import socket_batch_control as control
import socket_batch_probe as probe

LABELS = {"stock": "8 KiB", "wide": "9 KiB"}


def total(row):
    return row["count"] + row.get("warm_count", 0)


def cost(row):
    return row["cpu_ns"] / total(row)


def wait(row):
    return row["wait_ns"] / total(row)


def calls(row):
    return row["syscr"] / total(row)


def throughput(row):
    return full_rate(row) if "window" in row else row["count"] * 1e9 / row["elapsed_ns"]


def latency(row):
    return row["p999_us"] / 1000 if "window" in row else row["batch_p99_ns"] / 1e6


def index(rows):
    groups = defaultdict(dict)
    for r in rows:
        key = r["app"], r.get("window", r.get("depth"))
        pair = r["round"], r["core"]
        if pair in groups[key]:
            raise ValueError("duplicate group member")
        groups[key][pair] = r
    return groups


def change(a, b, metric, higher=False):
    if not a or a.keys() != b.keys():
        raise ValueError("unmatched CPU or round")
    ratios = [metric(b[k]) / metric(row) for k, row in a.items()]
    wins = sum(x > 1 if higher else x < 1 for x in ratios)
    return f"{median(ratios)-1:+.1%} ({wins}/{len(ratios)})"


def comparisons(groups, depths, tail):
    yield f"| Comparison | Throughput | {tail} | CPU/req | Read calls/req |"
    yield "|---|---:|---:|---:|---:|"

    def line(label, left, right):
        a, b = groups[left], groups[right]
        return (f"| {label} | {change(a, b, throughput, True)} | {change(a, b, latency)} | "
                f"{change(a, b, cost)} | {change(a, b, calls)} |")

    for d in depths:
        yield line(f"Depth {d}, 9 vs. 8 KiB", ("stock", d), ("wide", d))
    if depths == DEPTHS:
        for name, label in LABELS.items():
            for d in depths[1:]:
                yield line(f"{label}, depth {d} vs. 8", (name, 8), (name, d))


def detail(groups, depths, cores, tail):
    yield f"| CPU | Depth | Buffer | Responses/s | {tail} ms | CPU ns/req | Runnable wait ns/req | Read calls/1k |"
    yield "|---:|---:|---|---:|---:|---:|---:|---:|"
    for core, _ in cores:
        for depth in depths:
            for name, label in LABELS.items():
                rows = [r for r in groups[name, depth].values() if r["core"] == core]
                rate, ms, cpu, waiting, reads = (median(map(metric, rows)) for metric in
                                                  (throughput, latency, cost, wait, calls))
                yield (f"| {core} | {depth} | {label} | {rate:,.0f} | {ms:,.3f} | "
                       f"{cpu:,.0f} | {waiting:,.0f} | {1000*reads:,.1f} |")


def fixed(rows):
    yield "| CPU | Batch | Buffer | POSTs | Reads | Writes | POSTs/read | Replies/write |"
    yield "|---:|---:|---|---:|---:|---:|---:|---:|"
    for r in rows:
        n, reads, writes = r["count"], sum(r["reads"]), r["writes"]
        yield (f'| {r["core"]} | {r["depth"]} | {LABELS[r["app"]]} | {n:,} | {reads:,} | '
               f'{writes:,} | {n/reads:.2f} | {n/writes:.2f} |')


def sliding(rows, cores):
    groups = index(rows)
    yield "| CPU | Depth | Buffer | POSTs/read | Replies/write | POSTs in multi-request reads | POSTs in reads completing ≥ 8 |"
    yield "|---:|---:|---|---:|---:|---:|---:|"
    for core, _ in cores:
        for d in DEPTHS:
            for name, label in LABELS.items():
                members = [r for r in groups[name, d].values() if r["core"] == core]
                n = sum(r["count"] for r in members)
                reads = [sum(bin_counts) for bin_counts in zip(*(r["reads"] for r in members), strict=True)]
                writes = sum(r["writes"] for r in members)
                large = sum(i*v for i, v in enumerate(reads) if i >= 8)
                yield (f"| {core} | {d} | {label} | {n/sum(reads):.2f} | {n/writes:.2f} | "
                       f"{1-reads[1]/n:.1%} | {large/n:.1%} |")


def tables(timing, counts, batches):
    validate(timing)
    probe.audit(timing, counts)
    control.audit(timing, batches)
    groups, closed = index(timing["trials"]), index(batches["trials"])
    cores = timing["groups"]
    sections = [comparisons(groups, DEPTHS, "Scheduled p99.9"), detail(groups, DEPTHS, cores, "Scheduled p99.9"),
                sliding(counts["sliding"], cores), fixed(counts["fixed"]),
                comparisons(closed, (7, 8), "Batch p99"), detail(closed, (7, 8), cores, "Batch p99")]
    return ["\n".join(lines) for lines in sections]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    inputs = [json.loads((args.directory / f"{name}.json").read_text()) for name in ("trials", "probes", "control")]
    print("\n\n".join(tables(*inputs)))
