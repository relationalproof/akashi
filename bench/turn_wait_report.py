"""Compare five-second matched trials and partition the traced single-request tail."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from mixed_report import rate, cost, wait
from turn_report import LABELS, compare
from turn_wait import audit
from turn_wait_trace import STAGES, validate

TITLES = ("Before poll", "In epoll", "Ready queue", "Callback", "Receive")


def groups(data):
    cells = defaultdict(lambda: defaultdict(dict))
    for row in data["trials"]:
        cells[row["core"]][row["app"]][row["round"]] = row
    return cells


def paired(data):
    yield "| CPU | Cap | POSTs/s | CPU/req | Single p99.9 | Wins | Batch p99.9 | Pass |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---|"
    cells = groups(data)
    for core, _ in data["groups"]:
        group = cells[core]
        for name, cap in (("four", 4), ("two", 2)):
            if name not in group:
                continue
            r = compare(group["wide"], group[name])
            yield (f'| {core} | {cap} | {r.throughput-1:+.1%} | {r.cpu-1:+.1%} | {r.single-1:+.1%} | '
                   f'{r.wins}/4 | {r.batch-1:+.1%} | {"Yes" if r.passes() else "No"} |')


def medians(data):
    yield "| CPU | Build | POSTs/s | CPU ns/req | Wait ns/req | Sibling busy | Single p99.9 ms | Batch p99.9 ms |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|"
    cells = groups(data)
    for core, _ in data["groups"]:
        for name, label in LABELS.items():
            if name not in cells[core]:
                continue
            rows = list(cells[core][name].values())
            speed, cpu, delay = (median(map(f, rows)) for f in (rate, cost, wait))
            busy = (f'{median(r["busy_ticks"]/r["sibling_ticks"] for r in rows):.1%}'
                    if rows[0]["sibling_ticks"] else "—")
            a, b = (median(r[k]["p999_ns"] for r in rows)/1e6 for k in ("single", "batch"))
            yield f"| {core} | {label} | {speed:,.0f} | {cpu:.1f} | {delay:.1f} | {busy} | {a:.3f} | {b:.3f} |"


def pool(rows):
    total = sum(stage["wall"] for r in rows for stage in r["stages"].values())
    def shares(metric):
        return [sum(r["stages"][s][metric] for r in rows) / total for s in STAGES]
    return dict(n=sum(r["n"] for r in rows), majority=sum(r["majority"] for r in rows),
                wall=shares("wall"), preempt=shares("preempt"), other=shares("other"))


def by_build(rows):
    for name, label in LABELS.items():
        yield label, pool([r for r in rows if r["app"] == name])
    yield "Pooled", pool(rows)


def breakdown(rows):
    yield "| Build | Tail singles | " + " | ".join(TITLES) + " | Majority preempted |"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|"
    for label, result in by_build(rows):
        shares = " | ".join(f"{p:.2%}" for p in result["wall"])
        yield f'| {label} | {result["n"]:,} | {shares} | {result["majority"]}/{result["n"]} |'


def phases(rows):
    yield "| Stage | Elapsed | Preempted | Other off CPU | Remaining |"
    yield "|---|---:|---:|---:|---:|"
    result = pool(rows)
    for title, wall, forced, other in zip(TITLES, result["wall"], result["preempt"], result["other"]):
        yield f"| {title} | {wall:.2%} | {forced:.2%} | {other:.2%} | {wall-forced-other:.2%} |"


def chart(trace):
    colors = ("#194b78", "#a54c27", "#107768", "#913b74", "#65738d")
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 356" '
           'font-family="DejaVu Sans, sans-serif" font-size="14" fill="#1b3046">',
           '<title>Where the slowest single POSTs spent their time</title>',
           '<rect width="920" height="356" rx="12" fill="#f7f9fc"/>',
           '<text x="24" y="36" font-weight="bold" font-size="21">Where the slowest single POSTs spent their time</text>',
           '<text x="24" y="62">Share of elapsed time at or above each trace’s single-request p99.9</text>']
    for i, (title, color) in enumerate(zip(TITLES, colors)):
        x = 26 + i*172
        out.append(f'<rect x="{x}" y="85" width="15" height="15" fill="{color}"/>')
        out.append(f'<text x="{x+23}" y="98">{title}</text>')
    for i, (label, result) in enumerate(by_build(trace["observations"])):
        x, y = 128, 124 + i*40 + (10 if i == 4 else 0)
        out.append(f'<text x="24" y="{y+19}" font-weight="bold">{label}</text>')
        for part, title, color in zip(result["wall"], TITLES, colors):
            width = 766*part
            out.append(f'<rect x="{x:.3f}" y="{y}" width="{width:.3f}" height="28" fill="{color}">'
                       f'<title>{title} {part:.2%}</title></rect>')
            if width >= 50:
                out.append(f'<text x="{x+width/2:.2f}" y="{y+19}" text-anchor="middle" fill="white">{part:.1%}</text>')
            x += width
    return "\n".join([*out, "</svg>"]) + "\n"


def tables(data, control, trace):
    validate(data, trace)
    audit(control, control=True)
    if (any(data[k] != control[k] for k in ("groups", "cores", "kernel"))
            or any(data["sha256"][k] != v for k, v in control["sha256"].items())):
        raise ValueError("pressure run used different hardware or builds")
    timing = data["trials"] + control["trials"]
    probes = trace["observations"]
    singles = sum(r["client"]["single"]["count"] for r in probes)
    summary = (f'{sum(r["count"] for r in timing):,} checked responses across {len(timing)} timing trials. '
               f'The {len(probes)} separate traces matched {singles:,} single POSTs to worker callbacks.')
    return [summary, *("\n".join(part) for part in (paired(data), medians(data), paired(control),
                                                    medians(control), breakdown(probes), phases(probes)))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    inputs = [json.loads((args.directory / f"{n}.json").read_text())
              for n in ("trials", "pressure", "observations")]
    print("\n\n".join(tables(*inputs)))
    if args.chart:
        args.chart.write_text(chart(inputs[-1]))
