"""Reconstruct epoll batches, continuations and the client write class of each callback."""
import argparse
from collections import defaultdict, deque
import json
import os
from pathlib import Path
import select
import struct
import subprocess
from types import SimpleNamespace

from cost_report import check_hashes
from fragments import git
from mixed import CLIENTS, DEPTH, MEASURE_MS, audit_mix, cases
from pipeline import hashes, load_batches
from placement import topology
from run import ROOT
from turns import BUILDS, audit, commands

MIXES = (75, 90, 95)
EVENT = struct.Struct("<8Q")


def cycle(share):
    # Match the client's accumulator, then start each accepted socket at
    # its own phase. The client connects serially before releasing work.
    period, credit = [], 0
    total = share + (100-share)*DEPTH
    while True:
        credit += share
        period.append(DEPTH if credit >= total else 1)
        credit %= total
        if credit == 0:
            return period


def stats(samples):
    values = sorted(samples)
    n = len(values)
    return dict(n=n, total=sum(values), p50=values[n//2], p99=values[n*99//100],
                p999=values[n*999//1000], maximum=values[-1])


def replay(events, share, budget, client):
    """Check callback order and label each completion by its originating write.

    Field seven carries the probe-specific measurement through unchanged.
    """
    period = cycle(share)
    steps = [i*len(period)//CLIENTS for i in range(CLIENTS)]
    left = [0]*CLIENTS
    writes = {1: [0]*CLIENTS, DEPTH: [0]*CLIENTS}
    pending = deque()
    previous = 0
    for event in events:
        poll, peer, offset, n, delay, elapsed, _, more = event
        if (poll < previous or not poll or peer >= CLIENTS or n > (budget or DEPTH)
                or more > 1 or elapsed <= 0):
            raise ValueError("invalid callback")
        if poll != previous:
            if pending:
                raise ValueError("unfinished turns at next poll")
            previous = poll
            seen, end, deferred = set(), 0, False
        if delay < end:
            raise ValueError("overlapping callbacks")
        end = delay + elapsed
        if offset:
            if not pending or pending.popleft() != (peer, offset):
                raise ValueError("out-of-order continuation")
            deferred = True
        elif deferred or peer in seen:
            raise ValueError("unexpected fresh callback")
        seen.add(peer)
        if more:
            if not budget or n != budget:
                raise ValueError("invalid yield")
            pending.append((peer, offset + n*1152))
        if not n:
            yield 0, event
            continue
        width = period[steps[peer] % len(period)]
        if not left[peer]:
            left[peer] = width
        if n > left[peer]:
            raise ValueError("crossed a client exchange")
        left[peer] -= n
        if not left[peer]:
            writes[width][peer] += 1
            steps[peer] += 1
        yield width, event
    if pending or any(left) or any(writes[w] != client[key]["socket_batches"]
                                   for key, w in (("single", 1), ("batch", DEPTH))):
        raise ValueError("incomplete callback trace or socket mismatch")


def summarize(events, share, budget, client):
    cpu_by_count = defaultdict(list)
    delays = defaultdict(list)
    prior_cpu = []
    resumed = zero_cpu = previous = 0
    for width, event in replay(events, share, budget, client):
        poll, _, offset, n, delay, _, cpu, _ = event
        if cpu < 0:
            raise ValueError("invalid callback CPU time")
        if poll != previous:
            previous, prior, batches = poll, 0, 0
        resumed += offset != 0
        # Two successful thread-clock reads can report the same timestamp.
        # Retain the raw delta and disclose the frequency of ties.
        zero_cpu += cpu == 0
        cpu_by_count[n].append(cpu)
        if not n:
            continue
        if width == 1:
            delays["all"].append(delay)
            delays["behind" if batches else "clear"].append(delay)
            prior_cpu.append(prior)
        else:
            batches += 1
            prior += cpu
    return dict(resumed=resumed, zero_cpu=zero_cpu, cpu={str(k): stats(v) for k, v in sorted(cpu_by_count.items())},
                delay={k: stats(v) for k, v in delays.items()}, preceding=stats(prior_cpu))


def schedule(groups):
    for i, p in enumerate(MIXES):
        for j, (core, _) in enumerate(groups):
            names = tuple(BUILDS)
            for name in names if (i+j) % 2 == 0 else names[::-1]:
                yield p, core, name


def observe(groups, step, binary, raw=None):
    share, core, name = step
    opts = SimpleNamespace(clients=CLIENTS, clients_cpu=dict(groups)[core])
    with subprocess.Popen(["taskset", "-c", core, binary, "json"], stdout=subprocess.PIPE) as proc:
        try:
            if not select.select([proc.stdout], [], [], 10)[0]:
                raise TimeoutError("callback probe did not start")
            port = int(proc.stdout.readline())
            client = load_batches(port, DEPTH, opts, cases(), MEASURE_MS, batch_percent=share)
            audit_mix(client, share)
            blob = proc.communicate(timeout=30)[0]
            if (proc.returncode or not 10000 <= port <= 65535 or len(blob) < 8
                    or int.from_bytes(blob[:8], "little") != CLIENTS or (len(blob)-8) % EVENT.size):
                raise ValueError("invalid callback log")
        finally:
            if proc.poll() is None:
                proc.kill()
    if raw:
        raw.mkdir(parents=True, exist_ok=True)
        (raw / f"{share}-{core}-{name}.bin").write_bytes(blob)
    summary = summarize(EVENT.iter_unpack(memoryview(blob)[8:]), share, BUILDS[name][1], client)
    return dict(percent=share, core=core, app=name, client=client, **summary)


def check_stats(group):
    if (set(group) != {"n", "total", "p50", "p99", "p999", "maximum"}
            or any(type(v) is not int or v < 0 for v in group.values())
            or not group["n"] or not group["maximum"] <= group["total"] <= group["maximum"] * group["n"]
            or not group["p50"] <= group["p99"] <= group["p999"] <= group["maximum"]):
        raise ValueError("invalid sample statistics")


def validate(timing, trace):
    audit(timing)
    check_hashes(trace, (*BUILDS, "Rust"))
    if (trace["groups"] != timing["groups"] or trace["sha256"]["Rust"] != timing["sha256"]["Rust"]
            or any(trace["sha256"][k] in timing["sha256"].values() for k in BUILDS)):
        raise ValueError("invalid trace builds or CPU placement")
    rows = trace["observations"]
    if [(r["percent"], r["core"], r["app"]) for r in rows] != list(schedule(timing["groups"])):
        raise ValueError("unexpected trace order")
    for r in rows:
        client, cpu, delay = r["client"], r["cpu"], r["delay"]
        audit_mix(client, r["percent"])
        maximum = BUILDS[r["app"]][1] or DEPTH
        if (not set(cpu) <= {str(i) for i in range(maximum+1)}
                or set(delay) != {"all", "clear", "behind"}):
            raise ValueError("unexpected callback groups")
        for group in [*cpu.values(), *delay.values(), r["preceding"]]:
            check_stats(group)
        if (sum(int(k)*v["n"] for k, v in cpu.items()) != client["count"]
                or type(r["zero_cpu"]) is not int or not 0 <= r["zero_cpu"] < sum(v["n"] for v in cpu.values())
                or not sum(v["total"] for v in cpu.values())
                or type(r["resumed"]) is not int or not 0 <= r["resumed"] <= cpu.get(str(maximum), {}).get("n", 0)
                or (r["resumed"] and not BUILDS[r["app"]][1])
                or r["preceding"]["n"] != client["single"]["count"]
                or delay["all"]["n"] != client["single"]["count"]
                or any(delay["clear"][k] + delay["behind"][k] != delay["all"][k] for k in ("n", "total"))):
            raise ValueError("inconsistent callback or delay totals")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--raw", type=Path, help="also keep the per-callback binary logs")
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    audit(timing)
    groups = timing["groups"]
    if topology(groups) != timing["cores"] or os.uname().release != timing["kernel"]:
        raise ValueError("use the same CPU topology and kernel")
    apps = commands(args.bin)
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, sha256=hashes(apps), observations=[])
    for step in schedule(groups):
        row = observe(groups, step, apps[step[-1]][0], args.raw)
        print(*step, row["client"]["count"], row["resumed"], row["delay"]["all"]["p99"], flush=True)
        data["observations"].append(row)
    if hashes(apps) != data["sha256"]:
        raise ValueError("probe binaries changed")
    validate(timing, data)
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
