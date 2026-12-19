"""Reconstruct the adaptive search before rendering scheduled HTTP results."""
import argparse
import json
from pathlib import Path

from paced_report import tail_shares
from pipeline import eligible
from saturation_report import full_rate, progress
from sustained import GRID, passes, replay
from windows_report import cpu


def results(data):
    replay(data)
    return {(app, d): [p for p in data["pairs"] if (p["app"], p["depth"]) == (app, d)
                       and p["phase"] != "stress"]
            for d in (1, 8) for app in eligible(data["probes"], d)}


def passed(pair):
    return all(map(passes, pair["rows"]))


def overview(groups):
    yield "| Server | Depth | Highest 5 s pass | Lowest 5 s miss | 30 s pass |"
    yield "|---|---:|---:|---:|---:|"
    for (app, depth), pairs in groups.items():
        screen = [p for p in pairs if p["phase"] == "screen"]
        good = [p["rate"] for p in screen if passed(p)]
        bad = [p["rate"] for p in screen if not passed(p)]
        confirmed = [p["rate"] for p in pairs if p["phase"] != "screen" and passed(p)]
        def value(rates, select=max):
            return f"{select(rates):,}" if rates else "—"
        yield (f"| {app} | {depth} | {value(good)} | {value(bad, min)} | "
               f"{value(confirmed)} |")


def confirmations(groups):
    yield "| Server | Depth | Step | Offered/s | CPU | p99 ms | p99.9 ms | Release p99 ms | Pending | Second half | Full/s | Pass |"
    yield "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"
    for (app, depth), pairs in groups.items():
        for p in pairs:
            if p["phase"] == "screen":
                continue
            for r in p["rows"]:
                yield (f'| {app} | {depth} | {p["phase"]} | {r["rate"]:,} | {r["core"]} | '
                       f'{r["p99_us"]/1000:,.2f} | {r["p999_us"]/1000:,.2f} | '
                       f'{r["release_p99_us"]/1000:,.2f} | {r["past_end"]/r["count"]:.3%} | '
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
    return [summary, "\n".join(overview(groups)), "\n".join(confirmations(groups)), "\n".join(stress(data))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    print("\n\n".join(tables(data)))
