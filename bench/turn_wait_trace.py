"""Join individual single POSTs to epoll calls and worker context switches."""
import argparse
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile

from cost_report import check_hashes
from cross import RUST
from fragments import git
from mixed import CLIENTS, DEPTH, MEASURE_MS, audit_mix, cases
from pipeline import hashes
from placement import cpu_list, topology
from run import ROOT
from tail import switches
from timeline_join import overlap
from turn_trace import EVENT, replay
from turn_wait import SHARE, audit
from turns import BUILDS, commands

STAGES = ("before", "epoll", "queue", "callback", "receive")


def schedule(groups):
    for i in range(2):
        for j, (core, _) in enumerate(groups):
            apps = tuple(BUILDS)
            for name in apps if (i+j) % 2 == 0 else apps[::-1]:
                yield i+1, core, name


def capture(binary, core, pool, path, *, receive=None, share=SHARE, server_tid=False,
            pin_workers=None, client_path=None):
    with subprocess.Popen(["taskset", "-c", core, binary, "json"], stdout=subprocess.PIPE) as worker:
        try:
            if not select.select([worker.stdout], [], [], 10)[0]:
                raise TimeoutError("worker startup")
            port = int(worker.stdout.readline())
            if not 10000 <= port <= 65535:
                raise ValueError("five-digit port required")
            config = dict(Port=port, Clients=CLIENTS, WarmMS=0, MeasureMS=MEASURE_MS,
                          Cases=cases(), Meter=False, ReuseBody=False, Trace=True, Phases=True,
                          BatchPercent=share, Pipeline=DEPTH)
            # The receive study records client threads, including their switches
            # before a task resumes. The earlier study targets just the worker.
            target = ["-p", str(worker.pid)] if receive is None else []
            if server_tid:
                # Limit the recording to the HTTP thread even if the process
                # also runs a signal handler on another thread.
                target = ["-t", str(worker.pid)]
            if receive is not None:
                config["ReceiveTrace"] = receive
            if pin_workers is not None:
                config["PinWorkers"] = pin_workers
            perf = ["perf", "record", "-q", "-m", "64", "--switch-events", "-e", "dummy:u",
                    "--clockid", "realtime"]
            cmd = [*perf, *target, "-o", path, "--"]
            if client_path is not None:
                # The outer recorder watches only the HTTP thread. The inner
                # recorder follows the load process and its Tokio workers.
                if not server_tid or client_path == path:
                    raise ValueError("expected separate HTTP and client recordings")
                cmd.extend([*perf, "-o", client_path, "--"])
            cmd.extend(["taskset", "-c", pool, RUST])
            raw = subprocess.check_output(cmd, input=json.dumps(config).encode(), timeout=30,
                                          env=dict(os.environ, TOKIO_WORKER_THREADS=str(len(cpu_list(pool)))))
            records = worker.communicate(timeout=30)[0]
            if worker.returncode:
                raise ValueError("worker failed")
        finally:
            if worker.poll() is None:
                worker.kill()
    events = script(path)
    return json.loads(raw), records, list(switches(events)) if receive is None or server_tid else events


def script(path):
    return subprocess.check_output(["perf", "script", "-i", path, "--show-switch-events",
                                    "--show-lost-events", "--ns"], text=True)


def callbacks(records, ports, layout=EVENT):
    if len(records) < 8 or int.from_bytes(records[:8], "little") != CLIENTS or (len(records)-8) % layout.size:
        raise ValueError("bad trace length or peer count")
    last = previous = entry = 0
    for record in layout.iter_unpack(memoryview(records)[8:]):
        port, wait, poll, begin, end, offset, count, more = record[:8]
        if (port not in ports or not 0 < wait <= poll <= begin < end or begin < last
                or (wait != entry if poll == previous else wait < last)):
            raise ValueError("invalid worker chronology or port")
        last, previous, entry = end, poll, wait
        yield poll, ports[port], offset, count, begin-poll, end-begin, record[-1] if layout != EVENT else wait, more


def split(sent, done, wait, poll, begin, end, events, ends):
    # The client can finish while the worker is still returning from write().
    if not (0 < sent <= poll <= begin < done and wait <= poll and begin < end):
        raise ValueError("invalid single timeline")
    points = (sent, max(sent, wait), poll, begin, min(end, done), done)
    parts = []
    for a, b in zip(points, points[1:]):
        forced, other = overlap(events, ends, a, b)
        parts.append((b-a, forced, other))
    return done-sent, parts


def join(client, timeline, records, events, budget):
    audit_mix(client, SHARE)
    ports = {port: i for i, (port, _) in enumerate(timeline)}
    if len(ports) != CLIENTS or len(timeline) != CLIENTS:
        raise ValueError("missing or duplicate peer")
    ends = []
    for start, end, forced in events:
        if start > end or (ends and start < ends[-1]) or type(forced) is not bool:
            raise ValueError("invalid worker switch interval")
        ends.append(end)
    if not ends:
        raise ValueError("no worker switches")
    spans = []
    for i, (_, pairs) in enumerate(timeline):
        if len(pairs) != client["single"]["socket_batches"][i]:
            raise ValueError("socket sample mismatch")
        if any(a[1] > b[0] for a, b in zip(pairs, pairs[1:])):
            raise ValueError("overlapping single requests")
        spans.append(iter(pairs))
    rows = []
    for width, event in replay(callbacks(records, ports), SHARE, budget, client):
        if width == 1:
            poll, peer, _, _, delay, elapsed, wait, _ = event
            sent, done = next(spans[peer])
            begin = poll + delay
            rows.append(split(sent, done, wait, poll, begin, begin+elapsed, events, ends))
    if (any(next(stream, None) is not None for stream in spans)
            or not any(sent < ends[-1] and done > events[0][0] for _, pairs in timeline for sent, done in pairs)):
        raise ValueError("unused singles or unaligned perf capture")
    return rows


def aggregate(rows):
    # Include all ties in the slowest 0.1%. Each phase uses exactly that set.
    cutoff = sorted(ns for ns, _ in rows)[999*len(rows)//1000]
    tail = [parts for ns, parts in rows if ns >= cutoff]
    stages = {}
    for i, name in enumerate(STAGES):
        wall, forced, other = map(sum, zip(*(parts[i] for parts in tail)))
        stages[name] = dict(wall=wall, preempt=forced, other=other)
    majority = sum(2*sum(p[1] for p in parts[:4]) >= sum(p[0] for p in parts) for parts in tail)
    return dict(cutoff=cutoff, n=len(tail), majority=majority, stages=stages)


def validate(timing, trace):
    audit(timing)
    check_hashes(trace, (*BUILDS, "Rust"))
    rows = trace["observations"]
    if (trace["groups"] != timing["groups"]
            or any(trace["sha256"][name] in timing["sha256"].values() for name in BUILDS)
            or [(r["round"], r["core"], r["app"]) for r in rows] != list(schedule(timing["groups"]))):
        raise ValueError("unexpected probe binaries, placement or order")
    for row in rows:
        audit_mix(row["client"], SHARE)
        samples = row["client"]["single"]["count"]
        if (any(type(row[k]) is not int for k in ("n", "majority", "cutoff"))
                or not samples - 999*samples//1000 <= row["n"] <= samples
                or not 0 <= row["majority"] <= row["n"] or row["cutoff"] <= 0
                or set(row["stages"]) != set(STAGES)):
            raise ValueError("invalid tail sample")
        for stage in row["stages"].values():
            if (set(stage) != {"wall", "preempt", "other"}
                    or any(type(n) is not int or n < 0 for n in stage.values())
                    or stage["wall"] < stage["preempt"] + stage["other"]):
                raise ValueError("invalid phase overlap")
        if (sum(s["wall"] for s in row["stages"].values()) < row["n"]*row["cutoff"]
                or 2*sum(row["stages"][k]["preempt"] for k in STAGES[:4]) < row["majority"]*row["cutoff"]):
            raise ValueError("inconsistent tail totals")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    audit(timing)
    groups = timing["groups"]
    if topology(groups) != timing["cores"] or os.uname().release != timing["kernel"]:
        raise ValueError("use the timing host and CPU groups")
    apps = commands(args.bin)
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, sha256=hashes(apps), observations=[])
    with tempfile.TemporaryDirectory() as tmp:
        for i, core, name in schedule(groups):
            client, records, events = capture(apps[name][0], core, dict(groups)[core], Path(tmp)/"perf.data")
            timeline = client.pop("timeline")
            if args.raw:
                args.raw.mkdir(exist_ok=True, parents=True)
                path = args.raw / f"{i}-{core}-{name}"
                path.with_suffix(".bin").write_bytes(records)
                path.with_suffix(".json").write_text(json.dumps([client, timeline, events]))
            result = aggregate(join(client, timeline, records, events, BUILDS[name][1]))
            print(i, core, name, result["n"], result["majority"], result["cutoff"], flush=True)
            data["observations"].append(dict(round=i, core=core, app=name, client=client, **result))
    if data["sha256"] != hashes(apps):
        raise ValueError("trace builds changed")
    validate(timing, data)
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
