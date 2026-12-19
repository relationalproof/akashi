"""Audit send brackets, repeated-build variation and write stages in the adjusted tail."""
import argparse
import json
from pathlib import Path
from statistics import median

from timeline import WRITE_ORDER
from timeline_report import validate_captures

PARTS = ("prepare", "call", "finish", "clock")


def check(row):
    n = row["count"]
    send = row["send"]
    parts, dist = send["worker_tail_ns"], send["distributions_ns"]
    if (set(parts) != set(PARTS) or any(type(v) is not int or v < 0 for v in parts.values())
            or sum(parts[k] for k in PARTS[:3]) != row["active_ns"]["write"]):
        raise ValueError("send breakdown does not match worker tail")
    sizes = send["sizes"]
    if (sum(v["count"] for v in sizes.values()) != n or any(int(k) <= 0 for k in sizes)
            or set(dist) != {*PARTS, "wall_call"} or any(v["count"] != n for v in dist.values())):
        raise ValueError("invalid send counts")
    for v in [*dist.values(), *sizes.values()]:
        if (set(v) != {"p50", "p999", "count"} or any(type(i) is not int for i in v.values())
                or not 0 <= v["p50"] <= v["p999"] or v["count"] <= 0):
            raise ValueError("invalid send distribution")
    if (any(not 0 < dist["call"][q] <= dist["wall_call"][q] for q in ("p50", "p999"))
            or not (n+999)//1000 <= send["call_tail"] <= n
            or send["wall_ns"] < send["call_tail"] * dist["wall_call"]["p999"]
            or not 0 <= send["off_ns"] <= send["wall_ns"]):
        raise ValueError("invalid call timing")


def paired(batch, key):
    values = [[r["send"]["distributions_ns"]["call"][key] for r in batch if r["app"] == label]
              for label in WRITE_ORDER]
    stream, repeat, direct = values
    noise = median(abs(b/a - 1) for a, b in zip(stream, repeat))
    changes = [median(x/y for x, y in zip(direct, ref))-1 for ref in (stream, repeat)]
    lower = sum(c < min(a, b) for a, b, c in zip(*values))
    return [*(f"{median(col)/1000:,.2f}" for col in values), f"{noise:.1%}",
            *(f"{v:+.1%}" for v in changes), f"{lower}/{len(stream)}"]


def render(captures):
    rows = validate_captures(captures, writes=True)
    for row in rows:
        check(row)
    loads = [r["load1"] for r in rows]
    lines = [f'{sum(r["count"] for r in rows):,} measured writes in {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.', "",
             "| CPU | Requests/s | Metric | Stream µs | Repeat µs | Direct µs | A/A gap | vs. stream | vs. repeat | Lower than both |",
             "|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    for capture in captures:
        opts = capture["options"]
        for rate in opts["rates"]:
            batch = [r for r in capture["trials"] if r["rate"] == rate]
            counts = [{k: v["count"] for k, v in r["send"]["sizes"].items()} for r in batch]
            if any(v != counts[0] for v in counts):
                raise ValueError("mismatched response sizes")
            for key, title in (("p50", "p50"), ("p999", "p99.9")):
                lines.append(f'| {opts["cpu"]} | {rate:,} | {title} | ' + " | ".join(paired(batch, key)) + " |")
    lines.extend(["", "### Where the write time went", "",
                  "| Run | Prepare | Call | Finish | Clock p50 ns | Clock p99.9 ns | Wall call p99.9 µs | Off CPU in wall tail |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|"])
    for label in WRITE_ORDER:
        group = [r["send"] for r in rows if r["app"] == label]
        totals = [sum(s["worker_tail_ns"][k] for s in group) for k in PARTS[:3]]
        shares = " | ".join(f"{v/sum(totals):.2%}" for v in totals)
        clocks = [median(s["distributions_ns"]["clock"][q] for s in group) for q in ("p50", "p999")]
        wall = median(s["distributions_ns"]["wall_call"]["p999"] for s in group)/1000
        off = sum(s["off_ns"] for s in group)/sum(s["wall_ns"] for s in group)
        lines.append(f"| {label} | {shares} | {clocks[0]:.1f} | {clocks[1]:.1f} | {wall:,.2f} | {off:.2%} |")
    lines.extend(["", "### Adjusted call duration by full response size", "",
                  "| Bytes | Calls | Stream p50 µs | Repeat p50 µs | Direct p50 µs |",
                  "|---:|---:|---:|---:|---:|"])
    for size in sorted({k for r in rows for k in r["send"]["sizes"]}, key=int):
        count = sum(r["send"]["sizes"][size]["count"] for r in rows)
        values = [median(r["send"]["sizes"][size]["p50"] for r in rows if r["app"] == label)
                  for label in WRITE_ORDER]
        lines.append(f"| {size} | {count:,} | " + " | ".join(f"{v/1000:.2f}" for v in values) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", nargs=2, type=Path)
    print(render([json.loads(path.read_text()) for path in parser.parse_args().captures]))
