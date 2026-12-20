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
    delta = median(ratios) - 1
    value = "≈0%" if abs(delta) < 0.0005 else f"{delta:+.1%}"
    return f"{value} ({wins}/{len(ratios)})"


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


def chart(timing):
    from math import ceil, floor, log10

    validate(timing)
    rows = timing["trials"]
    xmin = floor(log10(max(1, min(map(wait, rows)))))
    xmax = max(xmin+1, ceil(log10(max(1, max(map(wait, rows))))))

    def position(ns):
        return 420 * (log10(max(1, ns))-xmin)/(xmax-xmin)

    lo = floor(log10(min(map(latency, rows))))
    hi = max(lo+1, ceil(log10(max(map(latency, rows)))))
    ymax = max(100, ceil(max(map(calls, rows))*10)*100)
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1060 480" width="1060" height="480">',
        '<title>Runnable wait, scheduled latency and read calls at 400,000 POSTs per second</title>',
        '<rect width="100%" height="100%" fill="white"/>',
        '<g font-family="DejaVu Sans, sans-serif" font-size="13" fill="#20374b">',
    ]

    def text(x, y, label, attrs=""):
        parts.append(f'<text x="{x}" y="{y}" {attrs}>{label}</text>')

    def mark(x, y, app, depth, label):
        color = "#00766d" if app == "stock" else "#b74912"
        shape = {8: '<circle r="5.5"/>', 16: '<rect x="-5" y="-5" width="10" height="10"/>',
                 32: '<path d="M0 -7L6 5H-6Z"/>'}[depth]
        parts.append(f'<g transform="translate({x:.2f} {y:.2f})" fill="{color}" fill-opacity=".85" '
                     f'stroke="white" stroke-width=".8"><title>{label}</title>{shape}</g>')

    text(23, 32, "400,000 scheduled POSTs/s", 'font-size="22" font-weight="bold"')
    for i, app in enumerate(BUDGETS):
        for j, depth in enumerate(DEPTHS):
            x = 406 + 333*i + 95*j
            mark(x, 25, app, depth, f"{LABELS[app]}, depth {depth}")
            text(x+11, 30, f'{LABELS[app]} ×{depth}')
    text(23, 62, "Each point represents one five-second run. Color indicates the read budget and shape indicates pipeline depth.")
    for i, heading in enumerate(("Scheduled p99.9 in ms (log scale)", "Server read calls per 1,000 requests")):
        left = 72 + 522*i
        text(left, 102, heading, 'font-size="16" font-weight="bold"')
        ticks = ([10**j for j in range(lo, hi+1)] if not i else [ymax*j/5 for j in range(6)])
        for value in ticks:
            y = 393 - 265*((log10(value)-lo)/(hi-lo) if not i else value/ymax)
            parts.append(f'<path d="M{left} {y}h420" stroke="#ccd9e1"/>')
            text(left-10, y+5, f"{value:g}", 'text-anchor="end"')
        for j in range(xmin, xmax+1):
            x = left + position(10**j)
            parts.append(f'<path d="M{x} 128v265" stroke="#e1e9f0"/>')
            text(x, 417, f"{10**j:,}", 'text-anchor="middle"')
        text(left+210, 451, "Server runnable wait in ns/request (log scale)", 'text-anchor="middle"')
        for r in rows:
            frac = 1000*calls(r)/ymax if i else (log10(latency(r))-lo)/(hi-lo)
            label = (f'{LABELS[r["app"]]}, depth {r["window"]}, CPU {r["core"]}, round {r["round"]}, '
                     f'{wait(r):.1f} ns wait/request, {latency(r):,.2f} ms p99.9, {1000*calls(r):.1f} reads/1k')
            mark(left + position(wait(r)), 393 - 265*frac, r["app"], r["window"], label)
    return "\n".join([*parts, "</g>", "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    inputs = [json.loads((args.directory / f"{name}.json").read_text()) for name in ("trials", "probes", "control")]
    print("\n\n".join(tables(*inputs)))
    if args.chart:
        args.chart.write_text(chart(inputs[0]))
