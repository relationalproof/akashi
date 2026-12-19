"""Reconstruct the adaptive search before rendering scheduled HTTP results."""
import argparse
import json
from pathlib import Path

from paced_report import tail_shares
from pipeline import eligible
from saturation_report import full_rate, progress
from sustained import CONFIRM, GRID, P99_US, passes, replay
from windows_report import cpu


def results(data):
    replay(data)
    return {(app, d): [p for p in data["pairs"] if (p["app"], p["depth"]) == (app, d)
                       and p["phase"] != "stress"]
            for d in (1, 8) for app in eligible(data["probes"], d)}


def passed(pair):
    return all(map(passes, pair["rows"]))


def formatted(rates, select=max):
    return f"{select(rates):,}" if rates else "—"


def overview(groups):
    yield "| Server | Depth | Highest 5 s pass | Lowest 5 s miss | 30 s pass |"
    yield "|---|---:|---:|---:|---:|"
    for (app, depth), pairs in groups.items():
        screen = [p for p in pairs if p["phase"] == "screen"]
        good = [p["rate"] for p in screen if passed(p)]
        bad = [p["rate"] for p in screen if not passed(p)]
        confirmed = [p["rate"] for p in pairs if p["phase"] != "screen" and passed(p)]
        yield (f"| {app} | {depth} | {formatted(good)} | {formatted(bad, min)} | "
               f"{formatted(confirmed)} |")


def common(groups):
    yield "| Server | Depth | CPU | Full/s | p99 ms | p99.9 ms | Release p99 ms | Pending | CPU ns/req |"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    for (app, depth), pairs in groups.items():
        for r in pairs[0]["rows"]:
            yield (f'| {app} | {depth} | {r["core"]} | {full_rate(r):,.0f} | '
                   f'{r["p99_us"]/1000:,.2f} | {r["p999_us"]/1000:,.2f} | '
                   f'{r["release_p99_us"]/1000:,.2f} | {r["past_end"]/r["count"]:.3%} | {cpu(r):,.0f} |')


def confirmations(groups):
    long = [p for pairs in groups.values() for p in pairs if p["ms"] == CONFIRM]
    missed = [p for p in long if not passed(p)]
    late = sum(any(r["release_p99_us"] > P99_US for r in p["rows"]) for p in missed)
    yield (f'Of {len(long)} pairs, {len(missed)} missed at least one target. '
           f'In {late} of those pairs, release p99 alone exceeded {P99_US/1000:g} ms on at least one CPU.')
    yield ""
    yield "| Server | Depth | Step | Offered/s | CPU | p99 ms | p99.9 ms | Release p99 ms | From send p99 ms | Pending | Second half | Full/s | Pass |"
    yield "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"
    for (app, depth), pairs in groups.items():
        for p in pairs:
            if p["phase"] == "screen":
                continue
            for r in p["rows"]:
                yield (f'| {app} | {depth} | {p["phase"]} | {r["rate"]:,} | {r["core"]} | '
                       f'{r["p99_us"]/1000:,.2f} | {r["p999_us"]/1000:,.2f} | '
                       f'{r["release_p99_us"]/1000:,.2f} | {r["wire_p99_us"]/1000:,.2f} | '
                       f'{r["past_end"]/r["count"]:.3%} | '
                       f'{progress(r):.2%} | {full_rate(r):,.0f} | {"Yes" if passes(r) else "No"} |')


def stress(data):
    rows = [(p["ms"] // 1000, r) for p in data["pairs"] if p["phase"] == "stress" for r in p["rows"]]
    yield "| Seconds | CPU | Full/s | CPU ns/req | p99 ms | p99.9 ms | Release p99.9 ms | From send p99.9 ms | Drain ms |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    for seconds, r in rows:
        yield (f'| {seconds} | {r["core"]} | {full_rate(r):,.0f} | {cpu(r):,.0f} | '
               f'{r["p99_us"]/1000:,.2f} | {r["p999_us"]/1000:,.2f} | '
               f'{r["release_p999_us"]/1000:,.2f} | {r["wire_p999_us"]/1000:,.2f} | {r["drain_us"]/1000:,.2f} |')
    yield ""
    yield "| Seconds | CPU | Pending at 25% | 50% | 75% | End | Unreleased at end | Queued at end | In flight at end |"
    yield "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    for seconds, r in rows:
        pending = [sum(s.values()) for s in r["backlog"]]
        end = r["backlog"][-1]
        counts = pending + [end[k] for k in ("unreleased", "queued", "in_flight")]
        yield f'| {seconds} | {r["core"]} | ' + " | ".join(f"{n:,}" for n in counts) + " |"
    yield ""
    yield "| Seconds | CPU | Tail requests | Release | Wait for socket credit | Dispatch | Response |"
    yield "|---:|---:|---:|---:|---:|---:|---:|"
    for seconds, r in rows:
        count, shares = tail_shares([r])
        yield f'| {seconds} | {r["core"]} | {count:,} | ' + " | ".join(f"{s:.3%}" for s in shares) + " |"


def tables(data):
    groups = results(data)
    rows = [r for p in data["pairs"] for r in p["rows"]]
    loads = [r["load1"] for r in rows]
    n = sum(r["count"] for r in rows)
    warm = sum(r["warm_count"] for r in rows)
    summary = (f'{n:,} measured responses and {warm:,} warmup responses in {len(rows)} trials. '
               f'The one-minute host load average ranged from {min(loads):.1f} to {max(loads):.1f}.')
    return [summary, "\n".join(overview(groups)), "\n".join(confirmations(groups)),
            "\n".join(common(groups)), "\n".join(stress(data))]


def chart(data):
    groups = results(data)
    height = 160 + 56 * len(groups)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1110 {height}" width="1110" height="{height}">',
        '<title>Scheduled JSON POSTs meeting the latency and completion targets on both CPUs</title>',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<g font-family="DejaVu Sans, sans-serif" font-size="14" fill="#1c3345">',
    ]

    def label(x, y, text, style=""):
        out.append(f'<text x="{x}" y="{y}" {style}>{text}</text>')

    def mark(x, y, ok, title):
        out.append(f'<g transform="translate({x} {y})"><title>{title}</title>')
        if ok:
            out.append('<circle r="8" fill="#00796b"/><path d="M-4 0L-1 3L4 -3" fill="none" stroke="white" stroke-width="2"/>')
        else:
            out.append('<path d="M-5 -5L5 5M5 -5L-5 5" stroke="#b0431b" stroke-width="3" stroke-linecap="round"/>')
        out.append('</g>')

    center = 'text-anchor="middle"'
    label(20, 33, "Scheduled POSTs per second", 'font-weight="bold" font-size="22"')
    mark(671, 27, True, "Both placements passed")
    label(687, 32, "Both passed")
    mark(817, 27, False, "One or both placements missed")
    label(833, 32, "Miss")
    label(914, 32, "Blank = untested")
    label(20, 63, "Columns show offered rates in thousands. The gaps between rates vary.")
    label(20, 96, "Server")
    label(153, 96, "Depth", center)
    label(214, 96, "Time", center)
    for i, rate in enumerate(GRID):
        label(261 + i*45, 96, str(rate // 1000), center)
    for j, ((name, depth), pairs) in enumerate(groups.items()):
        y = 109 + j*56
        out.append(f'<rect x="10" y="{y}" width="1088" height="54" fill="{("#f0f5f9", "#fafbfc")[j%2]}"/>')
        label(20, y+32, name, 'font-weight="bold"')
        label(153, y+32, depth, center)
        label(214, y+20, "5 s", center)
        label(214, y+44, "30 s", center)
        for p in pairs:
            times = ", ".join(f'CPU {r["core"]} p99 {r["p99_us"]/1000:,.2f} ms' for r in p["rows"])
            ok = passed(p)
            title = (f'{name}, depth {depth}, {p["ms"]//1000} s, {p["rate"]:,}/s, '
                     f'{"pass" if ok else "miss"}, {times}')
            mark(261 + GRID.index(p["rate"])*45, y + (15 if p["phase"] == "screen" else 39), ok, title)
    label(20, height-19, "Each CPU must reach p99 ≤ 10 ms, finish ≥ 99% by the deadline and complete ≥ 99% of the second half’s volume in that half.")
    return "\n".join([*out, "</g>", "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    print("\n\n".join(tables(data)))
    if args.chart:
        args.chart.write_text(chart(data))
