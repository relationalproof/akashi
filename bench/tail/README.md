# Streaming JSON and tail latency

The clearest gain was in the in-process echo of a 1 KiB ASCII title. It used less thread CPU time in nine of ten paired rounds. End-to-end throughput improved in only four pairs, and the short echo case used more CPU in seven pairs. These measurements do not establish an HTTP throughput win.

## Comparing the builds

The baseline is [f2d39c3](https://github.com/relationalproof/akashi/commit/f2d39c3). The [new decoder](https://github.com/relationalproof/akashi/commit/230ff37) builds values during the syntax scan. Inside strings, ordinary bytes leave the parser in the same state. The loop handles those bytes directly and checks control characters, quotes, and escapes against the same grammar.

The [in-process trials](plain-codec.json) cover three complete HTTP echo requests, including parsing, routing, field lookup, JSON escaping, response formatting, and checking the output bytes. Each sample uses at least 50 ms of thread CPU time. The [loopback trials](plain-profile.json) use the [validated POST mix](../posts.py) with 16 connections, one worker, 300 ms of warmup, and a one-second measurement. The two workloads use different handlers.

Both comparisons ran ten pairs on a shared Linux host. The builds alternated which one ran first. CPU 5 ran the server or echo test, and CPUs 8–13 ran the loopback client. Baseline and current columns show separate medians. The change column takes the median of the ten current-to-baseline ratios, then subtracts one. Each pair compares two runs close together in time. Host load can shift even within a pair.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 17 bytes, CPU ns | 314.82 | 275.33 | +2.0% | 3/10 |
| 460 bytes, CPU ns | 2,035.40 | 1,754.76 | -15.4% | 7/10 |
| 1036 bytes, CPU ns | 1,680.47 | 1,239.06 | -18.5% | 9/10 |
| CPU µs/request | 4.66 | 4.62 | -1.7% | 7/10 |
| Requests/s | 93,706.00 | 95,442.00 | -0.6% | 4/10 |
| p50 µs | 97.72 | 99.19 | +2.0% | 3/10 |
| p99 µs | 1,885.16 | 1,740.65 | -3.1% | 6/10 |

For example, dividing the two throughput medians suggests a 1.9% gain, while the median within-pair change is a 0.6% loss. The results are too variable to resolve a difference that small. The [earlier profiling guide](../profile.md) describes Linux scheduler accounting and the echo harness.

### Intermediate experiments

- An [epoll polling experiment](poll-experiment.json) tried up to 16 nonblocking polls after batches of at least two events. Median throughput fell from 185,528 to 181,132 requests/s and only four of eight pairs had lower p99. We removed the prototype.
- [Streaming syntax alone](syntax-only.json) removed the token buffer while keeping a separate value decoder. Throughput and p99 each improved in three of eight pairs.
- [Building values during the scan](https://github.com/relationalproof/akashi/commit/273361f) lowered median CPU time for all three [echo cases](codec.json). [HTTP throughput](profile.json) improved in three of ten pairs, and p99 improved in seven. The final comparison above also includes the plain string optimization.

Each experiment used its own baseline run. The changing host load limits comparisons across experiments.

## Where did the slow requests spend time?

The [trace driver](../tail.py) matches each client request interval with complete switch-out and switch-in pairs for the single server worker. The client records a wall-clock start and a monotonic duration, then writes the samples after the run. [Linux perf](https://man7.org/linux/man-pages/man2/perf_event_open.2.html) marks some switches as preemptions. The last two columns count requests where the corresponding intervals cover at least half the latency. Explicit preemptions are a subset of all time off CPU.

| Build | Requests | At least 1 ms | Off CPU for at least half | Preempted for at least half |
|---|---:|---:|---:|---:|
| [f2d39c3](baseline.json) | 1,732,233 | 13,691 | 12,486 (91.2%) | 646 (4.7%) |
| [273361f](current.json) | 1,921,071 | 4,190 | 3,066 (73.2%) | 524 (12.5%) |

Each row aggregates eight traced runs with a 500 ms warmup and 1,500 ms measurement. The runs were collected at different times, before the final plain string change. Tracing adds overhead. Use the paired untraced trials above to compare builds.

Several concurrent requests can overlap the same switch. A worker can be waiting for I/O or waiting to run again, and the client itself may have stalled. A matching interval alone cannot identify the cause. All slow requests remain in the reported percentiles. Incomplete pairs at trace boundaries are ignored. The driver rejects lost events, inconsistent switch sequences, and disjoint clock ranges.

## Heap allocations per echo request

Run `make allocations ARGS="--out /tmp/akashi-allocations.json"` to compare your checkout with poc.4. The [driver](../allocations.py) uses two separate O3 builds and the same [echo cases](../codec.rt) as the timing comparison. A warmup request grows the reusable HTTP output buffer. The driver checks the entire response and requires three identical heap event sequences for each case.

The [GDB script](../allocations.gdb) tracks the default Rattle heap in a single-threaded process on x86-64 Linux. It requires GDB, a build with symbols, and permission to debug a child process. Symbol names and argument registers depend on the compiler. Each case first checks a 37-byte allocation, a resize to 101 bytes, and a matching free. This probe counts calls through the observed allocator entry points. Requested bytes sum every allocation size and every new resize size, even when a block grows in place. They measure cumulative requests to the allocator. They do not measure peak memory, bytes copied, or system calls.

| Body | poc.4 allocations | Current allocations | poc.4 resizes | Current resizes | poc.4 requested bytes | Current requested bytes |
|---|---:|---:|---:|---:|---:|---:|
| 17 bytes | 4 | 3 | 0 | 0 | 258 | 250 |
| 460 bytes | 5 | 4 | 7 | 1 | 2,573 | 1,871 |
| 1,036 bytes | 4 | 3 | 0 | 0 | 1,277 | 1,269 |

The [initial trace](before-reserve.json) shows one fewer 8-byte allocation per request after removing the token buffer. The escaped string still grew six times during decoding. [Revision c028f9f](https://github.com/relationalproof/akashi/commit/c028f9f) reserves the encoded length between the quotes up front. The [follow-up trace](allocations.json) shows a single 448-byte allocation for that string. The response still grows from 397 to 794 bytes. Reserving the full token can leave unused capacity when many Unicode escapes decode to short strings. The timings above predate this reservation change.

## Reproduce

Run from the repository root with the [benchmark dependencies](../../README.md#benchmarks) and the baseline in local Git history. For HTTP profiling, use a separate checkout beside Akashi so both builds use the same Rattle checkout.

```sh
make fragments ARGS="--codec --baseline f2d39c3 --rounds 10 --out /tmp/codec.json"
git worktree add --detach ../akashi-baseline f2d39c3
make -C ../akashi-baseline build
make profile ARGS="--baseline ../akashi-baseline/bazel-bin/cli/akashi_cli --rounds 10 --out /tmp/profile.json"
python3 bench/paired.py /tmp/codec.json /tmp/profile.json
git worktree remove ../akashi-baseline
```

To inspect a single build, run `make tail ARGS="--rounds 8 --out /tmp/akashi-tail.json"`. This optional step requires Linux `perf` with permission to record per-process context switches. Set `--threshold-us` to change the slow-request threshold. Use `--cpu` and `--clients-cpu` to select disjoint CPU sets for the server and client.
