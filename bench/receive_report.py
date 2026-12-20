"""Check the paired receive probes and summarize elapsed and off-CPU shares."""
import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from mixed import audit_mix
from mixed_report import rate
from placement import validate_groups
from receive_capture import pairs
from receive_join import STAGES
from turn_report import LABELS
from turn_wait import SHARE
from turns import BUILDS


def validate(data):
    check_hashes(data, (*BUILDS, "Rust"))
    validate_groups(data["groups"], data["cores"])
    rows = data["trials"]
    if [(r["round"], r["core"], r["app"], r["enabled"]) for r in rows] != list(pairs(data["groups"])):
        raise ValueError("unexpected receive pair order")
    for r in rows:
        audit_mix(r["client"], SHARE)
        if (type(r["enabled"]) is not bool or type(r["cutoff"]) is not int or r["cutoff"] < 1
                or not isfinite(r["load1"]) or r["load1"] < 0):
            raise ValueError("invalid probe settings")
        keys = {"n", "elapsed", "receive", "pool_off"}
        if r["enabled"]:
            keys.update(STAGES, ("preempt", "other", "pool_preempt", "pool_other", "split", "by_end", "marked", "wire"))
        for group in (r["all"], r["tail"]):
            if (set(group) != keys or any(type(v) is not int or v < 0 for v in group.values())
                    or not group["pool_off"] <= group["receive"] < group["elapsed"]):
                raise ValueError("invalid elapsed totals")
            if r["enabled"] and (sum(group[k] for k in STAGES) != group["receive"]
                                 or group["preempt"] + group["other"] > group["queue"]
                                 or group["pool_preempt"] + group["pool_other"] > min(group["notice"], group["pool_off"])
                                 or group["wire"] > group["elapsed"]
                                 or any(group[k] > group["n"] for k in ("split", "by_end", "marked"))):
                raise ValueError("invalid receive partition")
        n = r["client"]["single"]["count"]
        if (r["all"]["n"] != n or r["tail"]["n"] < n-999*n//1000
                or r["tail"]["elapsed"] < r["tail"]["n"]*r["cutoff"]
                or any(r["tail"][k] > r["all"][k] for k in keys)):
            raise ValueError("invalid tail subset")


def pool(rows, key="tail"):
    totals = Counter()
    for row in rows:
        totals.update(row[key])
    return totals


def fraction(num, den):
    return f"{num/den:.2%}" if den else "—"


def stages(rows):
    yield "| Sample | Singles | After callback | Delivery | To wake | To poll | Unmarked | Read | Validation |"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    for title, totals in rows:
        t = totals["receive"]
        shares = " | ".join(fraction(totals[k], t) for k in STAGES)
        yield f'| {title} | {totals["n"]:,} | {fraction(t, totals["elapsed"])} | {shares} |'


def scheduling(rows):
    yield "| Sample | All workers off CPU before wake | With preemption | Reader off CPU after wake | With preemption |"
    yield "|---|---:|---:|---:|---:|"
    for title, r in rows:
        before = fraction(r["pool_preempt"]+r["pool_other"], r["notice"])
        after = fraction(r["preempt"]+r["other"], r["queue"])
        yield (f'| {title} | {before} | {fraction(r["pool_preempt"], r["notice"])} | '
               f'{after} | {fraction(r["preempt"], r["queue"])} |')


def controls(rows):
    yield "| Build | Pairs | POSTs/s change | Single p99.9 change | Ordinary share | Probe share |"
    yield "|---|---:|---:|---:|---:|---:|"
    paired = [sorted(rows[i:i+2], key=lambda r: r["enabled"]) for i in range(0, len(rows), 2)]
    for name, label in (*LABELS.items(), (None, "All pairs")):
        subset = [(a, b) for a, b in paired if not name or a["app"] == name]
        speed = median(rate(b["client"])/rate(a["client"]) for a, b in subset)
        latency = median(b["cutoff"]/a["cutoff"] for a, b in subset)
        shares = [fraction(t["receive"], t["elapsed"]) for t in map(pool, zip(*subset))]
        yield f'| {label} | {len(subset)} | {speed-1:+.2%} | {latency-1:+.2%} | {shares[0]} | {shares[1]} |'


def chart(data):
    validate(data)
    trials = data["trials"]
    output = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 610" '
              'font-family="DejaVu Sans, sans-serif" font-size="14" fill="#18314b">',
              '<title>Post-callback share of single POST tail latency in each pair</title>',
              '<rect width="920" height="610" rx="12" fill="#f6f9fb"/>',
              '<text x="26" y="38" font-size="22" font-weight="bold">How much of the tail came after the callback?</text>',
              '<text x="26" y="65">Each row compares adjacent captures on the same CPU. Each capture selects its own slowest 0.1%.</text>',
              '<circle cx="34" cy="94" r="6" fill="#26548d"/><text x="50" y="99">Ordinary read</text>',
              '<rect x="207" y="88" width="12" height="12" fill="#b94a1b"/>'
              '<text x="228" y="99">Timestamped read</text>']
    for x, label in ((26, "Build"), (148, "CPU"), (205, "Round"), (756, "Ordinary"), (843, "Probe")):
        output.append(f'<text x="{x}" y="137" font-weight="bold">{label}</text>')
    for p in range(0, 101, 25):
        x = 292 + 4.3*p
        output.append(f'<text x="{x}" y="137" text-anchor="middle">{p}%</text>')
        output.append(f'<path d="M{x} 147 V588" stroke="#ccd9e3"/>')
    items = [sorted(trials[i:i+2], key=lambda row: row["enabled"]) for i in range(0, len(trials), 2)]
    items.sort(key=lambda pair: (list(LABELS).index(pair[0]["app"]), int(pair[0]["core"]), pair[0]["round"]))
    for i, (a, b) in enumerate(items):
        y = 162 + 27*i
        if i and i%4 == 0:
            output.append(f'<path d="M22 {y-14} H895" stroke="#ccd9e3"/>')
        if i%4 == 0:
            output.append(f'<text x="26" y="{y+5}" font-weight="bold">{LABELS[a["app"]]}</text>')
        output.append(f'<text x="152" y="{y+5}">{a["core"]}</text><text x="223" y="{y+5}">{a["round"]}</text>')
        u, v = (r["tail"]["receive"]/r["tail"]["elapsed"] for r in (a, b))
        x, z = 292+430*u, 292+430*v
        output.extend([f'<path d="M{x:.2f} {y} H{z:.2f}" stroke="#9aabbc" stroke-width="2"/>',
                       f'<rect x="{z-6:.2f}" y="{y-6}" width="12" height="12" fill="#b94a1b"/>',
                       f'<circle cx="{x:.2f}" cy="{y}" r="4.8" fill="#26548d" stroke="white"/>',
                       f'<text x="816" y="{y+5}" fill="#26548d" text-anchor="end">{u:.1%}</text>',
                       f'<text x="887" y="{y+5}" fill="#a04014" text-anchor="end">{v:.1%}</text>'])
    return "\n".join([*output, "</svg>"]) + "\n"


def tables(data):
    validate(data)
    rows = data["trials"]
    probes = [r for r in rows if r["enabled"]]
    plain = [r for r in rows if not r["enabled"]]
    totals, tail = pool(probes, "all"), pool(probes)
    grouped = [(label, pool([r for r in probes if r["app"] == name])) for name, label in LABELS.items()]
    grouped += [("Pooled tail", tail), ("All singles", totals)]
    reduced = pool(sorted(probes, key=lambda r: r["tail"]["receive"])[:-2])
    med = lambda group: median(r["tail"]["receive"]/r["tail"]["elapsed"] for r in group)
    wakes = [r["tail"]["notice"]/r["tail"]["receive"] for r in probes if r["tail"]["receive"]]
    summary = (f'{len(rows)} captures with {pool(rows, "all")["n"]:,} singles. The timestamped client recorded '
               f'{totals["n"]:,} singles and matched {totals["marked"]:,} task notifications. '
               f'{totals["by_end"]:,} kernel timestamps fell at or before callback completion. '
               f'{totals["split"]:,} singles needed multiple reads. Mean time from the first server write attempt '
               f'to the kernel timestamp was {totals["wire"]/totals["n"]/1000:.2f} µs.')
    sensitivity = (f'The median post-callback share per capture was {med(plain):.2%} with ordinary reads '
                   f'and {med(probes):.2%} with the probe. The median share of the post-callback interval '
                   f'up to notification was {median(wakes):.2%}. Excluding the two probes with the most '
                   f'total post-callback tail time leaves {reduced["n"]} tail samples. The post-callback '
                   f'share becomes {fraction(reduced["receive"], reduced["elapsed"])}, with '
                   f'{fraction(reduced["notice"], reduced["receive"])} of that time up to notification.')
    pool_shares = [fraction(r["pool_off"], r["receive"]) for r in (pool(plain), tail)]
    coverage = (f'All client workers were off CPU for {pool_shares[0]} of post-callback tail time '
                f'with ordinary reads and {pool_shares[1]} with timestamped reads.')
    return [summary, "\n".join(stages(grouped)), "\n".join(scheduling(grouped)),
            "\n".join(controls(rows)), sensitivity, coverage]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    data = json.loads(args.observations.read_text())
    print("\n\n".join(tables(data)))
    if args.chart:
        args.chart.write_text(chart(data))
