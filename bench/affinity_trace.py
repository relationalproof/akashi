"""Align socket writes, client notifications and both sides' off-CPU intervals."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import tempfile

import affinity
from cost_report import check_hashes
import duel_trace
from fragments import git
from mixed import audit_mix
from pipeline import hashes
from placement import topology
from receive_capture import thread_switches
from receive_join import client_intervals, pool_intervals
from run import ROOT
from timeline_join import overlap
from turn_wait_trace import capture, script


def schedule(groups):
    modes = ("pool", "pinned")
    for i in range(2):
        for j, (core, _) in enumerate(groups):
            for mode in modes if (i+j) % 2 == 0 else modes[::-1]:
                for name in affinity.SERVERS if i == 0 else reversed(affinity.SERVERS):
                    yield i+1, core, mode, name


def record(timing, folder, out):
    affinity.validate(timing)
    groups = timing["groups"]
    apps = {name: [folder / name] for name in affinity.SERVERS}
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, cores=topology(groups),
                isolation=affinity.isolation(), kernel=os.uname().release, sha256=hashes(apps), trials=[])
    if out.exists():
        previous = json.loads((out / "manifest.json").read_text())
        if any(data[k] != previous[k] for k in data if k not in ("revision", "trials")):
            raise ValueError("probe binaries or host changed")
        data = previous
    else:
        out.mkdir(parents=True)
    validate(timing, data, raw=True)
    with tempfile.TemporaryDirectory() as tmp:
        server_path, client_path = Path(tmp)/"http.data", Path(tmp)/"load.data"
        for i, (number, core, mode, name) in enumerate(schedule(groups)):
            if i < len(data["trials"]):
                continue
            load = os.getloadavg()[0]
            pool = dict(groups)[core]
            client, records, events = capture(apps[name][0], core, pool, server_path, receive=True, share=0,
                                               server_tid=True, pin_workers=mode == "pinned", client_path=client_path)
            audit_mix(client, 0)
            affinity.check_workers(client, pool, mode)
            switches = thread_switches(script(client_path), workers_only=True)
            if set(switches) != {w["tid"] for w in client["placement"]}:
                raise ValueError("unmatched perf worker IDs")
            records = duel_trace.strip_banner(name, records)
            if len(records) != client["count"] * duel_trace.EVENT.size:
                raise ValueError("wrong server record count")
            marks = client.pop("timeline"), client.pop("reads"), events, switches
            (out / f"{i}.bin").write_bytes(records)
            (out / f"{i}.json").write_text(json.dumps(marks, separators=(",", ":")))
            data["trials"].append(dict(round=number, core=core, mode=mode, app=name, load1=load, client=client))
            if data["sha256"] != hashes(apps) or data["isolation"] != affinity.isolation():
                raise ValueError("probe binaries or isolation changed")
            manifest = out / "manifest.tmp"
            manifest.write_text(json.dumps(data, indent=2)+"\n")
            manifest.replace(out / "manifest.json")
            print(i+1, number, core, mode, name, client["count"], flush=True)


def intersect(threads):
    indexed = {}
    for tid, events in threads.items():
        ends = []
        for start, end, forced in events:
            if not 0 < start <= end or (ends and start < ends[-1]) or type(forced) is not bool:
                raise ValueError("invalid worker switch sequence")
            ends.append(end)
        if not ends:
            raise ValueError("empty worker switch trace")
        indexed[tid] = events, ends
    return indexed, pool_intervals(indexed)


def writes(records, events):
    ends = [end for _, end, _ in events]
    active = []
    wall = 0
    for *_, write, returned in duel_trace.EVENT.iter_unpack(records):
        ns = returned-write
        wall += ns
        active.append(ns - sum(overlap(events, ends, write, returned)))
    active.sort()
    n = len(active)
    return dict(wall=wall, active=sum(active), p50=active[n//2], p99=active[99*n//100])


def wakeups(cutoff, timeline, reads, switches):
    workers, pool = intersect(switches)
    totals = Counter()
    for (_, spans), (_, marks) in zip(timeline, reads, strict=True):
        for (sent, done), stamp in zip(spans, marks, strict=True):
            if stamp[5] not in workers:
                raise ValueError("missing client poll thread")
            if done-sent < cutoff:
                continue
            # Preserve the duel's TCP-arrival boundary, even for replies
            # observed before the server returns from write().
            arrival = stamp[0]
            parts = client_intervals(sent, done, arrival, stamp, workers, pool)
            totals.update({k: parts[k] for k in ("notice", "queue", "unmarked", "marked", "preempt",
                                                  "other", "pool_preempt", "pool_other", "read", "validate")})
            totals["n"] += 1
    return dict(totals)


def validate(timing, data, raw=False):
    affinity.validate(timing)
    check_hashes(data, (*affinity.SERVERS, "Rust"))
    rows = data["trials"]
    plan = list(schedule(timing["groups"]))
    if (any(timing[k] != data[k] for k in ("groups", "cores", "kernel", "isolation"))
            or timing["sha256"]["Rust"] != data["sha256"]["Rust"]
            or any(data["sha256"][app] in timing["sha256"].values() for app in affinity.SERVERS)
            or [(r["round"], r["core"], r["mode"], r["app"]) for r in rows] != (plan[:len(rows)] if raw else plan)):
        raise ValueError("unexpected trace order, binaries or host")
    for r in rows:
        affinity.check_workers(r["client"], dict(data["groups"])[r["core"]], r["mode"])
        if raw:
            continue
        duel_trace.validate_row(r)
        w, call = r["wake"], r["writes"]
        if (any(type(n) is not int or n < 0 for n in (*w.values(), *call.values()))
                or not 0 <= w["marked"] <= w["n"] == r["n"]
                or w["pool_preempt"] + w["pool_other"] > w["notice"]
                or w["preempt"] + w["other"] > w["queue"]
                or w["notice"] + w["queue"] + w["unmarked"] != r["to_poll_ns"]
                or r["to_poll_ns"] + w["read"] + w["validate"] != r["stages"]["receive"]["wall"]
                or not 0 < call["p50"] <= call["p99"] <= call["active"] <= call["wall"]
                or call["wall"] < r["write_total_ns"]):
            raise ValueError("inconsistent write or wake accounting")


def replay(timing, folder):
    data = json.loads((folder / "manifest.json").read_text())
    validate(timing, data, raw=True)
    for i, row in enumerate(data["trials"]):
        spans, reads, events, switches = json.loads((folder / f"{i}.json").read_text())
        records = (folder / f"{i}.bin").read_bytes()
        workers = {int(k): v for k, v in switches.items()}
        if set(workers) != {w["tid"] for w in row["client"]["placement"]}:
            raise ValueError("unmatched switch threads")
        row.update(duel_trace.join(row["client"], records, spans, reads, events))
        row.update(writes=writes(records, events), wake=wakeups(row["cutoff_ns"], spans, reads, workers))
        print(i+1, row["app"], row["mode"], row["n"], flush=True)
    validate(timing, data)
    return data


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    if args.bin:
        record(timing, args.bin, args.raw)
    args.out.write_text(json.dumps(replay(timing, args.raw), indent=2)+"\n")
