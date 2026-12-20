"""Compare callback budgets to the same read size and display the separate traces."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from statistics import median

from mixed_report import cost, rate, wait
from turn_trace import MIXES, validate
from turns import BUILDS, SHARES, audit

LABELS = {"stock": "8 KiB", "wide": "9 KiB", "four": "9 KiB / 4", "two": "9 KiB / 2"}


def cells(data):
    audit(data)
    groups = defaultdict(lambda: defaultdict(dict))
    for r in data["trials"]:
        groups[r["percent"], r["core"]][r["app"]][r["round"]] = r
    return groups


@dataclass(frozen=True)
class Result:
    throughput: float
    cpu: float
    single: float
    wins: int
    batch: float

    def passes(self):
        return self.single <= .95 and self.wins >= 3 and self.throughput >= .95 and self.batch <= 1.05


def compare(base, candidate):
    if base.keys() != candidate.keys() or len(base) != 4:
        raise ValueError("expected four matched rounds")

    def ratios(metric):
        return [metric(candidate[i])/metric(base[i]) for i in base]

    single = ratios(lambda r: r["single"]["p999_ns"])
    batch = ratios(lambda r: r["batch"]["p999_ns"])
    return Result(median(ratios(rate)), median(ratios(cost)), median(single), sum(x < 1 for x in single),
                  median(batch))


def paired(groups, cores):
    yield "| Batched | CPU | Budget | POSTs/s | CPU/req | Single p99.9 | Wins | Batch p99.9 | Pass |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---|"
    for p in MIXES:
        for core, _ in cores:
            group = groups[p, core]
            for name in ("four", "two"):
                a = compare(group["wide"], group[name])
                yield (f'| {p}% | {core} | {BUILDS[name][1]} | {a.throughput-1:+.1%} | {a.cpu-1:+.1%} | '
                       f'{a.single-1:+.1%} | {a.wins}/4 | {a.batch-1:+.1%} | {"Yes" if a.passes() else "No"} |')


def details(groups, core):
    yield "| Batched | Build | POSTs/s | CPU ns/req | Wait ns/req | Single p99 | Single p99.9 | Batch p99 | Batch p99.9 |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|---:|"
    for p in sorted(SHARES):
        for name, label in LABELS.items():
            rows = list(groups[p, core][name].values())
            speed, cpu, delay = (median(map(f, rows)) for f in (rate, cost, wait))
            tails = [f"{median(r[k][field] for r in rows)/1e6:.3f}" if rows[0][k] else "—"
                     for k in ("single", "batch") for field in ("p99_ns", "p999_ns")]
            yield (f"| {p}% | {label} | {speed:,.0f} | {cpu:,.0f} | {delay:,.0f} | "
                   + " | ".join(tails) + " |")


def callbacks(rows):
    yield "| Build | Requests completed | Callbacks | Mean CPU µs/callback | CPU µs/request |"
    yield "|---|---:|---:|---:|---:|"
    for name, label in LABELS.items():
        for n in range(9):
            bins = [r["cpu"][str(n)] for r in rows if r["app"] == name and str(n) in r["cpu"]]
            if not bins:
                continue
            count = sum(b["n"] for b in bins)
            mean = sum(b["total"] for b in bins) / count / 1000
            value = f"{mean/n:.3f}" if n else "—"
            yield f"| {label} | {n} | {count:,} | {mean:.3f} | {value} |"


def delays(rows):
    yield "| Batched | CPU | Build | Resumed | Singles behind batches | Mean prior batch CPU | All p99 | Clear p99 | Behind p99 |"
    yield "|---:|---:|---|---:|---:|---:|---:|---:|---:|"
    for r in rows:
        d, prior = r["delay"], r["preceding"]
        share = d["behind"]["n"] / d["all"]["n"]
        yield (f'| {r["percent"]}% | {r["core"]} | {LABELS[r["app"]]} | {r["resumed"]:,} | {share:.1%} | '
               f'{prior["total"]/prior["n"]/1000:.2f} | {d["all"]["p99"]/1000:.2f} | '
               f'{d["clear"]["p99"]/1000:.2f} | {d["behind"]["p99"]/1000:.2f} |')


def chart(data):
    from math import ceil

    groups = cells(data)
    results = []
    for p in MIXES:
        for core, _ in data["groups"]:
            group = groups[p, core]
            for name in ("four", "two"):
                results.append((p, core, BUILDS[name][1], compare(group["wide"], group[name])))
    fields = ("single", "throughput", "batch")
    scale = max(10, 10 * ceil(max(abs(getattr(r, f)-1) for *_, r in results for f in fields)*10))
    height = 158 + len(results)*32
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 {height}" '
           'font-family="DejaVu Sans, sans-serif" font-size="14" fill="#1c3049">',
           '<title>Median paired changes against uncapped 9 KiB dispatch</title>',
           '<rect width="100%" height="100%" rx="12" fill="#f9fafc"/>',
           '<text x="24" y="34" font-size="21" font-weight="bold">Limiting requests per callback</text>',
           '<text x="24" y="58">Median change vs. uncapped 9 KiB across four rounds. '
           'Each column spans −{0}% to +{0}%.</text>'.format(scale)]
    for i, (p, core, budget, result) in enumerate(results):
        y = 110 + i*32
        if i % 4 < 2:
            svg.append(f'<rect x="16" y="{y}" width="948" height="32" fill="#edf1f6"/>')
        for x, label in zip((57, 130, 195), (f"{p}%", core, budget)):
            svg.append(f'<text x="{x}" y="{y+21}" text-anchor="middle">{label}</text>')
        for x, field in zip((350, 595, 840), fields):
            change = getattr(result, field)-1
            width = abs(change)*6300/scale
            fill = "#087569" if (change > 0) == (field == "throughput") else "#bb5026"
            start = x if change >= 0 else x-width
            anchor, offset = ("start", width+5) if change >= 0 else ("end", -width-5)
            svg.append(f'<rect x="{start:.2f}" y="{y+9}" width="{width:.2f}" height="14" fill="{fill}"/>')
            svg.append(f'<text x="{x+offset:.2f}" y="{y+21}" text-anchor="{anchor}">{change:+.1%}</text>')
    for x, title in zip((57, 130, 195, 350, 595, 840),
                        ("Batched", "CPU", "Cap", "Single p99.9", "POSTs/s", "Batch p99.9")):
        svg.append(f'<text x="{x}" y="94" text-anchor="middle" font-weight="bold">{title}</text>')
        if x > 200:
            svg.append(f'<path d="M{x} 108 V{height-48}" stroke="#77899a"/>')
    svg.extend([f'<text x="24" y="{height-17}" fill="#087569">Teal indicates improvement.</text>',
                f'<text x="254" y="{height-17}" fill="#a6451a">Orange indicates regression.</text>',
                f'<text x="510" y="{height-17}">Lower latency and higher throughput are better.</text>',
                '</svg>'])
    return "\n".join(svg) + "\n"


def tables(data, trace):
    validate(data, trace)
    groups = cells(data)
    rows, probes = data["trials"], trace["observations"]
    loads = [r["load1"] for r in rows]
    count = sum(r["count"] for r in rows)
    calls = sum(v["n"] for r in probes for v in r["cpu"].values())
    requests = sum(r["client"]["count"] for r in probes)
    ties = sum(r["zero_cpu"] for r in probes)
    summary = (f'{count:,} measured responses in {len(rows)} timing trials. Host load at trial start '
               f'ranged from {min(loads):.1f} to {max(loads):.1f}. The {len(probes)} separate traces '
               f'covered {requests:,} responses in {calls:,} client callbacks. '
               f'Thread CPU timestamps tied in {ties:,} callbacks ({ties/calls:.3%}).')
    sections = [paired(groups, data["groups"]), callbacks(probes), delays(probes),
                *(details(groups, core) for core, _ in data["groups"])]
    return [summary, *("\n".join(lines) for lines in sections)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    inputs = [json.loads((args.directory / f"{n}.json").read_text()) for n in ("trials", "observations")]
    print("\n\n".join(tables(*inputs)))
    if args.chart:
        args.chart.write_text(chart(inputs[0]))
