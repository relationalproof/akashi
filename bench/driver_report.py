"""Compare the load clients and rank servers only inside matched rounds."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from driver_nodelay import audit as audit_nodelay
from drivers import APPS, DRIVERS, SHARE, validate
from mixed_report import cost, rate

NAMES = {"tokio": "Tokio", "blocking": "Blocking", "epoll": "epoll"}


def client_cost(row):
    return row["client_ns"] / row["count"]


def single(row):
    return row["single"]["p99_ns"]/1e6


def extreme(row):
    return row["single"]["p999_ns"]/1e6


def batch(row):
    return row["batch"]["p99_ns"]/1e6


def cells(data):
    validate(data)
    calibration = defaultdict(lambda: defaultdict(dict))
    comparison = defaultdict(lambda: defaultdict(dict))
    for r in data["trials"]:
        if r["stage"] == "calibration":
            calibration[r["core"]][r["driver"]][r["round"]] = r
        else:
            comparison[r["percent"], r["driver"]][r["app"]][r["round"]] = r
    return calibration, comparison


def med(rows, metric):
    return median(map(metric, rows.values()))


def change(rows, reference, metric):
    if not rows or rows.keys() != reference.keys():
        raise ValueError("unmatched rounds")
    return median(metric(row)/metric(reference[i]) for i, row in rows.items())-1


def wins(group, app, metric=rate, *, lower=False):
    # A tie for first gives neither competitor a strict win.
    score = group[app]
    if not score or any(rows.keys() != score.keys() for rows in group.values()):
        raise ValueError("incomplete server rotation")
    sign = -1 if lower else 1
    return sum(all(sign*metric(row) > sign*metric(rows[i]) for name, rows in group.items() if name != app)
               for i, row in score.items())


def checked(probes):
    yield "| Server | One POST | Eight POSTs |"
    yield "|---|---:|---:|"
    for app in APPS:
        result = [sum(p["error"] is None for p in probes[app][str(d)]) for d in (1, 8)]
        yield f"| {app} | {result[0]}/3 | {result[1]}/3 |"


def calibration_rows(groups):
    yield "| CPU | Client | POSTs/s | Server ns/req | Client ns/req | Single p99 | Single p99.9 | Batch p99.9 |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|"
    for core, group in groups.items():
        for driver, label in NAMES.items():
            rows = group[driver]
            speed, cpu, client, tail, p999, full = (med(rows, f) for f in (
                rate, cost, client_cost, single, extreme, lambda r: r["batch"]["p999_ns"]/1e6))
            yield (f"| {core} | {label} | {speed:,.0f} | {cpu:,.0f} | {client:,.0f} | "
                   f"{tail:.3f} | {p999:.3f} | {full:.3f} |")


def calibration_pairs(groups):
    yield "| CPU | Client vs. Tokio | POSTs/s | Client CPU/req | Single p99.9 | Lower single p99.9 |"
    yield "|---:|---|---:|---:|---:|---:|"
    for core, group in groups.items():
        base = group["tokio"]
        for driver in DRIVERS[1:]:
            rows = group[driver]
            speed, cpu, tail = (change(rows, base, f) for f in (rate, client_cost, extreme))
            n = sum(extreme(r) < extreme(base[i]) for i, r in rows.items())
            yield (f"| {core} | {NAMES[driver]} | {speed:+.1%} | {cpu:+.1%} | {tail:+.1%} | {n}/{len(rows)} |")


def ranking(groups, share):
    yield "| Client | Server | POSTs/s | Most POSTs/s | Server ns/req | Client ns/req | Single p99 | Lowest single p99 | Batch p99 |"
    yield "|---|---|---:|---:|---:|---:|---:|---:|---:|"
    for driver in DRIVERS:
        group = groups[share, driver]
        for app, rows in sorted(group.items(), key=lambda item: -med(item[1], rate)):
            speed, cpu, client, tail = (med(rows, f) for f in (rate, cost, client_cost, single))
            full = f"{med(rows, batch):.3f}" if share else "—"
            count = len(rows)
            yield (f"| {NAMES[driver]} | {app} | {speed:,.0f} | {wins(group, app)}/{count} | "
                   f"{cpu:,.0f} | {client:,.0f} | {tail:.3f} | "
                   f"{wins(group, app, single, lower=True)}/{count} | {full} |")


def ratios(groups):
    yield "| Batched | Reference | Tokio | Blocking | epoll |"
    yield "|---:|---|---:|---:|---:|"
    for share in (0, SHARE):
        for app in APPS:
            if app == "Akashi" or app not in groups[share, "tokio"]:
                continue
            values = []
            for driver in DRIVERS:
                group = groups[share, driver]
                a, b = group["Akashi"], group[app]
                ratio = 1 + change(a, b, rate)
                faster = sum(rate(row) > rate(b[i]) for i, row in a.items())
                values.append(f"{ratio:.2f}× ({faster}/{len(a)})")
            yield f"| {share}% | {app} | " + " | ".join(values) + " |"


def by_core(groups, cores):
    yield "| Batched | Server CPU | Client | Rounds | Median Akashi POSTs/s | Most POSTs/s | Lowest single p99 |"
    yield "|---:|---:|---|---:|---:|---:|---:|"
    for share in (0, SHARE):
        for core, _ in cores:
            for driver in DRIVERS:
                group = {app: {i: r for i, r in rows.items() if r["core"] == core}
                         for app, rows in groups[share, driver].items()}
                akashi = group["Akashi"]
                if not akashi:
                    continue
                yield (f'| {share}% | {core} | {NAMES[driver]} | {len(akashi)} | '
                       f'{med(akashi, rate):,.0f} | {wins(group, "Akashi")} | '
                       f'{wins(group, "Akashi", single, lower=True)} |')


def totals(groups, share):
    cells = [groups[share, d] for d in DRIVERS]
    return (sum(len(g["Akashi"]) for g in cells), sum(wins(g, "Akashi") for g in cells),
            sum(wins(g, "Akashi", single, lower=True) for g in cells))


def chart(data):
    from math import ceil

    _, comparison = cells(data)
    colors = ("#17647b", "#b55625", "#6251a3")
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 706" '
           'font-family="DejaVu Sans, sans-serif" font-size="14" fill="#172f44">',
           '<title>Median checked POSTs per second by load client</title>',
           '<rect width="1024" height="706" rx="12" fill="#f7fafc"/>',
           '<text x="24" y="36" font-weight="bold" font-size="22">How the load client changes measured throughput</text>',
           '<text x="24" y="64">Median validated POSTs/s across rounds on one server CPU. The panels use different scales.</text>']
    for i, (driver, color) in enumerate(zip(DRIVERS, colors)):
        x = 26 + 153*i
        svg.append(f'<rect x="{x}" y="85" width="14" height="14" rx="2" fill="{color}"/>')
        svg.append(f'<text x="{x+22}" y="98">{NAMES[driver]}</text>')
    for share, x, label in ((0, 145, "Single POSTs"), (SHARE, 590, "95% batched")):
        high = max(med(rows, rate) for d in DRIVERS for rows in comparison[share, d].values())
        maximum = ceil(high/50000)*50000
        svg.append(f'<text x="{x}" y="136" font-size="16" font-weight="bold">{label}</text>')
        for tick in (0, .5, 1):
            pos = x + tick*312
            svg.append(f'<path d="M{pos} 172 V665" stroke="#cfdae6"/>')
            svg.append(f'<text x="{pos}" y="160" text-anchor="middle">{maximum*tick:,.0f}</text>')
        order = sorted(APPS, key=lambda app: -med(comparison[0, "tokio"][app], rate))
        for i, app in enumerate(order):
            y = 181 + 82*i
            if not share:
                svg.append(f'<text x="24" y="{y+33}" font-weight="bold">{app}</text>')
            if app not in comparison[share, "tokio"]:
                svg.append(f'<text x="{x+12}" y="{y+33}" fill="#5b6570">Incomplete batch in preflight</text>')
                continue
            for j, (driver, color) in enumerate(zip(DRIVERS, colors)):
                rows = comparison[share, driver][app]
                speed = med(rows, rate)
                width = 312*speed/maximum
                pos = y + j*21
                svg.append(f'<rect x="{x}" y="{pos}" width="{width:.2f}" height="15" rx="2" fill="{color}">'
                           f'<title>{app}, {NAMES[driver]}, single p99 {med(rows, single):.3f} ms</title></rect>')
                svg.append(f'<text x="{x+width+6:.2f}" y="{pos+13}" font-size="13">{speed:,.0f}</text>')
    svg.append('<text x="24" y="686">32 loopback sockets · 1,152 bytes per POST · 8 requests per batch · warmup excluded</text>')
    return "\n".join([*svg, "</svg>"]) + "\n"


def socket_control(control):
    yield "| CPU | Client | Akashi POSTs/s | Axum POSTs/s | Axum with NODELAY | Axum batch p99 | With NODELAY |"
    yield "|---:|---|---:|---:|---:|---:|---:|"
    groups = defaultdict(dict)
    for row in control["trials"]:
        groups[row["core"], row["driver"]][row["app"]] = row
    for (core, driver), group in groups.items():
        akashi, default, enabled = (group[k] for k in ("Akashi", "Axum", "Axum-ND"))
        yield (f"| {core} | {NAMES[driver]} | {rate(akashi):,.0f} | {rate(default):,.0f} | "
               f"{rate(enabled):,.0f} | {batch(default):.3f} | {batch(enabled):.3f} |")


def tables(data, control=None):
    calibration, comparison = cells(data)
    rows = data["trials"]
    load = [r["load1"] for r in rows]
    mixed = [r for r in rows if r["stage"] == "comparison" and r["percent"] == SHARE]
    summary = (f'{sum(r["count"] for r in rows):,} validated POSTs in {len(rows)} measured trials. '
               f'One-minute host load at trial start ranged from {min(load):.1f} to {max(load):.1f}. '
               f'The smallest mixed comparison sample had {min(r["single"]["count"] for r in mixed):,} singles '
               f'and the smallest batch sample had {min(r["batch"]["count"] for r in mixed)//8:,} batches.')
    parts = (checked(data["probes"]), calibration_rows(calibration), calibration_pairs(calibration),
             ranking(comparison, 0), ranking(comparison, SHARE), ratios(comparison), by_core(comparison, data["groups"]))
    if control is not None:
        audit_nodelay(data, control)
        parts += (socket_control(control),)
    return [summary, *("\n".join(part) for part in parts)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--chart", type=Path)
    parser.add_argument("--nodelay", type=Path)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    print("\n\n".join(tables(data, json.loads(args.nodelay.read_text()) if args.nodelay else None)))
    if args.chart:
        args.chart.write_text(chart(data))
