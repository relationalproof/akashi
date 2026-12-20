"""Replay exact per-socket traffic shares and compare 9 KiB to both 8 KiB controls."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from statistics import median

from mixed import NAMES, SHARES, audit

ORDER = sorted(SHARES)
LABELS = {"stock": "8 KiB", "repeat": "8 KiB repeat", "wide": "9 KiB"}


def rate(row):
    return 1e9 * row["count"] / row["elapsed_ns"]


def cost(row):
    return row["cpu_ns"] / row["count"]


def reads(row):
    return row["syscr"] / row["count"]


def wait(row):
    return row["wait_ns"] / row["count"]


def by_cell(data):
    audit(data)
    cells = defaultdict(lambda: defaultdict(dict))
    for r in data["trials"]:
        cells[r["percent"], r["core"]][r["app"]][r["round"]] = r
    return cells


def ratios(before, after, metric):
    if before.keys() != after.keys() or len(before) != 6:
        raise ValueError("expected six matched rounds")
    return [metric(after[key]) / metric(row) for key, row in before.items()]


@dataclass(frozen=True)
class Finding:
    throughput: float
    wins: int
    cpu: float
    calls: float
    p99: float
    p999: float

    def misses(self):
        reasons = []
        if self.throughput < 1.05:
            reasons.append("gain")
        if self.wins < 5:
            reasons.append("wins")
        if self.p99 > 1.05:
            reasons.append("p99")
        if self.p999 > 1.05:
            reasons.append("p99.9")
        return reasons


def compare(before, after):
    speed = ratios(before, after, rate)

    def tail(field):
        def middle(rows, key):
            return median(r[key][field] for r in rows.values())
        return max(middle(after, key) / middle(before, key)
                   for key in ("single", "batch") if next(iter(before.values()))[key])

    return Finding(median(speed), sum(r > 1 for r in speed), median(ratios(before, after, cost)),
                   median(ratios(before, after, reads)), tail("p99_ns"), tail("p999_ns"))


def assess(cell):
    # Keep the less favorable result for every condition, even if the
    # limiting reference changes between metrics or latency classes.
    baseline = median(ratios(cell["stock"], cell["repeat"], rate))
    a, b = [compare(cell[name], cell["wide"]) for name in ("stock", "repeat")]
    worst = Finding(min(a.throughput, b.throughput), min(a.wins, b.wins),
                    max(a.cpu, b.cpu), max(a.calls, b.calls), max(a.p99, b.p99), max(a.p999, b.p999))
    misses = worst.misses()
    if not 0.95 <= baseline <= 1.05:
        misses.append("control")
    return baseline, worst, misses


def threshold(passed):
    first = None
    for share in reversed(ORDER):
        if not passed.get(share, False):
            break
        first = share
    return first


def decisions(cells, groups):
    yield "| Batched | CPU | 8 KiB repeat | Gain | Faster | CPU/req | Reads/req | Worst p99 | Worst p99.9 | Missed checks |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"
    passed = {}
    for share in ORDER:
        passed[share] = True
        for core, _ in groups:
            baseline, result, misses = assess(cells[share, core])
            passed[share] &= not misses
            yield (f"| {share}% | {core} | {baseline-1:+.2%} | {result.throughput-1:+.2%} | {result.wins}/6 | "
                   f"{result.cpu-1:+.2%} | {result.calls-1:+.2%} | {result.p99-1:+.2%} | "
                   f"{result.p999-1:+.2%} | {', '.join(misses) or 'Pass'} |")
    yield ""
    point = threshold(passed)
    yield ("No tested share qualified through 100%." if point is None else
           f"The lowest qualifying share through 100% was {point}%.")


def details(cells, core):
    yield "| Batched | Build | POSTs/s | CPU ns/req | Runnable wait ns/req | Reads/1k | Single p99 | Single p99.9 | Batch p99 | Batch p99.9 |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    for share in ORDER:
        for name in NAMES:
            rows = list(cells[share, core][name].values())
            throughput, cpu, waiting, calls = (median(map(metric, rows)) for metric in (rate, cost, wait, reads))
            tails = [f"{median(r[key][field] for r in rows)/1e6:.3f}" if rows[0][key] else "—"
                     for key in ("single", "batch") for field in ("p99_ns", "p999_ns")]
            yield (f"| {share}% | {LABELS[name]} | {throughput:,.0f} | {cpu:,.0f} | {waiting:,.0f} | "
                   f"{1000*calls:,.2f} | " + " | ".join(tails) + " |")


def tables(data):
    cells = by_cell(data)
    groups = data["groups"]
    rows = data["trials"]
    loads = [r["load1"] for r in rows]
    n = sum(r["count"] for r in rows)
    minimum = [min(sum(r[k]["socket_batches"]) for r in rows if r[k]) for k in ("single", "batch")]
    overview = (f'{n:,} measured replies in {len(rows)} trials. Host load at trial start ranged from '
                f'{min(loads):.1f} to {max(loads):.1f}. The smallest nonempty samples contained '
                f'{minimum[0]:,} single writes and {minimum[1]:,} batch writes.')
    return [overview, "\n".join(decisions(cells, groups)),
            *("\n".join(details(cells, core)) for core, _ in groups)]


def chart(data):
    """Plot separate trial medians for the three builds and both CPU placements."""
    from math import ceil, floor, log10

    cells = by_cell(data)
    points = {}
    for (p, core), group in cells.items():
        for name, rows in group.items():
            points[p, core, name, 0] = median(map(rate, rows.values()))/1000
            for metric, key in enumerate(("single", "batch"), 1):
                if next(iter(rows.values()))[key]:
                    points[p, core, name, metric] = median(r[key]["p999_ns"] for r in rows.values())/1e6
    rates = [v for (*_, i), v in points.items() if not i]
    tails = [v for (*_, i), v in points.items() if i]
    limit = max(200, ceil(max(rates)/200)*200)
    lo = floor(log10(min(tails)))
    hi = max(lo + 1, ceil(log10(max(tails))))
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="788" viewBox="0 0 1080 788">',
           '<title>Throughput and class-specific p99.9 by share of requests sent in batches of eight</title>',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="DejaVu Sans, sans-serif" font-size="13" fill="#20374b">']

    def text(x, y, label, style=""):
        out.append(f'<text x="{x}" y="{y}" {style}>{label}</text>')

    def mark(x, y, name, title):
        shape = {"stock": '<circle r="4.2" fill="#12689a"/>',
                 "repeat": '<circle r="3.5" fill="white" stroke="#12689a" stroke-width="1.8"/>',
                 "wide": '<path d="M0 -5L5 0L0 5L-5 0Z" fill="#bf4909"/>'}[name]
        out.append(f'<g transform="translate({x:.2f} {y})"><title>{title}</title>{shape}</g>')

    center = 'text-anchor="middle"'
    text(23, 33, "Mixed single and batched POSTs", 'font-size="22" font-weight="bold"')
    for x, name in zip((682, 796, 953), NAMES):
        mark(x, 28, name, LABELS[name])
        text(x+12, 33, LABELS[name])
    text(23, 62, "Share counts individual requests sent in batches of eight. Each point is the median of six trials.")
    for j, (core, _) in enumerate(data["groups"]):
        top = 101 + j*330
        text(23, top, f"CPU {core}", 'font-weight="bold" font-size="16"')
        for k in range(len(ORDER)):
            if k % 2 == 0:
                out.append(f'<rect x="15" y="{top+40+34*k}" width="1048" height="34" fill="#f1f6fa"/>')
            text(78, top+62+34*k, f"{ORDER[k]}%", 'text-anchor="end"')
        for i, title in enumerate(("Throughput (k POSTs/s)", "Single p99.9 (ms)", "Batch p99.9 (ms)")):
            left = 120 + 326*i
            text(left+132, top, title, center+' font-weight="bold" font-size="15"')
            ticks = [limit*k/4 for k in range(5)]
            if i:
                scale = (1, 2, 5) if hi - lo <= 2 else (1,)
                ticks = [m*10**k for k in range(lo, hi) for m in scale] + [10**hi]

            def position(v):
                return left + 264*((log10(v)-lo)/(hi-lo) if i else v/limit)

            for v in ticks:
                x = position(v)
                text(x, top+25, f"{v:g}", center)
                out.append(f'<path d="M{x} {top+40}v272" stroke="#cbd8e2"/>')
            for k, percent in enumerate(ORDER):
                y = top+57+34*k
                if (percent, core, "stock", i) not in points:
                    text(left+132, y+4, "No samples", center+' fill="#617385"')
                    continue
                for offset, name in zip((-9, 0, 9), NAMES):
                    v = points[percent, core, name, i]
                    label = f"CPU {core}, {percent}% batched, {LABELS[name]}, {title} {v:.3f}"
                    mark(position(v), y+offset, name, label)
    text(23, 773, "Higher throughput and lower latency are better. Both latency panels use the same logarithmic scale.")
    return "\n".join([*out, "</g>", "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--probes", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    print("\n\n".join(tables(data)))
    if args.probes:
        import mixed_probe
        print("\n" + mixed_probe.render(data, json.loads(args.probes.read_text())))
    if args.chart:
        args.chart.write_text(chart(data))
