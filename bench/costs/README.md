# Server CPU, system calls and heap allocations

Akashi used less server CPU per counted request than Axum and Ohkami in all 48 pairs at 256 connections. It completed more requests in 42 pairs. Tail latency was less consistent. Against Ohkami, Akashi recorded higher paired p99.9 with both clients. Against Axum the direction depended on the client.

The [direct comparisons](peers.json) used the poc.11 Akashi executable. We then changed the parser and repeated the [two-build experiment](trim.json) with the [same binaries](repeat.json) to measure the effect separately. The high load and wide variation on this shared host make extrapolation to other machines unreliable.

## Paired CPU measurements

Each peer ran immediately before or after Akashi with the same client and the [same four typed POST cases](../posts.py). Each set of 12 pairs put each executable first six times. The four combinations of peer and client rotated through the schedule. The worker ran on CPU 5 and the client on CPUs 8–13 of a Linux x86-64 host with a Ryzen AI Max+ 395. The [runner](../costs.py) checked the responses before warmup, ran a separate 300 ms warmup client, then measured a fresh client for 1 s. Every connection had to complete a request.

The CPU figure sums Linux scheduler runtime across all server threads, including kernel time charged to those threads. Linux perf counted user-mode instructions and cycles on the server PID. The report rejects multiplexed counters. Setup, connection teardown and requests crossing the deadline can contribute to server work. We divide the counters by the number of completed requests inside the client window. This estimates amortized server work, including overhead outside the handler. The raw files also include runnable wait, thread counts, trial order, versions, load and executable hashes.

The first two numeric columns give independent medians. The change is the median of within-round ratios minus one. A win means higher throughput or a lower value for any other metric. Client-observed latency includes scheduling on both ends of the connection.

7,745,290 responses in 96 trials. Host load ranged from 78.0 to 115.5.

### Go client, Axum vs. Akashi

| Metric | Axum | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 11,803.65 | 6,072.11 | -48.2% | 12/12 |
| User instructions/req | 25,545.90 | 14,677.34 | -42.5% | 12/12 |
| User cycles/req | 28,722.07 | 6,666.66 | -76.1% | 12/12 |
| Requests/s | 52,792.50 | 85,845.00 | +58.5% | 11/12 |
| p99 µs | 13,051.43 | 14,665.99 | +3.7% | 5/12 |
| p99.9 µs | 16,909.77 | 24,930.45 | +30.0% | 4/12 |

### Rust client, Axum vs. Akashi

| Metric | Axum | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 11,408.95 | 5,947.74 | -47.8% | 12/12 |
| User instructions/req | 25,337.68 | 14,655.51 | -42.2% | 12/12 |
| User cycles/req | 27,249.73 | 6,519.34 | -76.0% | 12/12 |
| Requests/s | 60,975.00 | 97,484.50 | +67.3% | 12/12 |
| p99 µs | 8,132.98 | 6,261.83 | -34.3% | 10/12 |
| p99.9 µs | 12,414.65 | 10,074.15 | -21.5% | 9/12 |

### Go client, Ohkami vs. Akashi

| Metric | Ohkami | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 6,862.04 | 6,116.92 | -10.5% | 12/12 |
| User instructions/req | 14,542.57 | 14,671.95 | +0.9% | 1/12 |
| User cycles/req | 11,183.69 | 6,853.03 | -37.8% | 12/12 |
| Requests/s | 78,586.50 | 83,163.00 | +10.6% | 8/12 |
| p99 µs | 12,299.20 | 12,761.24 | -1.9% | 8/12 |
| p99.9 µs | 20,812.35 | 22,178.14 | +16.6% | 4/12 |

### Rust client, Ohkami vs. Akashi

| Metric | Ohkami | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 6,686.00 | 5,687.82 | -14.0% | 12/12 |
| User instructions/req | 14,439.32 | 14,653.00 | +1.5% | 0/12 |
| User cycles/req | 10,675.77 | 6,374.61 | -39.5% | 12/12 |
| Requests/s | 92,467.00 | 103,301.00 | +9.5% | 11/12 |
| p99 µs | 6,280.40 | 7,151.68 | +2.9% | 5/12 |
| p99.9 µs | 10,396.62 | 10,672.22 | +10.5% | 5/12 |

## System calls and heap requests

We stopped each release executable at the entry to its poll syscall under GDB. We warmed each socket with all four cases. For each measured burst we queued one request per socket while the worker was paused. The [probe](../socket_gdb.py) resumed the worker, checked status and body bytes, and counted through the first poll entry by which all responses had arrived. Each case ran twice. Every request in a burst used the same payload.

This is a separate untimed experiment. Counting breakpoints and pausing all threads can change scheduling, batching and synchronization, particularly futex activity. Counts describe this controlled workload. They cannot give syscall duration or the exact syscall mix during the throughput runs.

The read and write columns group read, receive, write and send variants by direction. Akashi used read and sendto, Axum used recvfrom and writev, and Ohkami used recvfrom and sendto. Heap counts come from Rattle Heap or Rust global allocator entry points in these builds. Requested bytes include the full target size of each resize. They exclude allocator metadata and do not measure live memory. Inlining can bypass breakpoints. The Akashi allocation sizes and resize events matched the [independent in-process probe](../phases/heap.json) for every case.

### [One connection](burst1.json)

| Server | Requests | Reads | Writes | Polls | Other syscalls | Allocs/req | Resizes/req | Requested bytes/req |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Akashi | 8 | 8 | 8 | 8 | 0 | 4.50 | 0.25 | 838.25 |
| Axum | 8 | 8 | 8 | 8 | 0 | 29.50 | 1.00 | 4,890.50 |
| Ohkami | 8 | 8 | 8 | 8 | 25 futex | 10.50 | 2.00 | 3,152.50 |

### [256 connections](burst256.json)

| Server | Requests | Reads | Writes | Polls | Other syscalls | Allocs/req | Resizes/req | Requested bytes/req |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Akashi | 2,048 | 2,048 | 2,048 | 32 | 0 | 4.50 | 0.25 | 838.25 |
| Axum | 2,048 | 2,048 | 2,048 | 40 | 0 | 29.50 | 1.00 | 4,891.50 |
| Ohkami | 2,048 | 2,048 | 2,048 | 40 | 4,130 futex | 10.50 | 2.00 | 3,154.00 |

## Deferring whitespace trimming

In the peer runs, Akashi retired about 1% more user instructions per request than Ohkami, even though it spent less CPU time per request. A separate perf instruction sample pointed to HTTP parsing. The original parser trimmed every field before checking the name. [The change](https://github.com/relationalproof/akashi/commit/b736c99) trims a value during framing only for Host, Connection and Content-Length. All raw names and values still pass the same syntax checks. Handlers still receive trimmed values on lookup. The field specification and the overall HTTP head contract are unchanged.

The following tables compare the original poc.11 binary (baseline) with the new parser (Akashi). Both groups use the same client binaries as the direct comparisons.

### [First run](trim.json)

4,472,177 responses in 48 trials. Host load ranged from 91.3 to 113.2.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 6,214.18 | 6,036.25 | -1.7% | 8/12 |
| User instructions/req | 14,670.40 | 14,279.91 | -2.7% | 12/12 |
| User cycles/req | 6,721.01 | 6,598.36 | -1.3% | 8/12 |
| Requests/s | 87,459.50 | 87,456.00 | -0.7% | 6/12 |
| p99 µs | 13,385.29 | 13,961.36 | +8.4% | 5/12 |
| p99.9 µs | 19,826.51 | 24,417.09 | +23.1% | 3/12 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 5,797.39 | 5,768.97 | -0.7% | 7/12 |
| User instructions/req | 14,654.54 | 14,260.30 | -2.7% | 12/12 |
| User cycles/req | 6,384.88 | 6,352.75 | -1.4% | 8/12 |
| Requests/s | 100,247.00 | 100,244.00 | +2.1% | 7/12 |
| p99 µs | 5,994.72 | 5,744.13 | -7.5% | 9/12 |
| p99.9 µs | 9,661.65 | 8,979.89 | -2.9% | 7/12 |

### [Repeat](repeat.json)

3,644,240 responses in 48 trials. Host load ranged from 124.9 to 150.2.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 6,286.60 | 6,378.18 | -0.2% | 6/12 |
| User instructions/req | 14,699.58 | 14,291.93 | -2.8% | 12/12 |
| User cycles/req | 7,044.63 | 6,981.63 | -0.9% | 8/12 |
| Requests/s | 71,120.00 | 67,278.50 | +6.8% | 8/12 |
| p99 µs | 18,535.84 | 14,942.19 | -16.6% | 10/12 |
| p99.9 µs | 27,051.32 | 23,431.40 | -19.6% | 9/12 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 6,037.66 | 6,034.97 | +0.1% | 6/12 |
| User instructions/req | 14,664.41 | 14,267.79 | -2.7% | 12/12 |
| User cycles/req | 6,719.10 | 6,686.63 | +0.8% | 5/12 |
| Requests/s | 82,724.00 | 89,630.00 | +1.7% | 6/12 |
| p99 µs | 8,645.69 | 8,799.15 | -1.3% | 6/12 |
| p99.9 µs | 12,047.96 | 12,608.68 | +7.9% | 3/12 |

The new parser retired fewer user instructions in all 48 pairs across both runs. Median paired reductions ranged from 2.7% to 2.8%. We kept the smaller amount of parsing work. Server CPU time changed little, and throughput varied. Go p99.9 rose 23.1% in the first run and fell 19.6% in the repeat. Rust p99.9 fell 2.9% and then rose 7.9%. The measurements do not establish a repeatable change in tail latency.

## Reproduce

Use the [test prerequisites](../../README.md#tests) with Linux taskset, perf, GDB with Python support and nm. The counters require permission to measure user-mode events on the server PID. The GDB probe targets the Linux x86-64 syscall ABI and needs unstripped binaries with the allocator symbols used by the probe. Run the peer and socket experiments with the poc.11 binary to match the tables. The example builds it in a sibling worktree and reuses the current benchmark scripts.

```sh
git worktree add --detach ../akashi-poc11 v0.1.0-poc.11
make -C ../akashi-poc11 build
base=../akashi-poc11/bazel-bin/cli/akashi_cli
make costs ARGS="--baseline $base --out /tmp/trim.json"
make costs ARGS="--baseline $base --out /tmp/repeat.json"
python3 -B bench/cost_report.py /tmp/trim.json
python3 -B bench/cost_report.py /tmp/repeat.json

# Use the benchmark revision just before the parser change for the peer runs.
git worktree add --detach ../akashi-peers ee74c40
make -C ../akashi-peers costs ARGS="--out /tmp/peers.json"
make -C ../akashi-peers socket-events ARGS="--clients 1 --out /tmp/burst1.json"
make -C ../akashi-peers socket-events ARGS="--clients 256 --out /tmp/burst256.json"
for name in peers burst1 burst256; do
  python3 -B bench/cost_report.py /tmp/$name.json
done
```
