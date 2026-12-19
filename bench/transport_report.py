"""Check the connection setup and worker-buffer experiment."""
import argparse
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from connect import schedule as connections
from paired import compare
from posts import workload
from transport import builds, schedule


def render_connections(data):
    opts, rows = data["options"], data["trials"]
    check_hashes(data, ("base", "accept"))
    n = opts["count"]
    if [(r["round"], r["app"]) for r in rows] != list(connections(opts["rounds"], n)):
        raise ValueError("invalid connection schedule")
    loads = [r["load1"] for r in rows]
    lines = [f"{len(rows)*n:,} connections in {len(rows)} trials. Host load ranged from "
             f"{min(loads):.1f} to {max(loads):.1f}.", "",
             "| Per connection | Original | accept4 | Median paired change | Lower pairs |",
             "|---|---:|---:|---:|"]
    for key, title in [("instructions", "User instructions"), ("cycles", "User cycles"), ("cpu_ns", "CPU ns")]:
        values = [[r[key]/n for r in rows if r["app"] == app] for app in ("base", "accept")]
        lines.append(compare(title, *values, opts["rounds"]))
    return "\n".join(lines)


def render(data):
    if "bursts" not in data:
        return render_connections(data)
    opts = data["options"]
    rows = data["trials"]
    names = builds(opts)
    check_hashes(data, names)
    n = opts["clients"]
    if not 1 <= n <= 4000 or [(r["round"], r["app"]) for r in rows] != list(schedule(opts["rounds"], names)):
        raise ValueError("invalid snapshot schedule")
    labels = {"idle": "Accepted", "complete": "Full POST", "partial": "Waiting on last byte",
              "resumed": "Resumed POST"}
    for r in rows:
        if r["responses"] != 2 * n or min(r[k] for k in [*labels, "cpu_ns"]) <= 0:
            raise ValueError("incomplete memory trial")
    headings = ("accept4 | Shared buffers | Borrowed | Reduction vs. accept4" if opts.get("borrowed")
                else "Original | accept4 | Shared buffers | Reduction vs. original")
    lines = [f"| RSS (KiB) | {headings} |",
             "|---|---:|---:|---:|---:|"]
    for key, label in labels.items():
        first, second, third = [median(r[key] for r in rows if r["app"] == name) for name in names]
        lines.append(f"| {label} | {first:,.1f} | {second:,.1f} | {third:,.1f} | {1-third/first:.1%} |")
    lines.extend(["", "| Build | accept4 | ioctl | setsockopt | epoll_ctl | First large resizes | Repeat large resizes |",
                  "|---|---:|---:|---:|---:|---:|---:|"])
    sizes = [len(c["JSON"].encode()) for c in workload()] * 2
    for app in names:
        bursts = data["bursts"][app]
        if [b["body_bytes"] for b in bursts] != sizes:
            raise ValueError("invalid burst order")
        for i, burst in enumerate(bursts):
            calls = burst["calls"]
            if (calls["read"] != 32 or calls["sendto"] != 32 or
                    (i and any(k in calls for k in ("accept4", "ioctl", "setsockopt", "epoll_ctl")))):
                raise ValueError("unexpected socket calls")
        setup = bursts[0]["calls"]
        if setup["accept4"] != 33 or setup["epoll_ctl"] != 32 or setup["setsockopt"] != 32:
            raise ValueError("invalid accept batch")
        counts = [setup.get(k, 0) for k in ("accept4", "ioctl", "setsockopt", "epoll_ctl")]
        for i in (2, 6):
            counts.append(sum(count for op, size, count in bursts[i]["heap"] if op == "resize" and size >= 1024))
        lines.append(f"| {app} | " + " | ".join(map(str, counts)) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
