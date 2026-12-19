"""Verify matched server windows and report latency, throughput and CPU time."""
import argparse
import json
from pathlib import Path
from statistics import median

from pipeline import eligible
from saturation import overloaded
from saturation_report import full_rate
from window_cross import APPS, CELLS, DEPTHS, RATES, audit
from windows_report import cpu


def preflight(probes):
    yield "| Server | Depth 1 | Depth 4 | Depth 8 |"
    yield "|---|---:|---:|---:|"
    for app in APPS:
        cells = []
        for depth in DEPTHS:
            attempts = probes[app][str(depth)]
            cells.append(f'{sum(r["completed"] == depth for r in attempts)}/{len(attempts)}')
        yield f"| {app} | " + " | ".join(cells) + " |"


def match(groups, metric, higher=False):
    # Each column has the same core/round order. Compare against the
    # best peer in that specific round, which can change between trials.
    others = [rows for name, rows in groups.items() if name != "Akashi"]
    ratios = []
    for ref, *peers in zip(groups["Akashi"], *others, strict=True):
        best = (max if higher else min)(map(metric, peers))
        ratios.append(metric(ref) / best)
    wins = sum(v > 1 if higher else v < 1 for v in ratios)
    return f"{median(ratios)-1:+.1%} | {wins}/{len(ratios)}"


def paired(groups):
    yield "| Offered/s | Depth | Servers | p99.9 change | Wins | Full/s change | Wins | CPU change | Wins |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    for rate, depth in CELLS:
        cell = groups[rate, depth]
        latency = match(cell, lambda r: r["p999_us"])
        yield (f"| {rate:,} | {depth} | {len(cell)} | {latency} | "
               f"{match(cell, full_rate, True)} | {match(cell, cpu)} |")


def details(groups, core):
    yield "| Offered/s | Depth | Server | p99 ms | p99.9 ms | Release p99.9 ms | Full/s | CPU ns/req | Pending | Overload |"
    yield "|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|"
    for rate, depth in CELLS:
        for name, rows in groups[rate, depth].items():
            trials = [r for r in rows if r["core"] == core]
            p99, p999, release = (median(r[k] for r in trials)/1000
                                  for k in ("p99_us", "p999_us", "release_p999_us"))
            pending = median(r["past_end"] / r["count"] for r in trials)
            yield (f"| {rate:,} | {depth} | {name} | {p99:,.2f} | {p999:,.2f} | {release:,.2f} | "
                   f"{median(map(full_rate, trials)):,.0f} | {median(map(cpu, trials)):,.0f} | "
                   f"{pending:.1%} | {sum(map(overloaded, trials))}/{len(trials)} |")


def group(data):
    audit(data)
    groups = {(r, d): {a: [] for a in eligible(data["probes"], d)} for r, d in CELLS}
    for row in data["trials"]:
        groups[row["rate"], row["window"]][row["app"]].append(row)
    return groups


def tables(data):
    groups = group(data)
    rows = data["trials"]
    loads = [r["load1"] for r in rows]
    summary = (f'{sum(r["count"] for r in rows):,} measured responses in {len(rows)} trials. '
               f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.')
    if data["resumed_after"]:
        summary += " Checkpoint resumes followed trials " + ", ".join(map(str, data["resumed_after"])) + "."
    sections = [preflight(data["probes"]), paired(groups)]
    sections.extend(details(groups, core) for core, _ in data["groups"])
    return [summary, *("\n".join(lines) for lines in sections)]


def chart(data):
    """Display the two CPU medians separately, with identical axes across rates."""
    from math import ceil, floor, log10

    groups = group(data)
    cores = [core for core, _ in data["groups"]]
    durations = [r["p999_us"] / 1000 for r in data["trials"]]
    lo, hi = floor(log10(min(durations))), ceil(log10(max(durations)))
    hi = max(hi, lo + 1)
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 990" role="img" aria-labelledby="title desc">',
        '<title id="title">Throughput and scheduled p99.9 on 64 sockets</title>',
        '<desc id="desc">Each mark is a median for one server CPU. Missing values indicate a failed preflight. '
        'The tables give the exact values.</desc>',
        '<rect width="1000" height="990" rx="10" fill="#f8fafc"/>',
        '<g font-family="DejaVu Sans, sans-serif" font-size="14" fill="#193149">',
        '<text x="24" y="33" font-weight="bold" font-size="21">64 persistent HTTP/1.1 connections</text>',
        '<text x="24" y="58">Medians by server CPU. Each request has its own scheduled arrival.</text>',
        '<circle cx="730" cy="33" r="5" fill="#00736c"/>',
        f'<text x="743" y="38">CPU {cores[0]}</text>',
        '<rect x="841" y="28" width="10" height="10" fill="#b74c11"/>',
        f'<text x="864" y="38">CPU {cores[1]}</text>',
        '<g font-weight="bold" text-anchor="middle">',
        '<text x="389" y="91">Responses/s with drain · higher is better</text>',
        '<text x="786" y="91">p99.9 in ms · lower is better</text>',
        '</g>',
    ]
    for i, rate in enumerate(RATES):
        base = 126 + 427*i
        lines.append(f'<text x="24" y="{base}" font-weight="bold">{rate:,} scheduled/s</text>')
        for j in range(3):
            y = base + 10 + 132*j
            lines.append(f'<rect x="13" y="{y}" width="974" height="22" fill="#dfebf0"/>')
            lines.append(f'<text x="24" y="{y+16}" font-weight="bold">Depth {DEPTHS[j]}</text>')
        axes = [(214 + v * 350 / max(RATES), f"{v//1000}k" if v else "0")
                for v in range(0, max(RATES)+1, 100000)]
        axes.extend((611 + 350*(p-lo)/(hi-lo), f"{10**p:g}") for p in range(lo, hi+1))
        for x, label in axes:
            lines.append(f'<text x="{x}" y="{base}" text-anchor="middle">{label}</text>')
            lines.append(f'<line x1="{x}" y1="{base+10}" x2="{x}" y2="{base+405}" stroke="#c3d2de"/>')
        for j, depth in enumerate(DEPTHS):
            cell = groups[rate, depth]
            for k, name in enumerate(APPS):
                y = base + 43 + 132*j + k*18
                weight = "bold" if name == "Akashi" else "normal"
                lines.append(f'<text x="24" y="{y+5}" font-weight="{weight}">{name}</text>')
                if name not in cell:
                    for x in (389, 786):
                        lines.append(f'<rect x="{x-44}" y="{y-8}" width="88" height="16" fill="#f8fafc"/>')
                        lines.append(f'<text x="{x}" y="{y+5}" text-anchor="middle" fill="#536779">Unranked</text>')
                    continue
                for c, core in enumerate(cores):
                    rows = [r for r in cell[name] if r["core"] == core]
                    full = median(map(full_rate, rows))
                    ms = median(r["p999_us"] for r in rows)/1000
                    for x, value in [(214 + 350*full/max(RATES), f"{full:,.0f} responses/s"),
                                     (611 + 350*(log10(ms)-lo)/(hi-lo), f"{ms:,.2f} ms")]:
                        title = f'<title>{name}, CPU {core}, depth {depth}, {value}</title>'
                        if c == 0:
                            lines.append(f'<circle cx="{x:.2f}" cy="{y-4}" r="3.8" fill="#00736c">{title}</circle>')
                        else:
                            lines.append(f'<rect x="{x-3.5:.2f}" y="{y+.5}" width="7" height="7" fill="#b74c11">{title}</rect>')
    lines.append('<text x="24" y="981" font-size="13">Latency uses a logarithmic scale. Unranked entries failed the pipeline check.</text>')
    return "\n".join([*lines, "</g>", "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    print("\n\n".join(tables(data)))
    if args.chart:
        args.chart.write_text(chart(data))
