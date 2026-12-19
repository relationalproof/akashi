# Where the worker spends time on slow requests

**Only 8 of 1,440 requests in the scheduled p99.9 tail also reached worker p99.9.** On this shared host, 54.33% of the scheduled tail's elapsed time passed before the client even started its write. The worker's own read, handler and write accounted for 0.23%. A slow response can also reflect time spent waiting for earlier work on the same thread.

We kept the default buffers. At 30,000 scheduled requests per second the borrowed build lowered the worker's switch-adjusted p99.9 in only 3 of 12 pairs. The [earlier uninstrumented comparison](../borrowed/README.md) remains the basis for memory and end-to-end results. These new builds add timestamp calls, assertions, a trace log and perf recording. They help locate delays and can change their magnitude.

## How to read the results

The [default worker](../../src/runtime.rt) reserves buffers per connection. The [shared experiment](../transport/shared.patch) moves vectors between each connection and its worker. The [borrowed experiment](../transport/borrowed.patch) borrows worker storage for complete requests and retains private data when input or output stalls.

- **Scheduled** runs from the intended arrival until the client reads the full response.
- **Worker** runs from inside the socket readiness callback just before read preparation through the return from the final write. It excludes epoll, earlier events in the batch and cleanup after the write.
- **Adjusted** subtracts the intersection of that worker interval with every complete off-CPU interval recorded for the worker. We recompute the percentile over all requests. This estimate includes time in kernel code, interrupts and measurement overhead. It cannot predict the latency of an isolated CPU.

The first table gives the median of six per-trial p99.9 values per build, placement and rate. Each paired change is the median of within-round ratios minus one. Parentheses count pairs with a lower value. Paired changes can have a different sign from comparisons of the absolute columns.

The next two tables sum elapsed nanoseconds across requests at or above each trial's own cutoff, including ties. Durations overlap across connections. The scheduled tail splits at the start of the client write, entry to the matching epoll wait, its return, service start, worker write completion and client completion. If the worker is already waiting when the client sends, the before-wait stage is zero. The epoll interval includes waiting for data and any delay resuming the worker. If the client finishes first, we clip the write to the client completion time only in the scheduled breakdown.

For the worker tail, **preempted** and **other off CPU** divide observed switch intervals by total worker tail time. Only the former has Linux's preemption flag. The latter can include blocking and the wait to run again. These records do not identify when a sleeping thread became runnable. The final three columns use a separately selected adjusted tail and divide by its adjusted duration. Read includes buffer preparation. Handler covers HTTP decoding, validation, routing, response construction and input bookkeeping. Write covers the socket write loop through the timestamp after it returns.

## Results

1,440,000 measured requests in 72 trials. Host load ranged from 65.4 to 89.1. The largest clock bracket or offset change was 50 ns. Clients finished before the worker recorded write completion 3,670 times.

| CPU | Requests/s | Build | Scheduled µs | Worker µs | Paired vs. default | Adjusted µs | Paired vs. default |
|---:|---:|---|---:|---:|---:|---:|---:|
| 14 | 10,000 | default | 5,736.1 | 118.4 | — | 42.6 | — |
| 14 | 10,000 | shared | 3,074.9 | 133.8 | +14.9% (2/6) | 43.1 | +16.0% (3/6) |
| 14 | 10,000 | borrowed | 4,020.0 | 95.1 | -6.2% (3/6) | 34.7 | -6.0% (4/6) |
| 14 | 30,000 | default | 5,674.1 | 113.2 | — | 39.2 | — |
| 14 | 30,000 | shared | 8,079.9 | 102.4 | -17.0% (5/6) | 34.7 | +0.5% (3/6) |
| 14 | 30,000 | borrowed | 10,033.9 | 121.9 | -3.5% (3/6) | 41.0 | +20.5% (1/6) |
| 6 | 10,000 | default | 3,549.9 | 263.9 | — | 39.8 | — |
| 6 | 10,000 | shared | 3,792.8 | 174.0 | -11.5% (3/6) | 29.4 | -11.3% (4/6) |
| 6 | 10,000 | borrowed | 3,013.8 | 218.8 | -17.4% (4/6) | 38.9 | -19.6% (4/6) |
| 6 | 30,000 | default | 3,598.1 | 81.8 | — | 27.9 | — |
| 6 | 30,000 | shared | 5,090.8 | 90.0 | -21.5% (4/6) | 26.2 | -5.4% (4/6) |
| 6 | 30,000 | borrowed | 7,993.0 | 101.0 | +42.9% (2/6) | 30.1 | +7.9% (2/6) |

### Requests at or above scheduled p99.9

| Build | Also in worker tail | Before send | Before wait | In epoll | In batch | Service | Receive |
|---|---:|---:|---:|---:|---:|---:|---:|
| default | 4/480 | 43.52% | 21.21% | 13.44% | 12.31% | 0.42% | 9.10% |
| shared | 1/480 | 70.50% | 3.30% | 11.37% | 2.81% | 0.18% | 11.82% |
| borrowed | 3/480 | 50.26% | 13.07% | 8.23% | 1.85% | 0.13% | 26.46% |
| All | 8/1440 | 54.33% | 12.53% | 10.68% | 5.18% | 0.23% | 17.06% |

The worker was off CPU for 82.8% of the combined time from send to service start.

### Worker p99.9 before and after accounting for switches

| Build | Preempted | Other off CPU | Adjusted read | Adjusted handler | Adjusted write |
|---|---:|---:|---:|---:|---:|
| default | 87.30% | 2.36% | 5.04% | 11.22% | 83.75% |
| shared | 89.14% | 0.10% | 5.35% | 12.20% | 82.45% |
| borrowed | 90.09% | 0.17% | 4.34% | 11.62% | 84.04% |
| All | 88.86% | 0.90% | 4.88% | 11.67% | 83.45% |

The next place to measure is the write path. Its 83.45% share applies only to the adjusted worker tail. The [socket traces](../transport/README.md) already show one send per request in their burst workload. A useful follow-up would distinguish time in the send syscall from work immediately around it, including the cost of the clocks themselves.

## Capture and verification

One worker served 256 persistent HTTP/1.1 connections. The [Rust client](../client/src/paced.rs) issued four JSON POST cases in round-robin order, checked each status and body and drained the queue. Each trial had 300 ms of warmup and one second of measured arrivals. We ran all six build permutations at both rates on [server CPU 14 with client CPUs 8–13](cpu14.json) and [server CPU 6 with client CPUs 0–5](cpu6.json). The client pacing thread shared its pool with five I/O threads. The two CPU groups have separate L3 caches. Affinity restricts placement and allows other processes to use the same CPUs.

The [probe](../phases.py) requires one complete request per read and a reply that drains without a blocked write. The worker stores timestamps until the last connection closes. The client converts existing Instant samples to realtime after the run using a calibration before warmup. It brackets a realtime clock read with two Instant reads and uses the midpoint of the narrowest of 16 brackets. A second calibration checks offset drift. The [report](../timeline_report.py) rejects bracket widths or offset changes above 1 µs. This check cannot detect every transient clock change.

The [recorder](../timeline.py) attaches Linux perf switch recording to the worker with the realtime clock. The [join](../timeline_join.py) matches source ports and per-socket request order, checks the warmup boundary and scheduled timestamps, and reconciles the selected requests with the client's independent tail totals. The switch parser rejects lost records and gaps. Only complete switch pairs contribute. The checked-in files contain per-trial summaries and executable hashes. Raw timestamps and local port numbers stay in the scratch directory.

## Reproduce

Use the [test prerequisites](../../README.md#tests), Git, taskset and Linux perf with permission to record user-mode switch events for a child process. Choose two disjoint groups of physical cores with separate L3 caches. Allow about 300 MiB of temporary space for these traces, plus build outputs.

```sh
set -eu
out=$(mktemp -d)
python3 -B bench/timeline_build.py --out "$out/bin"
make timeline ARGS="--bin $out/bin --cpu 14 --clients-cpu 8-13 --out $out/cpu14"
make timeline ARGS="--bin $out/bin --cpu 6 --clients-cpu 0-5 --out $out/cpu6"
for cpu in 14 6; do
    python3 -B bench/timeline_join.py "$out/cpu$cpu" --out "$out/cpu$cpu.json"
done
python3 -B bench/timeline_report.py "$out/cpu14.json" "$out/cpu6.json"
```
