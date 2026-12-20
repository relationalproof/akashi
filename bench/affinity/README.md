# Does pinning each load worker help?

**Keep the default Tokio pool.** When each of six client workers had its own CPU, Akashi throughput fell 14.1% relative to the two pooled controls in each round. The pinned client never beat both controls on throughput. It beat both on p99 in two of 12 rounds. The median p99 change was +9.6%, smaller than the 23.5% median gap between repeats of the pooled configuration.

Akashi completed more single POSTs per second than Ohkami in 36 of 36 adjacent pairs and had lower p99 in 31. This result applies to one successful JSON route on a shared loopback host. **The CPUs were not exclusive.** Neither Linux isolation mask covered any of the benchmark CPUs. The public HTTP worker is unchanged.

![Akashi in twelve rounds across two CPU groups. The orange point is the pinned client. Gray endpoints show two runs of the same executable with pooled workers.](controls.svg)

## What changed

The [load client](../client/src/pipeline/placement.rs) kept six Tokio workers, 32 persistent connections and one outstanding request per connection. In the pool configuration, Linux could run each worker anywhere in the six-CPU pool. In the pinned configuration, the client set a different one-CPU mask for each worker before releasing the start gate. Tokio tasks could still move between workers. The client checked worker counts and launch masks, read back the selected masks and checked them again after drain.

The [runner](../affinity.py) used all six permutations of two pooled controls and one pinned load. Each placement reversed the other’s mode order. Inside each mode the two servers ran consecutively in alternating order. The two control labels used exactly the same settings and client binary. Every fresh server passed the route checks, ran 300 ms of warmup and then handled a two-second measurement plus drain on new connections. The [workload](../duel/README.md#same-concurrency) rotates eight 1 KiB titles, checking each HTTP status and exact response body.

CPU 14 used client CPUs 8–13. CPU 6 used 0–5. Each placement shared one L3 cache and kept the server and client workers on separate physical cores. One-minute host load at trial start ranged from 56.0 to 114.4. The median busy fraction on the server’s SMT sibling was 92.6%. Across the six client siblings it was 93.6%. These fractions use Linux CPU ticks excluding idle and I/O wait. Other jobs could share the selected cores throughout the study.

## Pinning compared with repeat variation

The [72 trials](trials.json) completed 25,408,678 measured POSTs. For each server, CPU and round, the reference is the geometric mean of the two pool runs. The table shows medians of six references, six pinned measurements and six within-round percentage changes. The repeat gap is the median of the larger control divided by the smaller, minus one. A win requires a strict improvement over both controls. Server CPU uses the process clock around the measured client process.

| Server | CPU | Metric | Pool | Pinned | Change | Repeat gap | Beats both |
|---|---:|---|---:|---:|---:|---:|---:|
| Akashi | 14 | POSTs/s | 227,779 | 197,186 | -12.8% | 6.9% | 0/6 |
| Akashi | 14 | p99 (ms) | 1.179 | 1.264 | +6.3% | 14.6% | 1/6 |
| Akashi | 14 | CPU ns/POST | 2,358 | 2,455 | +2.9% | 2.0% | 1/6 |
| Akashi | 6 | POSTs/s | 231,225 | 193,386 | -17.7% | 7.8% | 0/6 |
| Akashi | 6 | p99 (ms) | 1.211 | 1.411 | +19.0% | 25.8% | 1/6 |
| Akashi | 6 | CPU ns/POST | 2,355 | 2,496 | +4.5% | 1.7% | 0/6 |
| Ohkami | 14 | POSTs/s | 143,628 | 144,457 | -4.6% | 10.6% | 1/6 |
| Ohkami | 14 | p99 (ms) | 1.521 | 1.384 | -6.1% | 10.3% | 4/6 |
| Ohkami | 14 | CPU ns/POST | 3,875 | 3,924 | -0.8% | 4.6% | 2/6 |
| Ohkami | 6 | POSTs/s | 158,904 | 143,740 | -15.4% | 4.2% | 0/6 |
| Ohkami | 6 | p99 (ms) | 1.361 | 1.438 | +17.4% | 11.2% | 0/6 |
| Ohkami | 6 | CPU ns/POST | 3,732 | 3,838 | +4.8% | 2.6% | 0/6 |

With Akashi, mean run-queue wait per client worker fell from a median of 923 ms per pooled trial to 166 ms per pinned trial. Client CPU per validated POST rose from 2,545 ns to 3,572 ns. The wait counter covers time runnable but waiting for CPU. It excludes time asleep. Less run-queue wait alone did not predict better throughput.

## Head-to-head comparison

The two pooled runs both appear here. Each pair uses the same client mode, CPU placement and round. The server columns give individual medians. Paired change is the median Akashi/Ohkami ratio minus one. The 24 pool pairs share 12 rounds and should not be treated as 24 independent experiments.

| Client | Metric | Akashi | Ohkami | Paired change | Akashi wins |
|---|---|---:|---:|---:|---:|
| pool | POSTs/s | 228,483 | 150,824 | +46.1% | 24/24 |
| pool | p99 (ms) | 1.185 | 1.419 | -11.8% | 21/24 |
| pinned | POSTs/s | 193,386 | 143,740 | +40.1% | 12/12 |
| pinned | p99 (ms) | 1.310 | 1.384 | -9.0% | 10/12 |

## Socket writes and client wakeups

A separate [16-trial trace](probes.json) matched 2,267,726 responses by TCP peer port and socket order. Each combination of server and client placement had two one-second runs on each CPU group without warmup. The [recorder](../affinity_trace.py) used one perf recording for the HTTP thread and a second for the client workers, both on the realtime clock. The temporary servers used the same instrumented executables as the [previous study](../duel/README.md). The client recorded kernel receive timestamps, task wake notifications and the successful read poll.

Host load ranged from 51.8 to 54.8. Tracing adds work, so these runs are excluded from the speed comparison. The client and server traces must match the observed worker IDs and response counts. Lost perf events or inconsistent timelines invalidate a capture.

| Server | Client | POSTs | Write p50 (µs) | Write p99 (µs) | Tail POSTs | Earlier writes | Arrival to poll |
|---|---|---:|---:|---:|---:|---:|---:|
| Akashi | pool | 750,814 | 2.274 | 5.505 | 7,510 | 6.6% | 42.6% |
| Akashi | pinned | 594,959 | 2.349 | 7.239 | 5,952 | 5.7% | 50.0% |
| Ohkami | pool | 475,498 | 2.419 | 7.138 | 4,757 | 5.5% | 30.3% |
| Ohkami | pinned | 446,455 | 2.485 | 7.619 | 4,467 | 5.6% | 43.9% |

| Server | Client | Before notice | Notice to poll | Unmarked | Pool off CPU before notice | Poll worker off CPU after notice |
|---|---|---:|---:|---:|---:|---:|
| Akashi | pool | 48.3% | 41.0% | 10.7% | 45.6% | 37.5% |
| Akashi | pinned | 94.9% | 4.8% | 0.3% | 93.2% | 1.4% |
| Ohkami | pool | 74.6% | 24.8% | 0.6% | 71.1% | 19.7% |
| Ohkami | pinned | 94.2% | 5.7% | 0.1% | 92.0% | 1.5% |

**Write p50 and p99** cover all successful single-write calls, with complete HTTP thread off-CPU intervals subtracted. Each value is the median of four per-trial percentiles. The read and write boundaries include framework-specific work around each socket operation.

**Earlier writes** and **arrival to poll** divide the respective intervals by total end-to-end time for requests at or above each capture’s own p99. Earlier writes are switch-adjusted time in previous response writes while the current request waits for its read. This overlap was 6.6% for Akashi with the pool, compared with 27.0% in the previous capture. The magnitude varied too much to infer a stable payoff from changing the write path.

The second table uses **only time from TCP arrival to the first successful client read poll** as its denominator. A poll already underway contributes zero. Of 22,686 tail requests, 22,359 had a wake timestamp between arrival and poll. The first three columns split this interval into time before notification, time after notification and time without a matching notification. The last two columns show overlapping portions of the first two. They count complete off-CPU spans of all workers together before notice, then of the eventual polling thread after notice. A switch can overlap several requests. These observations include sleeping and preemption.

With Akashi, mean arrival-to-poll time among tail requests was 976 µs pooled and 1,008 µs pinned. Pinning moved most of that delay ahead of the wake notification. It gave little evidence for a change to Akashi’s socket writer. A useful next control is to vary the number of Tokio workers while holding the CPU pool, server and socket count fixed.

## Reproduce

Use the [single POST prerequisites](../duel/README.md#reproduce), Linux schedstat, thread affinity controls and perf switch events for both processes. Use a fresh directory outside the source tree. Raw event files used 511 MiB in this run.

```sh
out=$(mktemp -d)
make affinity OUT="$out"
python3 -B bench/affinity_trace.py "$out/trials.json" --raw "$out/raw" --out "$out/replay.json"
cmp "$out/probes.json" "$out/replay.json"
```

The published run used the default shared-host settings. For a run that requires Linux isolation masks, pass `ARGS="--require-isolated --group 14 8-13 --group 6 0-5"` with CPU IDs appropriate to the host. The check requires coverage of the selected CPUs and their SMT siblings by the union of `/sys/devices/system/cpu/isolated` and `/sys/fs/cgroup/cpuset.cpus.isolated`. It does not reconfigure the host or exclude other explicitly pinned tasks or interrupts.

To audit the checked-in trials and regenerate the tables and figure, run `python3 -B bench/affinity_report.py bench/affinity --chart /tmp/akashi-controls.svg`.
