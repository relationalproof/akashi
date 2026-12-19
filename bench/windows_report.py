"""Check per-request accounting and compare paired pipeline windows."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from paced_report import audit, audit_tail, tail_shares
from saturation import overloaded
from saturation_report import check_backlog, full_rate
from windows import CELLS, COMMANDS, CONTROLS, schedule, settings, validate


def group(data):
    validate(data)
    check_hashes(data, COMMANDS)
    rows = data["trials"]
    if [(r["round"], r["core"], r["app"]) for r in rows] != list(schedule(data["groups"])):
        raise ValueError("incomplete or reordered window rotation")
    boundaries = data.get("resumed_after", [])
    size = len(data["groups"]) * len(CELLS)
    if (any(type(n) is not int or not 0 < n <= len(rows) or n % size for n in boundaries)
            or boundaries != sorted(boundaries)):
        raise ValueError("invalid checkpoint boundary")
    groups = defaultdict(list)
    for row in rows:
        core, name = row["core"], row["app"]
        clients, depth = CELLS[name]
        if (row["rate"] != data["rate"] or row["clients"] != clients
                or row["window"] != depth or row["rotate_cases"] is not False
                or type(row["cpu_ns"]) is not int or row["cpu_ns"] <= 0):
            raise ValueError("unexpected window settings or CPU measurement")
        opts = settings(data, core, name)
        audit(row, opts)
        audit_tail(row, opts)
        check_backlog(row, clients * depth)
        counts = row["send_occupancy"]
        if (len(counts) != depth or any(type(v) is not int or v < 0 for v in counts)
                or sum(counts) != row["count"]):
            raise ValueError("invalid send occupancy")
        groups[core, name].append(row)
    return groups


def cpu(row):
    return row["cpu_ns"] / (row["count"] + row["warm_count"])


def comparison(rows, a, b, value=lambda r: r["p999_us"]):
    # Compare a trial with both controls from its own core and round.
    triples = list(zip(rows, a, b, strict=True))
    changes = [median(value(r) / value(base) for r, base in zip(rows, control)) - 1
               for control in (a, b)]
    wins = sum(value(r) < min(value(x), value(y)) for r, x, y in triples)
    return f"{changes[0]:+.1%} | {changes[1]:+.1%} | {wins}/{len(rows)}"


def paired(groups, cores):
    yield "| Sockets × depth | p99.9 vs. 256×1 | vs. repeat | Beats both | p99.9 vs. depth 1 | Wins | CPU vs. depth 1 |"
    yield "|---|---:|---:|---:|---:|---:|---:|"

    def column(name):
        return [row for core in cores for row in groups[core, name]]

    a, b = map(column, CONTROLS)
    for name, (clients, depth) in CELLS.items():
        if name in CONTROLS:
            continue
        rows = column(name)
        baseline = column(f"{clients}x1")
        extra = "– | – | –"
        if depth > 1:
            changes = [r["p999_us"] / base["p999_us"] for r, base in zip(rows, baseline)]
            wins = sum(v < 1 for v in changes)
            cost = median(cpu(r) / cpu(base) for r, base in zip(rows, baseline))
            extra = f"{median(changes)-1:+.1%} | {wins}/{len(rows)} | {cost-1:+.1%}"
        yield f"| {clients}×{depth} | {comparison(rows, a, b)} | {extra} |"


def equal_capacity(groups, cores):
    yield "| CPU | Sockets × depth | p99.9 vs. 256×1 | vs. repeat | Beats both | CPU vs. 256×1 | vs. repeat | Beats both |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|"
    for core in cores:
        a, b = (groups[core, name] for name in CONTROLS)
        for name in ("32x8", "64x4"):
            rows = groups[core, name]
            yield f"| {core} | {name} | {comparison(rows, a, b)} | {comparison(rows, a, b, cpu)} |"


def results(groups, core):
    yield "| Sockets × depth | p99 ms | p99.9 ms | Send lag p99.9 ms | From send p99.9 ms | Full/s | CPU ns/req | Overload |"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|"
    for name in CELLS:
        rows = groups[core, name]
        times = [median(r[k] for r in rows) / 1000 for k in ("p99_us", "p999_us", "lag_p999_us", "wire_p999_us")]
        yield (f"| {name} | " + " | ".join(f"{v:,.2f}" for v in times) +
               f" | {median(map(full_rate, rows)):,.0f} | {median(map(cpu, rows)):,.0f} | "
               f"{sum(map(overloaded, rows))}/{len(rows)} |")


def utilization(groups, cores):
    yield "| CPU | Sockets × depth | Overlapping sends | Mean outstanding | Tail requests | Release | Window full | Dispatch | Response |"
    yield "|---:|---|---:|---:|---:|---:|---:|---:|---:|"
    for core in cores:
        for name in CELLS:
            rows = groups[core, name]
            counts = [sum(col) for col in zip(*(r["send_occupancy"] for r in rows), strict=True)]
            overlap = 1 - counts[0] / sum(counts)
            mean = sum(i * n for i, n in enumerate(counts, 1)) / sum(counts)
            count, shares = tail_shares(rows)
            yield (f"| {core} | {name} | {overlap:.1%} | {mean:.2f} | {count:,} | "
                   + " | ".join(f"{v:.1%}" for v in shares) + " |")


def tables(data):
    groups = group(data)
    cores = [core for core, _ in data["groups"]]
    trials = data["trials"]
    loads = [r["load1"] for r in trials]
    summary = (f'{sum(r["count"] for r in trials):,} measured responses in {len(trials)} trials. '
               f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.')
    if data.get("resumed_after"):
        points = ", ".join(map(str, data["resumed_after"]))
        summary += f" The runner resumed from a checkpoint after trial {points}."
    sections = [paired(groups, cores), equal_capacity(groups, cores), utilization(groups, cores)]
    sections.extend(results(groups, core) for core in cores)
    return [summary, *("\n".join(lines) for lines in sections)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print("\n\n".join(tables(json.loads(parser.parse_args().file.read_text()))))
