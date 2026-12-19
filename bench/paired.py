"""Report within-round changes for paired Akashi profile and codec runs."""
import argparse
import json
from pathlib import Path
from statistics import median


def rotation(labels):
    # Alternate from opposite ends. Across one cycle each binary occupies
    # every position and, for even sizes, follows every other binary once.
    n = len(labels)
    offsets = [-(i // 2) if i % 2 == 0 else (i + 1) // 2 for i in range(n)]
    return [[labels[(i + offset) % n] for offset in offsets] for i in range(n)]


def compare(name, baseline, current, rounds, higher=False):
    if len(baseline) != rounds or len(current) != rounds or not rounds:
        raise ValueError(f"incomplete pairs for {name}")
    if min(baseline + current) <= 0:
        raise ValueError(f"nonpositive measurements for {name}")
    ratios = [new / old for old, new in zip(baseline, current)]
    wins = sum(r > 1 if higher else r < 1 for r in ratios)
    return (f"| {name} | {median(baseline):,.2f} | {median(current):,.2f} "
            f"| {100 * (median(ratios) - 1):+.1f}% | {wins}/{rounds} |")


def rows(data):
    if data.get("workload") in ("codec", "typed"):
        for result in data["results"]:
            def samples(label):
                return [t["cpu_ns"] / t["requests"] for t in result["trials"][label]]
            yield compare(f'{result["body_bytes"]} bytes, CPU ns', samples("baseline"),
                          samples("current"), data["rounds"])
        return
    rounds = data["options"]["rounds"]
    trials = data["trials"]
    labels = ["current", "baseline"] + [spec.split("=", 1)[0] for spec in data["options"].get("variant", [])]
    orders = rotation(labels)
    if rounds % len(labels) or len(set(labels)) != len(labels):
        raise ValueError("unbalanced or duplicate variants")
    expected = [(i + 1, label) for i in range(rounds) for label in orders[i % len(labels)]]
    if [(t["round"], t["binary"]) for t in trials] != expected:
        raise ValueError("expected alternating paired profile trials")
    metrics = [("cpu_us_per_request", "CPU µs/request"), ("rps", "Requests/s"),
               ("p50_us", "p50 µs"), ("p99_us", "p99 µs")]
    if "p999_us" in data["medians"]["baseline"]:
        metrics.append(("p999_us", "p99.9 µs"))
    if data["options"].get("compare_reader"):
        if data["sha256"]["current"] != data["sha256"]["baseline"]:
            raise ValueError("mismatched server builds")
        if any(t["reuse_body"] != (t["binary"] == "current") for t in trials):
            raise ValueError("unexpected reader")
        metrics.extend([("client_bytes_per_request", "Client bytes/request"),
                        ("client_allocs_per_request", "Client allocations/request")])
    for label in labels:
        if label == "baseline":
            continue
        prefix = f"{label} " if len(labels) > 2 else ""
        for metric, name in metrics:
            baseline = [t[metric] for t in trials if t["binary"] == "baseline"]
            current = [t[metric] for t in trials if t["binary"] == label]
            yield compare(prefix + name, baseline, current, rounds, higher=metric == "rps")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    args = parser.parse_args()
    print("| Metric | Baseline | Current | Median paired change | Improved pairs |")
    print("|---|---:|---:|---:|---:|")
    for path in args.reports:
        for row in rows(json.loads(path.read_text())):
            print(row)
