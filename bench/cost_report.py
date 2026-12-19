"""Check and render the paired CPU trials or warmed socket bursts."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from costs import DRIVERS, PEERS, schedule
from paired import compare
from posts_report import validate_trial
from typed import sizes


def check_hashes(data, names):
    hashes = data["sha256"]
    if (set(hashes) != set(names) or len(set(hashes.values())) != len(names)
            or not all(re.fullmatch("[a-f0-9]{64}", h) for h in hashes.values())):
        raise ValueError("missing, malformed or repeated executable digest")


def paired(data):
    opts = data["options"]
    trials = data["trials"]
    peers = ("baseline",) if opts["baseline"] else PEERS
    check_hashes(data, ("Akashi", *peers, *DRIVERS))
    expected = list(schedule(opts["rounds"], opts["baseline"]))
    if [(r["round"], r["peer"], r["client"], r["app"]) for r in trials] != expected:
        raise ValueError("invalid cost trial rotation")
    groups = defaultdict(list)
    for row in trials:
        validate_trial(row, opts["measure_ms"], opts["clients"])
        for key in ("cpu_ns", "instructions", "cycles", "slices", "tasks", "wait_ns"):
            if type(row[key]) is not int or row[key] < (0 if key == "wait_ns" else 1):
                raise ValueError(f"invalid {key}")
        groups[row["peer"], row["client"], row["app"]].append(row)
    loads = [r["load1"] for r in trials]
    yield (f'{sum(r["count"] for r in trials):,} responses in {len(trials)} trials. '
           f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}.')
    if opts.get("rejected"):
        if not opts["baseline"]:
            raise ValueError("invalid comparison for rejected requests")
        yield "All five POST cases return HTTP 400."
    for peer in peers:
        for client in DRIVERS:
            yield ""
            heading = "####" if opts["baseline"] else "###"
            yield f"{heading} {client} client, {peer} vs. Akashi"
            yield ""
            yield f"| Metric | {peer} | Akashi | Median paired change | Akashi wins |"
            yield "|---|---:|---:|---:|---:|"
            for metric, name in [("cpu_ns", "CPU ns/req"), ("instructions", "User instructions/req"),
                                 ("cycles", "User cycles/req"), ("rps", "Requests/s"),
                                 ("p99_us", "p99 µs"), ("p999_us", "p99.9 µs")]:
                def samples(app):
                    rows = groups[peer, client, app]
                    if metric in ("instructions", "cycles", "cpu_ns"):
                        return [r[metric] / r["count"] for r in rows]
                    return [r[metric] for r in rows]
                yield compare(name, samples(peer), samples("Akashi"), opts["rounds"], higher=metric == "rps")


def bursts(data):
    apps = ("Akashi", *PEERS)
    check_hashes(data, apps)
    n = data["clients"]
    if min(n, data["repeats"]) < 1 or set(data["trials"]) != set(apps):
        raise ValueError("incomplete burst experiment")
    yield "| Server | Requests | Reads | Writes | Polls | Other syscalls | Allocs/req | Resizes/req | Requested bytes/req |"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    for app in apps:
        rows = data["trials"][app]
        if [r["body_bytes"] for r in rows] != sizes() * data["repeats"]:
            raise ValueError("unexpected request sequence")
        calls = Counter()
        heap = Counter()
        for row in rows:
            if any(type(v) is not int or v < 1 for v in row["calls"].values()):
                raise ValueError("invalid system call count")
            calls.update(row["calls"])
            for op, size, count in row["heap"]:
                if op not in ("alloc", "zero", "resize") or min(size, count) < 1:
                    raise ValueError("invalid allocator event")
                heap[op] += count
                heap["bytes"] += size * count
        count = n * len(rows)
        reads = sum(calls.pop(k, 0) for k in ("read", "readv", "recvfrom", "recvmsg"))
        writes = sum(calls.pop(k, 0) for k in ("write", "writev", "sendto", "sendmsg"))
        polls = sum(calls.pop(k, 0) for k in ("epoll_wait", "epoll_pwait", "epoll_pwait2"))
        if min(reads, writes, heap["alloc"]) < count or polls < len(rows):
            raise ValueError("incomplete burst counters")
        others = ", ".join(f"{v:,} {k}" for k, v in calls.items()) or "0"
        yield (f'| {app} | {count:,} | {reads:,} | {writes:,} | {polls:,} | {others} '
               f'| {(heap["alloc"] + heap["zero"])/count:.2f} | {heap["resize"]/count:.2f} '
               f'| {heap["bytes"]/count:,.2f} |')


def render(data):
    return "\n".join(paired(data) if "options" in data else bursts(data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    print(render(json.loads(parser.parse_args().file.read_text())))
