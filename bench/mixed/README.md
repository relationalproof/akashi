# Single POSTs and batches of eight on the same connections

**Keep the 8 KiB default. We found no batch share that met all the criteria for recommending a 9 KiB option.** In this study, 90%, 95% and 100% batched traffic met the throughput and win-count criteria on both CPU placements. At 75%, only CPU 6 met those two criteria. At 90% and 95%, single-request p99 rose by more than 5% against at least one reference on each CPU.

At **95% batched**, the larger buffer increased median paired throughput by 31.11% on CPU 14 and 23.17% on CPU 6 using the smaller gain against either reference. On CPU 6, single p99.9 rose to 3.764 ms from 2.912 and 2.740 ms in the two stock runs. The 5% of requests sent individually still matter for a service with a tail latency target.

At **100% batched**, the larger buffer improved throughput in every comparison and lowered both batch latency percentiles. CPU 14 met every check. On CPU 6 the median paired throughput of the stock repeat was 11.70% below the first stock measurement. This exceeds the 5% tolerance. A longer replication on reserved cores would be useful before exposing a new server setting.

![Median throughput and class-specific p99.9 for two CPU placements at eight batch shares](comparison.svg)

## What a share means

The share counts **individual requests sent in batches**, across all the requests on each socket. At 50%, every connection sends eight single POSTs and one write containing eight POSTs per cycle. At 90%, it sends eight singles and nine full batches. At 0% and 100% only one class is present.

This follows the mixed-write experiment in the local RattleWire checkout (`a93f6cc`). Akashi uses HTTP/1.1 with JSON bodies. The [earlier fixed-batch test](../socket-batch/README.md) found a benefit when eight complete 1,152-byte POSTs arrived together. We kept that size and changed the fraction of batched requests. The [earlier fairness study](../fairness/README.md) assigned different connection groups to the two traffic classes. Here every connection uses the same mix.

The [Rust client](../client/src/pipeline/mixed.rs) spreads batches through a repeating cycle and offsets the starting position across 32 persistent sockets. For share p in percent, the cycle starts with p batches and 8 × (100 − p) single writes, reduced by their greatest common divisor. The client prepares the bytes before timing, issues a single `write_all` per exchange, reads and validates the complete responses in order, and only then starts the next exchange. Eight distinct 1 KiB titles give equal-length requests and distinguish responses within a batch. Each socket finishes its current cycle at the deadline. The [audit](../mixed.py) checks the exact share per connection, valid latency ordering, byte counts, timing and drain.

## How to read the comparison

108,922,186 measured replies in 288 trials. Host load at trial start ranged from 40.6 to 78.4. The smallest nonempty samples contained 10,040 single writes and 2,354 batch writes.

A new single-worker Rason server handles each trial. API checks and a 300 ms warmup precede one second of measured traffic on fresh connections. We use the [same two server builds](../socket-batch/trials.json) as the previous study. Only the experimental build increases the per-connection read budget from 8 to 9 KiB. The HTTP header and request limits stay unchanged.

CPU 14 uses clients on CPUs 8–13 and CPU 6 uses clients on CPUs 0–5. Each placement runs separately. At every share and CPU, each of the six rounds tests 8 KiB, a repeat of that same binary and 9 KiB. The [runner](../mixed.py) uses all six possible orders, reverses the order between placements and rotates the starting share across rounds. Each comparison matches by share, placement and round.

Throughput counts validated POSTs divided by actual measured time including drain. CPU and runnable wait use Linux schedstat around the measured client. Read counts use the Linux process I/O counters, including calls returning no data. Both counters and latency samples exclude warmup. The [raw trials](trials.json) include per-socket write counts. The test is closed-loop. It excludes any wait to assemble a batch and cannot predict response times under a fixed arrival rate.

## Decision rule

We require all of the following at a given share **and at every higher tested share** on both CPUs. These thresholds are practical criteria for this experiment.

- **Control** requires the median of the six repeat-to-original throughput ratios to be between 0.95 and 1.05.
- **Gain and wins** require at least 5% median paired throughput gain and at least five wins out of six against each 8 KiB reference.
- **p99 and p99.9** each allow up to 5% growth in the median trial percentile for each present class against each reference.

The table shows the less favorable comparison against the two references separately for each metric. Gain, CPU time and read calls use median within-round ratios. Latency uses ratios of trial medians and shows the largest change across present classes and references. The 8 KiB repeat column is the paired throughput change between two runs of the same binary. Decisions use unrounded values. The [report generator](../mixed_report.py) keeps every observation even when a check fails.

| Batched | CPU | 8 KiB repeat | Gain | Faster | CPU/req | Reads/req | Worst p99 | Worst p99.9 | Missed checks |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0% | 14 | +3.93% | -9.51% | 0/6 | +5.96% | +0.00% | +31.39% | +12.63% | gain, wins, p99, p99.9 |
| 0% | 6 | -2.26% | +3.78% | 4/6 | +0.38% | -0.00% | -9.17% | -11.04% | gain, wins |
| 10% | 14 | -3.62% | +0.83% | 3/6 | +0.46% | -1.35% | +1.92% | +4.86% | gain, wins |
| 10% | 6 | +1.13% | -1.52% | 3/6 | -0.21% | -1.35% | +4.37% | -0.51% | gain, wins |
| 25% | 14 | +5.72% | -0.84% | 2/6 | -1.97% | -3.85% | +27.40% | +12.59% | gain, wins, p99, p99.9, control |
| 25% | 6 | +3.13% | -3.23% | 1/6 | -1.90% | -3.85% | +21.39% | +12.19% | gain, wins, p99, p99.9 |
| 50% | 14 | +2.39% | +3.73% | 3/6 | -4.99% | -10.00% | +41.36% | +23.31% | gain, wins, p99, p99.9 |
| 50% | 6 | +2.69% | +7.44% | 4/6 | -4.39% | -10.00% | +13.10% | +11.61% | wins, p99, p99.9 |
| 75% | 14 | +5.98% | +14.04% | 4/6 | -10.39% | -21.43% | +29.09% | +10.79% | wins, p99, p99.9, control |
| 75% | 6 | +0.61% | +18.44% | 6/6 | -10.51% | -21.43% | +13.31% | +10.20% | p99, p99.9 |
| 90% | 14 | -14.11% | +30.46% | 5/6 | -15.56% | -34.61% | +32.23% | +4.74% | p99, control |
| 90% | 6 | +0.13% | +29.64% | 6/6 | -16.31% | -34.61% | +5.04% | -16.81% | p99 |
| 95% | 14 | +0.84% | +31.11% | 5/6 | -15.33% | -41.30% | +9.43% | +3.92% | p99 |
| 95% | 6 | -1.98% | +23.17% | 6/6 | -14.14% | -41.30% | +35.23% | +37.37% | p99, p99.9 |
| 100% | 14 | -2.13% | +32.11% | 6/6 | -15.53% | -49.99% | -11.13% | -7.47% | Pass |
| 100% | 6 | -11.70% | +40.59% | 6/6 | -17.83% | -49.99% | -3.52% | -2.20% | control |

No tested share qualified through 100%.

## Class latency and scheduling

Single latency runs from the start of a single write through validation of its reply. Batch latency ends after the eighth reply passes validation. Both are in milliseconds. Each cell is a median of six trial measurements. A dash marks an absent class. The client sorts each trial's samples separately by class, selecting zero-based index `floor(p × sample count)`. A small class can have just a few samples beyond p99.9.

### CPU 14

| Batched | Build | POSTs/s | CPU ns/req | Runnable wait ns/req | Reads/1k | Single p99 | Single p99.9 | Batch p99 | Batch p99.9 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0% | 8 KiB | 226,705 | 2,472 | 397 | 1,000.14 | 0.924 | 2.409 | — | — |
| 0% | 8 KiB repeat | 241,436 | 2,381 | 380 | 1,000.13 | 0.741 | 2.168 | — | — |
| 0% | 9 KiB | 222,876 | 2,481 | 447 | 1,000.14 | 0.974 | 2.442 | — | — |
| 10% | 8 KiB | 219,338 | 2,381 | 499 | 925.14 | 0.937 | 2.178 | 1.672 | 2.835 |
| 10% | 8 KiB repeat | 218,733 | 2,455 | 567 | 925.15 | 1.073 | 2.325 | 1.505 | 2.994 |
| 10% | 9 KiB | 243,437 | 2,347 | 449 | 912.63 | 0.955 | 2.284 | 1.154 | 2.462 |
| 25% | 8 KiB | 243,430 | 2,224 | 391 | 812.63 | 1.207 | 2.464 | 1.739 | 2.938 |
| 25% | 8 KiB repeat | 255,583 | 2,204 | 320 | 812.62 | 0.936 | 2.320 | 1.515 | 2.697 |
| 25% | 9 KiB | 254,463 | 2,152 | 448 | 781.38 | 1.192 | 2.612 | 1.308 | 2.511 |
| 50% | 8 KiB | 281,777 | 1,851 | 640 | 625.11 | 1.169 | 2.285 | 1.621 | 2.715 |
| 50% | 8 KiB repeat | 290,742 | 1,906 | 422 | 625.11 | 1.189 | 2.260 | 1.628 | 2.831 |
| 50% | 9 KiB | 292,001 | 1,779 | 672 | 562.61 | 1.652 | 2.787 | 1.655 | 2.910 |
| 75% | 8 KiB | 356,893 | 1,569 | 309 | 437.59 | 1.345 | 2.451 | 1.825 | 2.803 |
| 75% | 8 KiB repeat | 391,262 | 1,568 | 180 | 437.58 | 1.109 | 2.150 | 1.592 | 2.693 |
| 75% | 9 KiB | 434,031 | 1,397 | 244 | 343.82 | 1.432 | 2.382 | 1.445 | 2.423 |
| 90% | 8 KiB | 423,429 | 1,330 | 185 | 325.08 | 1.497 | 3.091 | 1.982 | 3.379 |
| 90% | 8 KiB repeat | 384,698 | 1,367 | 318 | 325.08 | 1.931 | 3.177 | 2.469 | 3.810 |
| 90% | 9 KiB | 526,898 | 1,122 | 210 | 212.56 | 1.979 | 3.238 | 1.975 | 3.306 |
| 95% | 8 KiB | 441,395 | 1,287 | 173 | 287.57 | 1.680 | 2.944 | 2.234 | 3.359 |
| 95% | 8 KiB repeat | 427,361 | 1,322 | 221 | 287.57 | 1.725 | 2.897 | 2.313 | 3.741 |
| 95% | 9 KiB | 601,114 | 1,081 | 156 | 168.80 | 1.839 | 3.011 | 1.869 | 3.025 |
| 100% | 8 KiB | 479,039 | 1,224 | 185 | 250.07 | — | — | 2.217 | 4.272 |
| 100% | 8 KiB repeat | 445,629 | 1,215 | 269 | 250.07 | — | — | 2.385 | 3.674 |
| 100% | 9 KiB | 614,859 | 990 | 164 | 125.05 | — | — | 1.971 | 3.400 |

### CPU 6

| Batched | Build | POSTs/s | CPU ns/req | Runnable wait ns/req | Reads/1k | Single p99 | Single p99.9 | Batch p99 | Batch p99.9 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0% | 8 KiB | 245,865 | 2,374 | 318 | 1,000.13 | 1.052 | 2.691 | — | — |
| 0% | 8 KiB repeat | 226,373 | 2,449 | 486 | 1,000.14 | 1.234 | 2.997 | — | — |
| 0% | 9 KiB | 245,184 | 2,387 | 280 | 1,000.13 | 0.955 | 2.394 | — | — |
| 10% | 8 KiB | 261,256 | 2,283 | 188 | 925.12 | 0.870 | 2.224 | 1.571 | 3.276 |
| 10% | 8 KiB repeat | 252,425 | 2,272 | 265 | 925.13 | 1.013 | 2.135 | 1.502 | 2.607 |
| 10% | 9 KiB | 259,817 | 2,282 | 213 | 912.62 | 0.908 | 2.124 | 1.128 | 2.483 |
| 25% | 8 KiB | 250,301 | 2,160 | 486 | 812.63 | 1.367 | 2.788 | 1.885 | 3.304 |
| 25% | 8 KiB repeat | 272,714 | 2,124 | 288 | 812.62 | 0.964 | 2.589 | 1.444 | 3.292 |
| 25% | 9 KiB | 270,652 | 2,095 | 404 | 781.37 | 1.171 | 2.904 | 1.323 | 3.192 |
| 50% | 8 KiB | 325,569 | 1,786 | 263 | 625.10 | 1.167 | 2.294 | 1.533 | 3.044 |
| 50% | 8 KiB repeat | 302,645 | 1,794 | 360 | 625.11 | 1.443 | 2.792 | 1.904 | 3.249 |
| 50% | 9 KiB | 329,329 | 1,725 | 318 | 562.60 | 1.320 | 2.561 | 1.378 | 2.612 |
| 75% | 8 KiB | 377,170 | 1,527 | 198 | 437.58 | 1.433 | 2.796 | 2.049 | 3.499 |
| 75% | 8 KiB repeat | 377,951 | 1,516 | 210 | 437.58 | 1.464 | 2.700 | 1.961 | 3.335 |
| 75% | 9 KiB | 442,475 | 1,334 | 256 | 343.82 | 1.624 | 2.975 | 1.588 | 2.952 |
| 90% | 8 KiB | 446,153 | 1,309 | 168 | 325.07 | 1.379 | 3.083 | 2.054 | 4.299 |
| 90% | 8 KiB repeat | 475,307 | 1,279 | 152 | 325.07 | 1.377 | 3.244 | 1.975 | 3.557 |
| 90% | 9 KiB | 616,508 | 1,095 | 116 | 212.55 | 1.446 | 2.564 | 1.433 | 2.596 |
| 95% | 8 KiB | 453,670 | 1,262 | 236 | 287.57 | 1.795 | 2.912 | 2.440 | 4.175 |
| 95% | 8 KiB repeat | 429,117 | 1,270 | 234 | 287.57 | 1.725 | 2.740 | 2.298 | 3.244 |
| 95% | 9 KiB | 551,206 | 1,067 | 283 | 168.81 | 2.333 | 3.764 | 2.310 | 3.770 |
| 100% | 8 KiB | 547,423 | 1,138 | 95 | 250.06 | — | — | 1.919 | 3.131 |
| 100% | 8 KiB repeat | 517,854 | 1,196 | 96 | 250.06 | — | — | 1.796 | 3.398 |
| 100% | 9 KiB | 700,977 | 980 | 95 | 125.05 | — | — | 1.733 | 3.063 |

## Independent socket counts

In these runs each single required one positive read and one successful write. Each eight-request batch required two of each with 8 KiB and one of each with 9 KiB. At 50% batched that saved 10% of calls. At 95% batched it saved 41.3%. The savings depend on wire length and TCP segmentation. A split batch can take additional calls.

The [counter runner](../mixed_probe.py) uses two separately instrumented servers. Each share gets one run per build and placement with no warmup. The [observations](probes.json) record positive reads, successful writes, completed requests per read and total bytes in both directions. Counts below pool both placements and divide by validated requests. These runs do not enter the timing comparison.

9,409,634 checked replies in 32 separate counter runs.

| Batched | 8 KiB reads/1k | 9 KiB reads/1k | 8 KiB writes/1k | 9 KiB writes/1k |
|---:|---:|---:|---:|---:|
| 0% | 1,000.00 | 1,000.00 | 1,000.00 | 1,000.00 |
| 10% | 925.00 | 912.50 | 925.00 | 912.50 |
| 25% | 812.50 | 781.25 | 812.50 | 781.25 |
| 50% | 625.00 | 562.50 | 625.00 | 562.50 |
| 75% | 437.50 | 343.75 | 437.50 | 343.75 |
| 90% | 325.00 | 212.50 | 325.00 | 212.50 |
| 95% | 287.50 | 168.75 | 287.50 | 168.75 |
| 100% | 250.00 | 125.00 | 250.00 | 125.00 |

## Reproduce

Use the [test prerequisites](../../README.md#tests) with Linux taskset and readable per-process schedstat and I/O counters. Use a fresh directory for a new study. Two `--group SERVER CLIENTS` arguments in `ARGS` select alternative CPU placements.

```sh
out=$(mktemp -d)
make mixed OUT="$out"
```

Replay the published results without starting servers.

```sh
python3 -B bench/mixed_report.py bench/mixed/trials.json --probes bench/mixed/probes.json --chart /tmp/akashi-mixed.svg
```
