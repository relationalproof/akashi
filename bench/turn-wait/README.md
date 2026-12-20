# Where do single POSTs wait under batch load?

**Keep the 8 KiB default and current dispatch order.** At 95% batched traffic, a two-request cap passed both CPU placements in five-second trials. When a busy loop occupied the other hardware thread of the server core, the same cap failed both placements. On CPU 14, single p99.9 improved in every pressure round but batch p99.9 rose 6.1%. On CPU 6, throughput fell 5.5% and batch p99.9 rose 22.8%.

In independent traces of the slowest single requests, **45.05%** of elapsed time came after the worker callback ended. The callback itself accounted for just **0.26%**. Worker preemption before the end of the callback covered at least half the client interval for **202 of 635** tail samples. The next measurement should separate socket delivery, client wakeup and validation within the receive phase.

![Elapsed time in five phases for the slowest single requests in four builds](phases.svg)

192,462,240 checked responses across 48 timing trials. The 16 separate traces matched 628,352 single POSTs to worker callbacks.

## Five-second replication

We repeated the [callback study](../turns/README.md) at the share where the four-request cap previously passed on CPU 14 and regressed batch latency on CPU 6. Each fresh server uses one worker and 32 persistent loopback connections. Exactly 95% of the 1,152-byte POSTs on each connection travel in writes of eight. The [client](../client/src/pipeline/mixed.rs) sends one exchange at a time per socket and checks every response in order. Latency starts at the write and ends after all replies to that write pass validation. This closed-loop test excludes batch formation and does not model a fixed arrival rate.

The [32 trials](trials.json) use the same four server executables and Rust client as the previous one-second timing study. Each trial starts with API checks and a separate 300 ms warmup. We measure five full seconds plus the drain through the end of each socket's cycle. We record full-second counts separately and check the complete request total. Four rounds place each build in each position once per CPU. The second CPU reverses the first CPU's order within each round.

### Changes against uncapped 9 KiB reads

Each figure is the median of four ratios paired by CPU and round, minus one. We kept the previous criteria. Single p99.9 must drop at least 5% with at least three strict wins. Throughput can fall at most 5% and batch p99.9 can rise at most 5%. A cap must pass on both CPU placements. CPU cost is diagnostic.

| CPU | Cap | POSTs/s | CPU/req | Single p99.9 | Wins | Batch p99.9 | Pass |
|---:|---:|---:|---:|---:|---:|---:|---|
| 14 | 4 | +2.6% | -2.6% | -6.0% | 2/4 | +20.1% | No |
| 14 | 2 | +12.3% | -8.7% | -66.8% | 3/4 | -37.0% | Yes |
| 6 | 4 | -4.4% | +4.6% | -12.0% | 3/4 | +8.6% | No |
| 6 | 2 | -4.8% | +3.9% | -24.4% | 3/4 | -0.9% | Yes |

### Medians of the four trials

The public worker uses 8 KiB reads. Each experimental cap limits the requests decoded per callback with 9 KiB reads and resumes buffered work after the other ready sockets. The median of paired changes can differ from the change between these medians.

| CPU | Build | POSTs/s | CPU ns/req | Wait ns/req | Sibling busy | Single p99.9 ms | Batch p99.9 ms |
|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 8 KiB | 634,221 | 1017.5 | 44.5 | 59.4% | 1.911 | 2.482 |
| 14 | 9 KiB | 932,089 | 834.1 | 7.9 | 54.6% | 1.284 | 1.285 |
| 14 | 9 KiB / 4 | 922,106 | 849.9 | 9.5 | 55.6% | 1.178 | 1.506 |
| 14 | 9 KiB / 2 | 1,067,967 | 750.2 | 1.7 | 29.8% | 0.405 | 0.769 |
| 6 | 8 KiB | 601,229 | 1109.4 | 32.8 | 85.1% | 1.628 | 2.006 |
| 6 | 9 KiB | 950,950 | 835.1 | 14.6 | 61.1% | 1.461 | 1.501 |
| 6 | 9 KiB / 4 | 942,815 | 836.7 | 11.0 | 65.2% | 1.267 | 1.535 |
| 6 | 9 KiB / 2 | 817,881 | 965.0 | 17.4 | 90.3% | 1.226 | 1.559 |

### Placement and competing work

The server ran on CPU 14 with clients on CPUs 8–13 or on CPU 6 with clients on CPUs 0–5. We ran one placement at a time. Each group shares one L3 cache and uses distinct physical cores. Linux CPU affinity kept benchmark roles apart. The host had no reserved cores available to us. Other processes could run on these CPUs.

CPU and runnable wait are worker schedstat deltas per validated POST. Sibling busy is the fraction of ticks outside idle and I/O wait on the worker's simultaneous multithreading (SMT) sibling, from Linux `/proc/stat` around the measured client. The two-request cap saw **29.8%** median sibling activity on CPU 14 compared with **54.6%** for uncapped 9 KiB. On CPU 6 those figures were **90.3%** and **61.1%**. We kept every round.

## Busy sibling follow-up

After seeing the two-request cap pass, we ran [16 more trials](pressure.json) with the same binaries. A separate time-bounded Python loop ran on the worker's SMT sibling during each trial, CPU 30 for worker 14 and CPU 22 for worker 6. We alternated the order of the two builds over four adjacent pairs per CPU, reversing order between CPUs. Sibling activity reached 100% in every trial.

| CPU | Cap | POSTs/s | CPU/req | Single p99.9 | Wins | Batch p99.9 | Pass |
|---:|---:|---:|---:|---:|---:|---:|---|
| 14 | 2 | +2.0% | -1.4% | -14.1% | 4/4 | +6.1% | No |
| 6 | 2 | -5.5% | -0.4% | +0.5% | 2/4 | +22.8% | No |

| CPU | Build | POSTs/s | CPU ns/req | Wait ns/req | Sibling busy | Single p99.9 ms | Batch p99.9 ms |
|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 9 KiB | 639,930 | 1057.9 | 108.8 | 100.0% | 2.754 | 2.812 |
| 14 | 9 KiB / 2 | 651,692 | 1041.8 | 145.2 | 100.0% | 2.507 | 2.984 |
| 6 | 9 KiB | 676,694 | 1008.9 | 101.5 | 100.0% | 2.580 | 2.572 |
| 6 | 9 KiB / 2 | 667,116 | 996.6 | 155.0 | 100.0% | 2.373 | 2.839 |

This follow-up tests whether the result holds under contention. It cannot isolate the effect of SMT alone. Host one-minute load at trial start ranged from 15.7 to 30.3 in the first run and from 28.3 to 43.9 in the follow-up. Runnable wait was higher in the follow-up. A replication on reserved physical cores is still needed before changing the default.

## Matching worker phases to the client's slowest singles

The [trace runner](../turn_wait_trace.py) tests each build twice per CPU, reversing order between rounds. These are separate one-second probes without warmup or imposed sibling load. The [instrumented worker](../turn_trace_build.py) records the TCP peer port, epoll entry and return, callback start and end, decoded count and continuation state. The trace-enabled Rust client records wall times only for singles. Linux perf records the worker's switches on the same real-time clock. The probes add overhead and do not enter the timing comparisons.

We match by TCP port and per-socket order. Replaying the client's complete write cycle keeps both parts of a 7 + 1 split in the batch class. We validate continuation order, socket totals and timestamp ordering. Within each probe we include every single at or above its own p99.9, including ties. The [recorded summaries](observations.json) contain individual probe totals. Percentages below divide summed phase time by summed elapsed time for those same tail requests. Concurrent requests may overlap a single preemption.

- **Before poll** runs from the start of the client write until entry into the epoll call that returns this socket. It is zero if the call already started. It may include work on a prior ready set.
- **In epoll** covers the portion of that call inside the client interval, including sleep and scheduling.
- **Ready queue** runs from epoll return until this socket's callback starts. It includes work on earlier sockets and interruptions.
- **Callback** covers the worker's processing of the single, clipped if the client completed first.
- **Receive** runs from callback end until client validation finishes. It includes any remaining delivery, wakeup and parsing time.

| Build | Tail singles | Before poll | In epoll | Ready queue | Callback | Receive | Majority preempted |
|---|---:|---:|---:|---:|---:|---:|---:|
| 8 KiB | 127 | 41.00% | 0.19% | 26.76% | 0.22% | 31.83% | 79/127 |
| 9 KiB | 179 | 27.11% | 12.97% | 17.15% | 0.21% | 42.56% | 40/179 |
| 9 KiB / 4 | 169 | 13.53% | 7.11% | 15.81% | 0.26% | 63.29% | 30/169 |
| 9 KiB / 2 | 160 | 35.86% | 8.08% | 16.44% | 0.34% | 39.28% | 53/160 |
| Pooled | 635 | 28.62% | 7.69% | 18.38% | 0.26% | 45.05% | 202/635 |

### Worker switch overlap

Each row partitions its elapsed share of the whole tail. Preempted counts intervals marked as preemption by perf. Other off CPU includes voluntary sleeps. Remaining is elapsed time outside recorded switch intervals. Majority preempted above counts only explicit worker preemption during the first four stages. Worker sleep after a response can overlap a delayed client without causing that delay.

| Stage | Elapsed | Preempted | Other off CPU | Remaining |
|---|---:|---:|---:|---:|
| Before poll | 28.62% | 19.73% | 0.00% | 8.89% |
| In epoll | 7.69% | 0.02% | 7.41% | 0.26% |
| Ready queue | 18.38% | 12.75% | 0.00% | 5.63% |
| Callback | 0.26% | 0.03% | 0.00% | 0.23% |
| Receive | 45.05% | 0.07% | 37.99% | 7.00% |

## Reproduce

Use the [test prerequisites](../../README.md#tests) with Linux perf switch recording for your own processes, taskset, schedstat, readable process I/O counters and two L3 groups. The follow-up uses one busy thread on the worker's SMT sibling. Each server core needs one available sibling. Supply two `--group SERVER CLIENTS` arguments in `ARGS` to change placement.

```sh
out=$(mktemp -d)
make turn-wait OUT="$out"
```

The published timing runs reused the poc.38 client. The trace stage used the new build with optional timestamps. The Make target builds the current client for both stages. Pass `ARGS="--client /path/to/poc.38/akashi-load"` to use an archived timing client. Both timing series must use identical executables. To keep local per-event logs, run the trace stage with `--raw`.

```sh
python3 -B bench/turn_wait_trace.py "$out/trials.json" --bin "$out/trace" --raw "$out/events" --out "$out/new-traces.json"
```

Replay the published tables and figure without starting servers.

```sh
python3 -B bench/turn_wait_report.py bench/turn-wait --chart /tmp/akashi-wait.svg
```
