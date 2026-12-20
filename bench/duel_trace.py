"""Join single-request socket traces with the HTTP worker's Linux switches."""
import argparse
from bisect import bisect_right
import json
from math import isfinite
import os
from pathlib import Path
import re
import struct
import tempfile

from cost_report import check_hashes
import duel
from fragments import git
from mixed import CLIENTS, audit_mix
from pipeline import hashes
from placement import topology
from run import ROOT
from timeline_join import overlap
from turn_wait_trace import capture

EVENT = struct.Struct("<8Q")
STAGES = ("before_read", "read", "http", "route", "json", "frame", "deliver", "receive")


def schedule(groups):
    for i in range(4):
        for j, (core, _) in enumerate(groups):
            for name in duel.SERVERS if (i+j) % 2 == 0 else reversed(duel.SERVERS):
                yield i+1, core, name


def strip_banner(name, records):
    if name == "Ohkami":
        return re.sub(rb"^\[ohkami:INFO\] start serving on 127\.0\.0\.1:[0-9]{5}\n", b"", records)
    return records


def record(timing, folder, out):
    duel.validate(timing)
    groups = timing["groups"]
    apps = {name: [folder / name] for name in duel.SERVERS}
    out.mkdir(parents=True)
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, cores=topology(groups),
                kernel=os.uname().release, sha256=hashes(apps), trials=[])
    with tempfile.TemporaryDirectory() as tmp:
        for i, (number, core, name) in enumerate(schedule(groups)):
            load = os.getloadavg()[0]
            client, records, events = capture(apps[name][0], core, dict(groups)[core],
                                               Path(tmp)/"perf.data", receive=True, share=0, server_tid=True)
            audit_mix(client, 0)
            records = strip_banner(name, records)
            marks = client.pop("timeline"), client.pop("reads"), events
            (out / f"{i}.bin").write_bytes(records)
            (out / f"{i}.json").write_text(json.dumps(marks, separators=(",", ":")))
            data["trials"].append(dict(round=number, core=core, app=name, load1=load, client=client))
            print(i+1, number, core, name, client["count"], flush=True)
    if data["sha256"] != hashes(apps):
        raise ValueError("probe binaries changed")
    (out / "manifest.json").write_text(json.dumps(data, indent=2) + "\n")


def join(client, records, timeline, receipts, events):
    audit_mix(client, 0)
    ports = [port for port, _ in timeline]
    if (len(ports) != CLIENTS or len(set(ports)) != CLIENTS or [p for p, _ in receipts] != ports
            or len(records) != client["count"] * EVENT.size):
        raise ValueError("incomplete trace or duplicate ports")
    streams = {}
    for i, (port, spans) in enumerate(timeline):
        marks = receipts[i][1]
        if (len(spans) != client["single"]["socket_batches"][i] or len(marks) != len(spans)
                or any(a[1] > b[0] for a, b in zip(spans, spans[1:]))):
            raise ValueError("invalid socket spans")
        streams[port] = iter(zip(spans, marks))
    ends = []
    for a, b, forced in events:
        if not 0 < a <= b or (ends and ends[-1] > a) or type(forced) is not bool:
            raise ValueError("invalid switch sequence")
        ends.append(b)
    if not ends:
        raise ValueError("no switch coverage")
    last = 0
    samples = []
    service = []
    for port, begin, read, route, handler, encoded, write, returned in EVENT.iter_unpack(records):
        pair = next(streams[port], None) if port in streams else None
        if not pair:
            raise ValueError("unexpected server record")
        (sent, done), (arrival, wake, poll, first, final, tid, reads) = pair
        # The server can be inside a read when the request is sent. The
        # reply can reach the peer before write returns. Split at arrival.
        if (not last <= begin <= read <= route <= handler <= encoded <= write <= returned
                or not 0 < sent <= read or not write <= arrival <= first <= final <= done
                or not sent <= poll <= first or (wake and not sent <= wake <= first)
                or reads < 1 or tid < 1):
            raise ValueError("invalid request chronology")
        last = returned
        service.append((begin, write, returned))
        points = (sent, max(sent, begin), read, route, handler, encoded, write, arrival, done)
        samples.append((done-sent, points, returned-write, max(poll, arrival)-arrival))
    if not any(p[0] < ends[-1] and events[0][0] < p[-1] for _, p, _, _ in samples):
        raise ValueError("unaligned switches")
    return aggregate(samples, events, ends, service)


def preceding(service, tail, events, ends):
    """Count on-CPU work on earlier requests while each tail request waits."""
    returns = [row[-1] for row in service]
    totals = [0, 0]
    for points, _, _ in tail:
        start, stop = points[:2]
        index = bisect_right(returns, start)
        while index < len(service) and service[index][0] < stop:
            begin, write, returned = service[index]
            for i, (a, b) in enumerate(((begin, write), (write, returned))):
                a, b = max(start, a), min(stop, b)
                if b > a:
                    totals[i] += b-a-sum(overlap(events, ends, a, b))
            index += 1
    return totals


def aggregate(samples, events, ends, service):
    cutoff = sorted(ns for ns, *_ in samples)[99*len(samples)//100]
    tail = [(p, call, delay) for ns, p, call, delay in samples if ns >= cutoff]
    stages = {}
    for i, name in enumerate(STAGES):
        times = sorted(p[i+1]-p[i] for _, p, _, _ in samples)
        spans = [(p[i], p[i+1]) for p, _, _ in tail]
        preempt, other = map(sum, zip(*(overlap(events, ends, a, b) for a, b in spans)))
        stages[name] = dict(median_ns=times[len(times)//2], wall=sum(b-a for a, b in spans),
                            preempt=preempt, other=other)
    writes = sorted(call for _, _, call, _ in samples)
    prior, sending = preceding(service, tail, events, ends)
    return dict(prior_ns=prior, prior_write_ns=sending, to_poll_ns=sum(delay for _, _, delay in tail),
                cutoff_ns=cutoff, n=len(tail), stages=stages, write_median_ns=writes[len(writes)//2],
                write_total_ns=sum(call for _, call, _ in tail), switches=len(events),
                total_ns=sum(p[-1]-p[0] for p, _, _ in tail),
                majority=sum(2*overlap(events, ends, p[0], p[1])[0] >= p[-1]-p[0] for p, _, _ in tail))


def validate(timing, data):
    duel.validate(timing)
    check_hashes(data, (*duel.SERVERS, "Rust"))
    if (any(data[k] != timing[k] for k in ("groups", "cores", "kernel"))
            or data["sha256"]["Rust"] != timing["sha256"]["Rust"]
            or any(data["sha256"][k] in timing["sha256"].values() for k in duel.SERVERS)
            or [(r["round"], r["core"], r["app"]) for r in data["trials"]] != list(schedule(timing["groups"]))):
        raise ValueError("unexpected probe placement, order or binaries")
    for row in data["trials"]:
        validate_row(row)


def validate_row(row):
    audit_mix(row["client"], 0)
    count = row["client"]["count"]
    stages = row["stages"]
    before = stages["before_read"]
    if (not isfinite(row["load1"]) or row["load1"] < 0
            or any(type(row[k]) is not int or row[k] < 0 for k in ("prior_ns", "prior_write_ns", "to_poll_ns", "majority"))
            or row["prior_ns"] + row["prior_write_ns"] + before["preempt"] + before["other"] > before["wall"]
            or row["to_poll_ns"] > stages["receive"]["wall"]
            or any(type(row[k]) is not int or row[k] <= 0 for k in
            ("n", "cutoff_ns", "total_ns", "write_total_ns", "write_median_ns", "switches"))
            or not count - 99*count//100 <= row["n"] <= count
            or not 0 <= row["majority"] <= row["n"]
            or row["total_ns"] < row["n"] * row["cutoff_ns"]
            or tuple(stages) != STAGES or sum(s["wall"] for s in stages.values()) != row["total_ns"]
            or 2*stages["before_read"]["preempt"] < row["majority"] * row["cutoff_ns"]):
        raise ValueError("invalid tail coverage")
    for stage in stages.values():
        if (any(type(stage[k]) is not int or stage[k] < 0 for k in ("median_ns", "wall", "preempt", "other"))
                or stage["preempt"] + stage["other"] > stage["wall"]):
            raise ValueError("invalid stage or switch overlap")


def replay(timing, folder):
    data = json.loads((folder / "manifest.json").read_text())
    for i, row in enumerate(data["trials"]):
        marks = json.loads((folder / f"{i}.json").read_text())
        row.update(join(row["client"], (folder / f"{i}.bin").read_bytes(), *marks))
        print(i+1, row["app"], row["n"], row["cutoff_ns"], flush=True)
    validate(timing, data)
    return data


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path, help="capture fresh data before replay")
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    if args.bin:
        record(timing, args.bin, args.raw)
    args.out.write_text(json.dumps(replay(timing, args.raw), indent=2) + "\n")
