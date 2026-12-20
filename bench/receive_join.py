"""Partition the post-callback interval of the same end-to-end p99.9 singles."""
import argparse
import json
from pathlib import Path
import struct

from mixed import CLIENTS, audit_mix
from placement import cpu_list
from receive_capture import thread_switches
from timeline_join import overlap
from turn_trace import replay
from turn_wait import SHARE
from turn_wait_trace import callbacks
from turns import BUILDS

EVENT = struct.Struct("<9Q")
STAGES = ("delivery", "notice", "queue", "unmarked", "read", "validate")


def pool_intervals(threads):
    """Intersect complete off-CPU spans of all client workers.

    Label an intersection as preempted if at least one thread switched
    out with that flag. Gaps outside complete switch pairs never count.
    """
    edges = []
    for events, _ in threads.values():
        for start, end, preempt in events:
            edges.extend(((start, 1, int(preempt)), (end, -1, -int(preempt))))
    last = off = forced = 0
    spans = []
    for stamp, delta, preempt in sorted(edges):
        if off == len(threads) and stamp > last:
            spans.append((last, stamp, forced > 0))
        off += delta
        forced += preempt
        last = stamp
    return spans, [end for _, end, _ in spans]


def partition(sent, done, write, end, marks, threads, pool):
    arrival, reads = marks[0], marks[-1]
    if not sent <= write <= arrival:
        raise ValueError("invalid receipt or switch thread")
    return dict(**client_intervals(sent, done, min(end, done), marks, threads, pool),
                split=int(reads > 1), by_end=int(arrival <= end), wire=arrival-write)


def client_intervals(sent, done, start, marks, threads, pool):
    arrival, wake, poll, first, last, tid, reads = marks
    if (not sent <= arrival <= first <= last <= done or not sent <= start <= done
            or not sent <= poll <= first or (wake and not sent <= wake <= first)
            or tid not in threads or reads < 1):
        raise ValueError("invalid receipt or switch thread")
    rx = max(start, arrival)
    ready = max(rx, poll)
    # A ready-on-entry read needs no wake. Also keep races where the
    # notification cannot be bracketed by this packet and this poll.
    marked = arrival <= wake <= poll
    notified = max(rx, wake) if marked else rx
    queued = ready if marked else rx
    points = (start, rx, notified, queued, ready, max(start, last), done)
    spans = {name: b-a for name, a, b in zip(STAGES, points, points[1:])}
    events, ends = threads[tid]
    forced, other = overlap(events, ends, notified, queued)
    stalled, sleeping = overlap(*pool, rx, notified)
    return dict(**spans, preempt=forced, other=other, pool_preempt=stalled, pool_other=sleeping, marked=int(marked))


def summarize(row, timeline, reads, records, switches, workers):
    client = row["client"]
    audit_mix(client, SHARE)
    ports = {port: i for i, (port, _) in enumerate(timeline)}
    if len(ports) != CLIENTS or len(timeline) != CLIENTS or bool(reads) != row["enabled"]:
        raise ValueError("unexpected socket or trace count")
    if reads and [port for port, _ in reads] != list(ports):
        raise ValueError("mismatched receive ports")
    for i, (_, pairs) in enumerate(timeline):
        if (len(pairs) != client["single"]["socket_batches"][i] or (reads and len(reads[i][1]) != len(pairs))
                or any(a[1] > b[0] for a, b in zip(pairs, pairs[1:]))):
            raise ValueError("invalid per-socket timeline")
    tids = {m[5] for _, batch in reads for m in batch} if reads else set()
    if len(switches) != workers or (reads and tids != switches.keys()):
        raise ValueError("incomplete worker thread coverage")
    threads = {tid: (switches[tid], [end for _, end, _ in switches[tid]]) for tid in switches}
    pool = pool_intervals(threads)
    samples = []
    indices = [0]*CLIENTS
    for width, event in replay(callbacks(records, ports, EVENT), SHARE, BUILDS[row["app"]][1], client):
        poll, peer, _, _, delay, elapsed, write, _ = event
        begin = poll + delay
        end = begin + elapsed
        if write and not begin <= write <= end:
            raise ValueError("write outside callback")
        if width != 1:
            continue
        i = indices[peer]
        indices[peer] += 1
        sent, done = timeline[peer][1][i]
        if not 0 < sent <= poll <= begin <= write < done:
            raise ValueError("unmatched single or missing write")
        detail = partition(sent, done, write, end, reads[peer][1][i], threads, pool) if reads else {}
        pool_off = sum(overlap(*pool, min(end, done), done))
        samples.append(dict(elapsed=done-sent, receive=max(done-end, 0), pool_off=pool_off, **detail))
    if indices != client["single"]["socket_batches"]:
        raise ValueError("unmatched single completions")
    cutoff = sorted(s["elapsed"] for s in samples)[999*len(samples)//1000]
    tail = [s for s in samples if s["elapsed"] >= cutoff]

    def totals(values):
        return dict(n=len(values), **{k: sum(s[k] for s in values) for k in values[0]})

    return dict(cutoff=cutoff, all=totals(samples), tail=totals(tail))


def analyze(folder):
    data = json.loads((folder / "manifest.json").read_text())
    for i, row in enumerate(data["trials"]):
        timeline, reads = json.loads((folder / f"{i}.json").read_text())
        intervals = thread_switches((folder / f"{i}.perf").read_text(), workers_only=True)
        workers = len(cpu_list(dict(data["groups"])[row["core"]]))
        row.update(summarize(row, timeline, reads, (folder / f"{i}.bin").read_bytes(), intervals, workers))
        print(i+1, row["app"], row["tail"]["n"], row["tail"]["receive"], flush=True)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(analyze(args.folder), indent=2) + "\n")
