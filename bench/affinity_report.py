"""Report same-build variation separately from matched pinning effects."""
import argparse
from collections import defaultdict
import json
from math import sqrt
from pathlib import Path
from statistics import median

import affinity
import affinity_trace
from driver_report import rate, single
from duel_report import comparison


def triples(rows):
    by_round = defaultdict(dict)
    for row in rows:
        by_round[row["round"], row["core"], row["app"]][row["mode"]] = row
    return [tuple(group[key] for key in affinity.MODES) for group in by_round.values()]


def relative(groups, metric, higher):
    baseline, changes, spreads, wins = [], [], [], 0
    for control, repeat, pinned in groups:
        a, b, p = map(metric, (control, repeat, pinned))
        baseline.append(sqrt(a*b))
        changes.append(p/baseline[-1]-1)
        spreads.append(max(a, b)/min(a, b)-1)
        wins += p > max(a, b) if higher else p < min(a, b)
    return median(baseline), median(changes), median(spreads), wins


def timing(data):
    yield "| Server | CPU | Metric | Pool | Pinned | Change | Repeat gap | Beats both |"
    yield "|---|---:|---|---:|---:|---:|---:|---:|"
    for name in affinity.SERVERS:
        for core, _ in data["groups"]:
            rows = [r for r in data["trials"] if r["app"] == name and r["core"] == core]
            groups = triples(rows)
            for label, f, higher, fmt in (("POSTs/s", rate, True, ",.0f"), ("p99 (ms)", single, False, ".3f"),
                                          ("CPU ns/POST", lambda r: r["cpu_ns"]/r["count"], False, ",.0f")):
                base, change, noise, wins = relative(groups, f, higher)
                pinned = median(f(p) for _, _, p in groups)
                yield (f"| {name} | {core} | {label} | {base:{fmt}} | {pinned:{fmt}} | "
                       f"{change:+.1%} | {noise:.1%} | {wins}/{len(groups)} |")


def paired(data):
    yield "| Client | Metric | Akashi | Ohkami | Paired change | Akashi wins |"
    yield "|---|---|---:|---:|---:|---:|"
    for mode in ("pool", "pinned"):
        rows = [r for r in data["trials"] if (r["mode"] == "pinned") == (mode == "pinned")]
        for label, f, higher, fmt in (("POSTs/s", rate, True, ",.0f"), ("p99 (ms)", single, False, ".3f")):
            a, b, change, wins = comparison(rows, f, higher)
            yield f"| {mode} | {label} | {a:{fmt}} | {b:{fmt}} | {change:+.1%} | {wins} |"


def traces(data):
    cells = [(name, mode, [r for r in data["trials"] if r["app"] == name and r["mode"] == mode])
             for name in affinity.SERVERS for mode in ("pool", "pinned")]
    yield "| Server | Client | POSTs | Write p50 (µs) | Write p99 (µs) | Tail POSTs | Earlier writes | Arrival to poll |"
    yield "|---|---|---:|---:|---:|---:|---:|---:|"
    for name, mode, rows in cells:
        total = sum(r["total_ns"] for r in rows)
        count = sum(r["client"]["count"] for r in rows)
        n = sum(r["n"] for r in rows)
        p50, p99 = (median(r["writes"][k] for r in rows)/1000 for k in ("p50", "p99"))
        earlier = sum(r["prior_write_ns"] for r in rows)/total
        poll = sum(r["to_poll_ns"] for r in rows)/total
        yield f"| {name} | {mode} | {count:,} | {p50:.3f} | {p99:.3f} | {n:,} | {earlier:.1%} | {poll:.1%} |"
    yield ""
    yield "| Server | Client | Before notice | Notice to poll | Unmarked | Pool off CPU before notice | Poll worker off CPU after notice |"
    yield "|---|---|---:|---:|---:|---:|---:|"
    for name, mode, rows in cells:
        total = sum(r["to_poll_ns"] for r in rows)
        def share(*keys):
            return sum(r["wake"][k] for k in keys for r in rows)/total if total else 0
        yield (f'| {name} | {mode} | {share("notice"):.1%} | {share("queue"):.1%} | {share("unmarked"):.1%} | '
               f'{share("pool_preempt", "pool_other"):.1%} | {share("preempt", "other"):.1%} |')


def tables(folder):
    main = json.loads((folder / "trials.json").read_text())
    trace = json.loads((folder / "probes.json").read_text())
    affinity_trace.validate(main, trace)
    for section in (timing(main), paired(main), traces(trace)):
        yield "\n".join(section)


def plot(rows):
    """Keep both repeated measurements visible in each Akashi round."""
    groups = sorted(triples([r for r in rows if r["app"] == "Akashi"]),
                    key=lambda g: (-int(g[0]["core"]), g[0]["round"]))
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 480" font-family="sans-serif" fill="#17324a">',
           '<title>Akashi with pooled and pinned load workers</title>',
           '<rect width="920" height="480" fill="#fff"/>',
           '<text x="28" y="35" font-size="22" font-weight="bold">Akashi · 32 single POSTs in flight</text>',
           '<path d="M522 29h38" stroke="#69859b" stroke-width="4"/>',
           '<text x="571" y="35" font-size="15">Two pool runs</text>',
           '<circle cx="735" cy="29" r="6" fill="#b54316"/>',
           '<text x="750" y="35" font-size="15">Pinned</text>',
           '<rect x="12" y="269" width="896" height="166" rx="5" fill="#f1f6f8"/>',
           '<text x="28" y="86" font-size="14">CPU / round</text>']
    for i, (r, _, _) in enumerate(groups):
        y = 114 + i*27 + (9 if i >= 6 else 0)
        svg.append(f'<text x="86" y="{y+5}" text-anchor="end" font-size="14">{int(r["core"])} / {r["round"]}</text>')
    for origin, title, metric in ((146, "Thousand POSTs/s · higher is better", lambda r: rate(r)/1000),
                                  (555, "p99 in ms · lower is better", single)):
        svg.append(f'<text x="{origin}" y="80" font-size="16" font-weight="bold">{title}</text>')
        high = max(metric(r) for group in groups for r in group)
        step = next(v*10**e for e in range(-6, 10) for v in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8) if 5*v*10**e >= high)
        for i in range(6):
            x = origin+i*65
            svg.append(f'<path d="M{x} 95V435" stroke="#d2dee6"/>')
            svg.append(f'<text x="{x}" y="459" text-anchor="middle" font-size="14">{i*step:g}</text>')
        for i, group in enumerate(groups):
            y = 114 + i*27 + (9 if i >= 6 else 0)
            a, b, p = [origin+65*metric(r)/step for r in group]
            svg.append(f'<path d="M{a:.2f} {y}H{b:.2f}" stroke="#69859b" stroke-width="4"/>')
            for x in (a, b):
                svg.append(f'<circle cx="{x:.2f}" cy="{y}" r="4" fill="#526e85"/>')
            svg.append(f'<circle cx="{p:.2f}" cy="{y}" r="5.8" fill="#b54316" stroke="white"/>')
    return "\n".join([*svg, "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    print("\n\n".join(tables(args.folder)))
    if args.chart:
        args.chart.write_text(plot(json.loads((args.folder / "trials.json").read_text())["trials"]))
