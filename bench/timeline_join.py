"""Match per-socket timelines and intersect worker phases with Linux switch intervals."""
import argparse
from bisect import bisect_right
from collections import defaultdict
import json
from pathlib import Path
import struct

from timeline import schedule

STAGES = ("release", "busy", "dispatch", "before_wait", "epoll", "batch", "read", "handler", "write", "receive")
SERVICE = ("read", "handler", "write")


def overlap(events, ends, start, stop):
    i = bisect_right(ends, start)
    forced = other = 0
    while i < len(events) and events[i][0] < stop:
        begin, end, preempt = events[i]
        ns = min(end, stop) - max(start, begin)
        if preempt:
            forced += ns
        else:
            other += ns
        i += 1
    return forced, other


def join(traces, worker, events, warm, count, clients):
    if len(traces) != clients or not events:
        raise ValueError("missing sockets or switches")
    ends = []
    for start, end, preempt in events:
        if start > end or (ends and start < ends[-1]) or type(preempt) is not bool:
            raise ValueError("invalid switch sequence")
        ends.append(end)
    sockets = defaultdict(list)
    last = 0
    for port, wait, poll, begin, read, decoded, wrote in struct.iter_unpack("<7Q", worker):
        if not (wait <= poll <= begin <= read <= decoded <= wrote and last <= begin):
            raise ValueError("invalid worker chronology")
        sockets[port].append((wait, poll, begin, read, decoded, wrote))
        last = wrote
    for index, (port, requests) in enumerate(traces):
        records = sockets.pop(port, [])
        # Warmup and measurement use a single continuous round-robin sequence.
        skipped = (warm + clients - 1 - index) // clients
        expected = (warm + count + clients - 1 - index) // clients
        if len(records) != expected or skipped + len(requests) != expected or not requests:
            raise ValueError("unmatched socket trace")
        previous = 0
        for marks, stamps in zip(requests, records[skipped:]):
            due, released, available, sent, done = marks
            wait, poll, begin, read, decoded, wrote = stamps
            if not (due <= released <= available <= sent <= poll and decoded <= done
                    and (not previous or available == max(previous, released))):
                raise ValueError("invalid client/worker chronology")
            previous = done
            # A client can finish before write() returns. Clip only the scheduled
            # timeline. Keep the worker's full syscall for its own distribution.
            points = (due, released, available, sent, max(wait, sent), poll, begin,
                      read, decoded, min(wrote, done), done)
            spans = [b-a for a, b in zip(points, points[1:])]
            parts = [read-begin, decoded-read, wrote-decoded]
            off = [overlap(events, ends, a, b) for a, b in zip(stamps[2:], stamps[3:])]
            yield (done-due, spans, parts, off, overlap(events, ends, sent, begin))
    if sockets:
        raise ValueError("unused socket trace")


def percentile(values):
    values = sorted(values)
    return values[999 * len(values) // 1000]


def summarize(traces, worker, events, row, clients):
    rows = list(join(traces, worker, events, row["warm_count"], row["count"], clients))
    if len(rows) != row["count"]:
        raise ValueError("incomplete schedule")
    # Every due time was derived from the same Rust Instant. Check the port
    # order too, including the wrap when warmup ends partway through a cycle.
    warm, rate = row["warm_count"], row["rate"]
    origin = traces[warm % clients][1][0][0] - warm * 10**9 // rate
    for i, (_, requests) in enumerate(traces):
        first = warm + (i - warm) % clients
        for j, marks in enumerate(requests):
            if marks[0] != origin + (first + j * clients) * 10**9 // rate:
                raise ValueError("unexpected socket schedule")
    if not (events[0][0] < traces[0][1][-1][-1] and events[-1][1] > traces[0][1][0][0]):
        raise ValueError("switch clock does not overlap requests")
    cutoff = percentile(r[0] for r in rows)
    slow = [r for r in rows if r[0] >= cutoff]
    stages = dict(zip(STAGES, map(sum, zip(*(r[1] for r in slow)))))
    reference = row["tail999"]
    if (cutoff != reference["cutoff_ns"] or len(slow) != reference["count"]
            or sum(stages.values()) != reference["total_ns"]
            or any(stages[k] != reference[k + "_ns"] for k in STAGES[:3])):
        raise ValueError("scheduled tail disagrees with client")
    before = [sum(items) for items in zip(*(r[4] for r in slow))]
    wall = [sum(r[2]) for r in rows]
    active = [ns - sum(map(sum, r[3])) for ns, r in zip(wall, rows)]
    worker_cutoff = percentile(wall)
    selected = [i for i, ns in enumerate(wall) if ns >= worker_cutoff]
    active_cutoff = percentile(active)
    running = [i for i, ns in enumerate(active) if ns >= active_cutoff]

    def totals(group):
        return dict(zip(SERVICE, map(sum, zip(*group))))

    phases = totals(rows[i][2] for i in selected)
    forced = totals([x for x, y in rows[i][3]] for i in selected)
    other = totals([y for x, y in rows[i][3]] for i in selected)
    # Select again after subtracting switch overlap from every request.
    adjusted = totals([ns-sum(off) for ns, off in zip(rows[i][2], rows[i][3])] for i in running)
    return dict(scheduled_ns=stages, before_service_off_ns=before, switches=len(events),
                clipped=sum(r[1][8] < r[2][2] for r in rows),
                worker_p999_ns=worker_cutoff, active_p999_ns=active_cutoff,
                active_tail=len(running), active_ns=adjusted,
                worker_tail=len(selected), both=sum(rows[i][0] >= cutoff for i in selected),
                worker_ns=phases, preempt_ns=forced, other_off_ns=other)


def process(folder):
    data = json.loads((folder / "manifest.json").read_text())
    opts = data["options"]
    rows = data["trials"]
    if [(r["round"], r["rate"], r["app"]) for r in rows] != list(schedule(opts["rounds"], opts["rates"])):
        raise ValueError("invalid trace order")
    for row in rows:
        path = folder / f'{row["round"]}-{row["rate"]}-{row["app"]}'
        traces, events = json.loads(path.with_suffix(".json").read_text())
        row.update(summarize(traces, path.with_suffix(".bin").read_bytes(), events, row, opts["clients"]))
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(process(args.folder), indent=2) + "\n")
