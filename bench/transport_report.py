"""Check the connection setup and worker-buffer experiment."""
import argparse
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from posts import workload
from transport import BUILDS, schedule


def render(data):
    opts = data["options"]
    rows = data["trials"]
    check_hashes(data, BUILDS)
    n = opts["clients"]
    if not 1 <= n <= 4000 or [(r["round"], r["app"]) for r in rows] != list(schedule(opts["rounds"])):
        raise ValueError("invalid snapshot schedule")
    labels = {"idle": "Accepted", "complete": "Full POST", "partial": "Waiting on last byte",
              "resumed": "Resumed POST"}
    for r in rows:
        if r["responses"] != 2 * n or min(r[k] for k in [*labels, "cpu_ns"]) <= 0:
            raise ValueError("incomplete memory trial")
    lines = ["| RSS (KiB) | Original | accept4 | Shared buffers | Reduction vs. original |",
             "|---|---:|---:|---:|---:|"]
    for key, label in labels.items():
        base, accept, shared = [median(r[key] for r in rows if r["app"] == name) for name in BUILDS]
        lines.append(f"| {label} | {base:,.1f} | {accept:,.1f} | {shared:,.1f} | {1-shared/base:.1%} |")
    lines.extend(["", "| Build | accept4 | ioctl | setsockopt | epoll_ctl | First large resizes | Repeat large resizes |",
                  "|---|---:|---:|---:|---:|---:|---:|"])
    sizes = [len(c["JSON"].encode()) for c in workload()] * 2
    for app in BUILDS:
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
