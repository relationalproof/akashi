"""Audit paired trials and print Markdown tables for the single POST report."""
import argparse
import json
from pathlib import Path
from statistics import median

from driver_report import NAMES, rate, single
from drivers import DRIVERS
from duel import SERVERS
import duel_paced
import duel_trace


def comparison(rows, metric, higher=False):
    left, right = [], []
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        pair = {r["app"]: metric(r) for r in (a, b)}
        left.append(pair["Akashi"])
        right.append(pair["Ohkami"])
    ratios = [a/b for a, b in zip(left, right)]
    wins = sum(r > 1 if higher else r < 1 for r in ratios)
    return median(left), median(right), median(ratios)-1, f"{wins}/{len(ratios)}"


def closed(rows):
    yield "| Client | Metric | Akashi | Ohkami | Paired change | Akashi wins |"
    yield "|---|---|---:|---:|---:|---:|"
    for driver in (*DRIVERS, None):
        pairs = [r for r in rows if driver is None or r["driver"] == driver]
        label = NAMES.get(driver, "All")
        for metric, f, higher, fmt in (
            ("POSTs/s", rate, True, ",.0f"),
            ("p99 (ms)", single, False, ".3f"),
            ("Server CPU (ns/POST)", lambda r: r["cpu_ns"]/r["count"], False, ",.0f"),
        ):
            a, b, change, wins = comparison(pairs, f, higher)
            yield f"| {label} | {metric} | {a:{fmt}} | {b:{fmt}} | {change:+.1%} | {wins} |"


def paced(rows):
    yield "| Offered POSTs/s | p99 clock | Akashi (ms) | Ohkami (ms) | Paired change | Akashi wins |"
    yield "|---:|---|---:|---:|---:|---:|"
    for rate in duel_paced.RATES:
        pairs = [r for r in rows if r["rate"] == rate]
        for label, key in (("Due to finish", "p99_us"), ("Due to send", "lag_p99_us"), ("Send to finish", "wire_p99_us")):
            a, b, change, wins = comparison(pairs, lambda r: r[key]/1000)
            yield f"| {rate:,} | {label} | {a:.3f} | {b:.3f} | {change:+.1%} | {wins} |"


def phases(rows):
    by_app = [[r for r in rows if r["app"] == app] for app in SERVERS]
    yield "| Interval | Akashi median (ns) | Ohkami median (ns) | Akashi tail | Ohkami tail |"
    yield "|---|---:|---:|---:|---:|"
    labels = ("Send to read", "Socket read", "HTTP parsing", "Dispatch", "JSON handler",
              "Response preparation", "Write entry to TCP arrival", "TCP arrival to validation")
    for stage, label in zip(duel_trace.STAGES, labels, strict=True):
        times, shares = [], []
        for group in by_app:
            times.append(median(r["stages"][stage]["median_ns"] for r in group))
            shares.append(sum(r["stages"][stage]["wall"] for r in group)/sum(r["total_ns"] for r in group))
        yield f"| {label} | {times[0]:,.1f} | {times[1]:,.1f} | {shares[0]:.2%} | {shares[1]:.2%} |"
    yield ""
    yield "| Tail interval | Akashi | Ohkami |"
    yield "|---|---:|---:|"
    for label, key in (("Earlier requests before write", "prior_ns"), ("Earlier writes", "prior_write_ns"),
                       ("Worker preempted before read", "preempt"), ("Other worker switches before read", "other"),
                       ("TCP arrival to client poll", "to_poll_ns")):
        shares = []
        for group in by_app:
            value = sum(r[key] if key in r else r["stages"]["before_read"][key] for r in group)
            shares.append(value/sum(r["total_ns"] for r in group))
        yield f"| {label} | {shares[0]:.2%} | {shares[1]:.2%} |"


def tables(folder):
    timing, control, trace = (json.loads((folder / f"{f}.json").read_text()) for f in ("trials", "paced", "probes"))
    duel_paced.validate(timing, control)
    duel_trace.validate(timing, trace)
    for render, data in ((closed, timing), (paced, control), (phases, trace)):
        yield "\n".join(render(data["trials"]))


def chart(timing):
    """Plot matched changes. Positive values favor Akashi on both axes."""
    from math import ceil, floor
    rows = timing["trials"]
    dots = []
    for first, second in zip(rows[::2], rows[1::2], strict=True):
        a, b = sorted((first, second), key=lambda r: r["app"])
        x = 100*(rate(a)/rate(b)-1)
        y = 100*(1-single(a)/single(b))
        dots.append((x, y, a["driver"], a["round"], a["core"]))
    def ticks(values):
        low, high = min(*values, 0), max(*values, 0)
        step = max(10, 10*ceil((high-low)/70))
        return range(floor((low-2)/step)*step, ceil((high+2)/step)*step+1, step)
    xs, ys = ticks([d[0] for d in dots]), ticks([d[1] for d in dots])
    def px(x):
        return 94+720*(x-xs[0])/(xs[-1]-xs[0])
    def py(y):
        return 424-336*(y-ys[0])/(ys[-1]-ys[0])
    colors = {"tokio": "#234ab6", "blocking": "#b9460a", "epoll": "#008473"}
    def mark(driver, x, y, title):
        shape = {"tokio": '<circle r="6"/>', "blocking": '<rect x="-6" y="-6" width="12" height="12" rx="1"/>',
                 "epoll": '<path d="M0 -8 L8 6 H-8 Z"/>'}[driver]
        return (f'<g transform="translate({x:.2f} {y:.2f})" fill="{colors[driver]}" fill-opacity=".83" '
                f'stroke="white" stroke-width="1.2"><title>{title}</title>{shape}</g>')
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 500" font-family="sans-serif" fill="#18324a">',
             '<title>Single POSTs, Akashi relative to Ohkami</title>',
             '<rect width="860" height="500" fill="#fff"/>',
             '<text x="40" y="38" font-weight="bold" font-size="22">Akashi vs. Ohkami</text>',
             '<text x="40" y="70" font-size="14">Lower p99 ↑</text>',
             f'<rect x="{px(0):.1f}" y="88" width="{814-px(0):.1f}" height="{py(0)-88:.1f}" fill="#e3f5ed"/>',
             '<text x="814" y="70" text-anchor="end" font-size="14">Shaded area favors Akashi on both metrics</text>']
    for i, driver in enumerate(DRIVERS):
        x = 483+120*i
        lines += [mark(driver, x, 31, NAMES[driver]), f'<text x="{x+15}" y="36" font-size="15">{NAMES[driver]}</text>']
    for ticks_, xy, path, label in ((xs, px, "M{p} 88V424", 'x="{p}" y="449" text-anchor="middle"'),
                                    (ys, py, "M94 {p}H814", 'x="81" y="{p}" dy="5" text-anchor="end"')):
        for t in ticks_:
            p = f"{xy(t):.1f}"
            color = "#46637a" if t == 0 else "#c6d7df"
            lines += [f'<path d="{path.format(p=p)}" stroke="{color}"/>',
                      f'<text {label.format(p=p)} font-size="14">{t}%</text>']
    for x, y, driver, number, core in dots:
        title = f"{NAMES[driver]}, CPU {int(core)}, round {number}, POSTs/s {x:+.1f}%, p99 {-y:+.1f}%"
        lines.append(mark(driver, px(x), py(y), title))
    lines += ['<text x="454" y="482" text-anchor="middle" font-size="15">Higher throughput →</text>', '</svg>']
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    print("\n\n".join(tables(args.folder)))
    if args.chart:
        args.chart.write_text(chart(json.loads((args.folder / "trials.json").read_text())))
