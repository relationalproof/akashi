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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    print("\n\n".join(tables(data)))
