# JSON POST latency and the epoll loop

We kept **batched activity timestamps** and the original level-triggered reads. The new loop reads the clock once per batch for I/O activity and idle cleanup. Accepting a connection still takes a separate timestamp. Edge-triggered reads did not consistently reduce tail latency across runs.

## What we measured

The first [ten paired trials](ohkami-before.json) compared Akashi poc.5 with Ohkami. Akashi had a higher request rate in all ten pairs. Its median p99 was 153.0 µs compared with Ohkami's 118.9 µs. Only two pairs had a lower Akashi p99.

All comparisons on this page use the [same four POST cases](../posts.py), one worker on CPU 5, and 16 persistent loopback connections from CPUs 8–13. Each connection has one outstanding request. The [profiler](../profile.py) starts a fresh server, checks its responses, warms up for 300 ms, and times a separate one-second client run. Every timed response is checked. Linux scheduler counters cover the main server thread during the measured client run.

### Tracing the baseline

We traced poc.5 twice with the [switch recorder](../tail.py). Both captures consist of four runs, each with 500 ms of warmup and 1,500 ms of measurement.

| Capture | Requests | Threshold | At or above threshold | Worker off CPU for at least half the interval | Explicit preemption for at least half |
|---|---:|---:|---:|---:|---:|
| [Initial](initial-trace.json) | 1,145,196 | 135 µs | 59,855 | 1,794 (3.0%) | 152 |
| [Busy host](loaded-trace.json) | 507,029 | 1,000 µs | 17,432 | 12,426 (71.3%) | 1,467 |

The first threshold examines requests near the initial p99. The second examines millisecond delays under load. The thresholds and host conditions differ, so the percentages answer different questions. A switch can overlap requests on many connections. It cannot tell us which connection the worker was serving or whether the client was ready to run. No samples were removed from latency percentiles.

## Testing two changes separately

- [**Edge**](https://github.com/relationalproof/akashi/commit/1389f03) uses [edge-triggered readiness](https://man7.org/linux/man-pages/man7/epoll.7.html) for TCP reads. Accepts and blocked writes stay level-triggered. Each callback still reads at most 8 KiB. A short read exhausts currently available stream bytes. A full read, a hangup, or an error can require another check. The worker uses [EPOLL_CTL_MOD](https://man7.org/linux/man-pages/man2/epoll_ctl.2.html) to recheck readiness after flushing output. It retries interrupted reads and watches only for writes while a reply is blocked.
- [**Clock**](https://github.com/relationalproof/akashi/commit/6d9d394) records which clients made progress, then timestamps them together at the end of the batch. The idle sweep reuses the same time. The [Rattle runtime](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/backend/runtime/src/vdso.rt) uses the Linux vDSO when available. A slow handler in the same batch can delay the shared timestamp.

The [initial edge comparison](edge.json) improved p99 in five of ten pairs. The [initial clock comparison](clock.json) improved it in four of ten. Load changed substantially between runs. The edge binary in that first comparison still had an unused local binding in the blocked write branch. The rotation used the cleaned-up build.

For each metric, the first two numeric columns are separate medians. The paired change is the median of the candidate-to-baseline ratios within each round, minus one. Lower values are better for time, higher for throughput. Changes in host load can make the separate medians and the paired ratios disagree.

The [four-build rotation](rotation.json) ran twelve rounds. Each build occupied each position three times and followed each other build three times within rounds. The raw labels are `baseline` for poc.5, `edge` and `clock` for the individual changes, and `current` for [both changes together](https://github.com/relationalproof/akashi/commit/b19b45d). The one-minute load average at trial start ranged from 55.4 to 64.5. Runnable wait ranged from 63 to 279 ms per trial.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| current CPU µs/request | 4.72 | 4.65 | -1.2% | 7/12 |
| current Requests/s | 78,686.00 | 78,488.50 | -1.8% | 6/12 |
| current p50 µs | 96.37 | 98.22 | +2.3% | 4/12 |
| current p99 µs | 2,264.90 | 2,460.21 | +10.7% | 5/12 |
| edge CPU µs/request | 4.72 | 4.74 | -1.4% | 8/12 |
| edge Requests/s | 78,686.00 | 86,504.50 | +2.8% | 8/12 |
| edge p50 µs | 96.37 | 99.83 | +0.8% | 6/12 |
| edge p99 µs | 2,264.90 | 2,522.97 | -5.0% | 7/12 |
| clock CPU µs/request | 4.72 | 4.66 | -1.2% | 8/12 |
| clock Requests/s | 78,686.00 | 88,098.00 | +12.3% | 8/12 |
| clock p50 µs | 96.37 | 95.84 | -0.4% | 6/12 |
| clock p99 µs | 2,264.90 | 2,206.60 | -10.4% | 9/12 |

In the [second rotation](repeat.json), the one-minute load average ranged from 20.0 to 28.3, and runnable wait ranged from 1 to 306 ms. The four executable hashes match the first rotation. The host still ran other workloads.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| current CPU µs/request | 4.11 | 3.89 | -2.5% | 7/12 |
| current Requests/s | 124,696.00 | 124,917.50 | +9.1% | 7/12 |
| current p50 µs | 93.06 | 92.70 | +0.5% | 6/12 |
| current p99 µs | 1,052.65 | 1,160.69 | -10.0% | 7/12 |
| edge CPU µs/request | 4.11 | 4.16 | -0.7% | 7/12 |
| edge Requests/s | 124,696.00 | 119,065.00 | -3.3% | 5/12 |
| edge p50 µs | 93.06 | 97.33 | +6.3% | 3/12 |
| edge p99 µs | 1,052.65 | 1,191.75 | +9.3% | 6/12 |
| clock CPU µs/request | 4.11 | 3.94 | -0.1% | 6/12 |
| clock Requests/s | 124,696.00 | 132,197.50 | +2.8% | 6/12 |
| clock p50 µs | 93.06 | 95.73 | +1.6% | 5/12 |
| clock p99 µs | 1,052.65 | 847.97 | -0.9% | 6/12 |

## Decision

The clock-only build lowered p99 in 9 of 12 pairs in the first rotation and 6 of 12 in the second. The median paired changes were −10.4% and −0.9%. Both rotations showed lower median paired CPU time and higher median paired throughput, though the differences were small in some cases. The sign of the p99 change reversed for both other builds. The results are sensitive to scheduling. We kept the reduction in clock reads without claiming a repeatable p99 win.

A separate GDB check used a breakpoint on `_clock_gettime` and a catchpoint on `epoll_wait` for each binary. We sent 32 sequential short POST requests over one connection and checked every 201 response. Between waits, each ordinary read-and-write batch made three clock reads in poc.5 and one with batching. Neither build needed the `clock_gettime` system call in that check. This was a call count, separate from latency measurement.

### Against Ohkami

The [clock-only comparison](ohkami-clock.json) and the [edge-only comparison](ohkami-edge.json) used the same Ohkami executable as the initial run. The table below shows the clock-only build against Ohkami. The worker waited hundreds of milliseconds for CPU time in several trials. Each modified Akashi build had lower p99 in five of its ten pairs against Ohkami. The measurements cannot establish a ranking on an isolated host.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 3.68 | 3.51 | -5.7% | 8/10 |
| Requests/s | 78,084.00 | 81,023.50 | +2.9% | 6/10 |
| p50 µs | 86.08 | 79.62 | -7.6% | 10/10 |
| p99 µs | 2,565.08 | 2,566.99 | -1.3% | 5/10 |

The [socket tests](../../tests/runtime.py) cover queued FINs, input spanning several read budgets, two waves of 137 ready clients, backpressure, and partial reads that keep one client alive while another expires. The runtime is covered by tests. The router, HTTP parser, and JSON acceptance proofs have unchanged scope.

## Reproduce

The comparison requires Linux, the [build and benchmark dependencies](../../README.md#quick-start), and a local checkout with these commits. The script below builds the four revisions in sibling worktrees to reuse the same Rattle checkout. Run it from the root of this repository. Adjust the CPU arguments if necessary.

```sh
set -eu
bins=$(mktemp -d)
for pair in baseline:c94457c clock:6d9d394 both:b19b45d edge:1389f03; do
    key=${pair%:*}
    src="../akashi-epoll-$key-$$"
    git worktree add --detach "$src" "${pair#*:}"
    make -C "$src" build
    cp "$src/bazel-bin/cli/akashi_cli" "$bins/$key"
    git worktree remove "$src"
done
make profile ARGS="--binary $bins/both --baseline $bins/baseline --variant edge=$bins/edge --variant clock=$bins/clock --rounds 12 --out $bins/rotation.json"
python3 -B bench/paired.py "$bins/rotation.json"
make rust-bench
for build in baseline edge clock; do
    make profile ARGS="--binary $bins/$build --baseline bench/rust/target/release/akashi-ohkami --rounds 10 --out $bins/ohkami-$build.json"
done
make tail ARGS="--binary $bins/baseline --rounds 4 --threshold-us 135 --out $bins/trace.json"
```

Tracing requires Linux perf permission for a child process. For the second capture we used `--threshold-us 1000 --mmap-pages 16` to measure longer stalls within the available memory mapping budget. The [trace reader](../tail.py) rejects lost events and incomplete switch sequences. The role of `baseline` depends on the command. For head-to-head comparisons, Ohkami is the baseline. For comparisons among Akashi builds, poc.5 is the baseline.
