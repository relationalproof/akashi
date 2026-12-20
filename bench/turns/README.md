# How much batch work runs ahead of a single POST?

**Leave the public 8 KiB worker unchanged.** Limiting a socket to two or four requests per callback reduced the average CPU time spent on batches ahead of singles in all six mixed traffic and CPU combinations. The end-to-end results were less consistent. Only 3 of 12 comparisons passed all four checks. Neither limit passed on both CPU placements at any tested share.

At **95% batched**, a four-request limit cut mean preceding batch CPU from 79.82 to 31.33 µs on CPU 14 and from 80.30 to 38.04 µs on CPU 6. In separate timing runs, single p99.9 fell 33.9% on CPU 14, with four wins in four rounds. On CPU 6 it fell only 1.9%, with two wins, and batch p99.9 rose 26.9%. At **75% batched**, both limits hurt median paired throughput and both latency tails on both CPUs.

![Paired changes in single p99.9, throughput and batch p99.9 for two callback limits on two CPU placements](comparison.svg)

## What changes inside the worker

The [previous study](../mixed/README.md) found that a 9 KiB read can fit eight 1,152-byte POSTs. That saves socket calls but can also put eight requests ahead of the next ready socket. We used four [isolated builds](../turn_build.py).

- **8 KiB** runs the public worker.
- **9 KiB** increases the input buffer and read size while preserving the HTTP limits. This is the reference for both caps.
- **9 KiB / 4** and **9 KiB / 2** use the same larger read size. The [experimental patch](budget.patch) pauses decoding after four or two requests if input remains. It saves the socket and input offset in a FIFO with room for one continuation per ready descriptor. The worker visits all fresh descriptors in the current epoll result before draining the FIFO in order. A continuation can yield again.

The worker retains queued responses across turns and resumes from buffered bytes without another read. It flushes accumulated replies in order once the decoder reaches the end, an incomplete request or a close. A socket that becomes ready during processing still waits for the next poll. This limits who can benefit and can delay a full batch's response.

Both [two](two.json) and [four](four.json) matched the native CLI on status, headers and body for 14,922 JSON inputs each. Both CLI variants passed 26 socket tests, including an incomplete next request after two, four or eight complete requests.

## Paired timing results

78,951,718 measured responses in 160 timing trials. Host load at trial start ranged from 40.4 to 121.8. The 24 separate traces covered 10,337,088 responses in 3,824,927 client callbacks. Thread CPU timestamps tied in 301 callbacks (0.008%).

Each cell compares the cap with uncapped 9 KiB on the same CPU, at the same share and in the same round. Changes are medians of four candidate/reference ratios minus one. Wins count rounds with strictly lower single p99.9. A pass requires at least 5% lower single p99.9, at least three wins, at most 5% throughput loss and at most 5% higher batch p99.9. We require a pass on both placements for the same cap and share. CPU cost is diagnostic. The all-single and all-batch controls appear below.

| Batched | CPU | Budget | POSTs/s | CPU/req | Single p99.9 | Wins | Batch p99.9 | Pass |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 75% | 14 | 4 | -6.3% | +3.1% | +3.5% | 1/4 | +16.9% | No |
| 75% | 14 | 2 | -9.5% | +6.2% | +34.5% | 1/4 | +48.7% | No |
| 75% | 6 | 4 | -16.2% | +7.3% | +16.5% | 2/4 | +17.6% | No |
| 75% | 6 | 2 | -8.8% | +12.6% | +16.6% | 1/4 | +22.0% | No |
| 90% | 14 | 4 | -1.5% | -1.0% | -6.5% | 2/4 | +10.1% | No |
| 90% | 14 | 2 | -4.7% | +2.2% | +8.2% | 1/4 | +27.5% | No |
| 90% | 6 | 4 | -2.8% | +6.7% | -12.2% | 3/4 | +2.4% | Yes |
| 90% | 6 | 2 | +10.7% | +0.0% | -38.5% | 4/4 | -15.0% | Yes |
| 95% | 14 | 4 | +4.5% | -0.5% | -33.9% | 4/4 | -22.1% | Yes |
| 95% | 14 | 2 | +0.7% | +3.5% | -17.7% | 2/4 | -5.7% | No |
| 95% | 6 | 4 | +2.3% | -2.1% | -1.9% | 2/4 | +26.9% | No |
| 95% | 6 | 2 | +3.0% | -1.7% | -27.3% | 3/4 | +11.6% | No |

### Workload and limits

The [Rust client](../client/src/pipeline/mixed.rs) uses 32 persistent loopback connections. The percentage counts logical POSTs sent in writes of eight on **each** connection. The remaining writes carry one POST each. The client staggers a repeating mix across sockets. Eight different 1 KiB titles let the client check response order. It times each write through validation of the last reply, then sends the next write. This closed-loop workload excludes time to form a batch and cannot estimate latency at a fixed arrival rate.

The [runner](../turns.py) starts a fresh single-worker Rason server for each trial. API checks and 300 ms of warmup precede a one-second measurement on new connections. Each socket finishes its current cycle. POSTs/s includes the drain. Each build occupies each of four positions once per share and CPU, with the order reversed across placements. CPU 14 uses clients on CPUs 8–13 and CPU 6 uses CPUs 0–5. The placements run separately. The [timing data](trials.json) include Linux schedstat CPU and runnable wait counters around the measured load.

These are short trials on a busy shared host. At 90% batched on CPU 6, median runnable wait per POST was 1,209 ns for uncapped 9 KiB and 205 ns with a cap of two. Scheduling differences could explain some of that apparent win. Before adopting a cap, repeat longer matched rounds on reserved cores and measure the delay before the next poll separately.

## What the worker did

The [instrumented builds](../turn_trace_build.py) measure thread CPU inside each client callback, including continuations. Both uncapped probes use the same counting code with an unlimited request budget. Each probe runs once per mixed share and placement without warmup. The worker buffers events in memory and exports them after connections close. These [observations](observations.json) are separate from the timing trials.

The table pools callback counts by build and number of completed requests. Zero includes callbacks that close a connection. A callback completing one request may be the end of a batch. CPU per request divides the group mean by completed requests. Equal thread-clock readings contribute zero to the mean.

| Build | Requests completed | Callbacks | Mean CPU µs/callback | CPU µs/request |
|---|---:|---:|---:|---:|
| 8 KiB | 0 | 192 | 0.399 | — |
| 8 KiB | 1 | 513,973 | 2.549 | 2.549 |
| 8 KiB | 7 | 240,093 | 7.396 | 1.057 |
| 9 KiB | 0 | 192 | 0.393 | — |
| 9 KiB | 1 | 339,160 | 2.510 | 2.510 |
| 9 KiB | 8 | 296,815 | 8.037 | 1.005 |
| 9 KiB / 4 | 0 | 192 | 0.403 | — |
| 9 KiB / 4 | 1 | 346,328 | 2.448 | 2.448 |
| 9 KiB / 4 | 4 | 609,462 | 4.059 | 1.015 |
| 9 KiB / 2 | 0 | 192 | 0.371 | — |
| 9 KiB / 2 | 1 | 312,048 | 2.500 | 2.500 |
| 9 KiB / 2 | 2 | 1,166,280 | 2.164 | 1.082 |

### Delay within the ready set

The [trace reader](../turn_trace.py) replays the client's cycle from each socket's acceptance index and checks per-socket write totals, offsets and continuation order. With an 8 KiB read, both parts of a 7 + 1 split belong to the same batch. A single is **behind** when an earlier callback in the same poll completed work from a batch. **Clear** means no such callback preceded it. Earlier single requests may still contribute to delay.

All times below are **µs**. Mean prior batch CPU sums the thread time of those preceding batch callbacks and averages over all singles, including zeros. The p99 columns measure wall time from epoll return to the start of the single's callback. They include preemption and tracing overhead and exclude time waiting for epoll to return. These measurements cover only part of client latency. Resumed counts callbacks that continued decoding a buffered suffix.

| Batched | CPU | Build | Resumed | Singles behind batches | Mean prior batch CPU | All p99 | Clear p99 | Behind p99 |
|---:|---:|---|---:|---:|---:|---:|---:|---:|
| 75% | 14 | 8 KiB | 0 | 88.8% | 28.17 | 283.04 | 51.41 | 347.67 |
| 75% | 14 | 9 KiB | 0 | 83.7% | 26.81 | 836.76 | 51.16 | 1110.77 |
| 75% | 14 | 9 KiB / 4 | 36,093 | 80.4% | 11.76 | 317.12 | 82.39 | 445.65 |
| 75% | 14 | 9 KiB / 2 | 80,964 | 83.7% | 9.85 | 1135.55 | 76.51 | 1220.09 |
| 75% | 6 | 9 KiB / 2 | 103,482 | 84.5% | 9.33 | 143.08 | 81.89 | 154.06 |
| 75% | 6 | 9 KiB / 4 | 37,311 | 81.8% | 14.85 | 158.35 | 91.38 | 190.81 |
| 75% | 6 | 9 KiB | 0 | 87.3% | 31.41 | 425.93 | 70.67 | 619.23 |
| 75% | 6 | 8 KiB | 0 | 90.5% | 29.05 | 262.69 | 36.74 | 289.08 |
| 90% | 14 | 9 KiB / 2 | 186,300 | 89.4% | 14.43 | 111.87 | 31.89 | 114.11 |
| 90% | 14 | 9 KiB / 4 | 60,174 | 89.1% | 24.88 | 137.90 | 49.98 | 139.28 |
| 90% | 14 | 9 KiB | 0 | 91.7% | 53.11 | 832.91 | 26.21 | 934.48 |
| 90% | 14 | 8 KiB | 0 | 93.8% | 44.82 | 413.83 | 34.83 | 444.45 |
| 90% | 6 | 8 KiB | 0 | 93.6% | 49.81 | 407.00 | 45.24 | 454.52 |
| 90% | 6 | 9 KiB | 0 | 93.5% | 60.11 | 297.92 | 28.44 | 308.28 |
| 90% | 6 | 9 KiB / 4 | 53,505 | 90.2% | 26.88 | 184.10 | 57.37 | 207.37 |
| 90% | 6 | 9 KiB / 2 | 142,128 | 89.4% | 16.37 | 175.62 | 44.87 | 198.73 |
| 95% | 14 | 8 KiB | 0 | 96.2% | 62.00 | 262.83 | 9.60 | 263.89 |
| 95% | 14 | 9 KiB | 0 | 93.4% | 79.82 | 1168.37 | 16.96 | 1277.29 |
| 95% | 14 | 9 KiB / 4 | 60,173 | 92.2% | 31.33 | 320.87 | 19.30 | 353.12 |
| 95% | 14 | 9 KiB / 2 | 184,110 | 94.0% | 21.91 | 111.64 | 19.29 | 113.24 |
| 95% | 6 | 9 KiB / 2 | 177,726 | 94.6% | 22.89 | 205.18 | 16.72 | 218.31 |
| 95% | 6 | 9 KiB / 4 | 57,475 | 94.0% | 38.04 | 291.66 | 23.68 | 327.20 |
| 95% | 6 | 9 KiB | 0 | 94.2% | 80.30 | 1256.33 | 18.92 | 1311.11 |
| 95% | 6 | 8 KiB | 0 | 95.5% | 59.63 | 769.36 | 13.21 | 793.45 |

## Medians by build

Each value is the median of four per-trial measurements. The latency columns are in **ms**. Taking ratios of these medians can give a different result from pairing rounds first.

### Server CPU 14

| Batched | Build | POSTs/s | CPU ns/req | Wait ns/req | Single p99 | Single p99.9 | Batch p99 | Batch p99.9 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 0% | 8 KiB | 237,817 | 2,420 | 289 | 1.087 | 2.512 | — | — |
| 0% | 9 KiB | 203,088 | 2,509 | 826 | 1.680 | 3.317 | — | — |
| 0% | 9 KiB / 4 | 225,679 | 2,467 | 489 | 1.195 | 3.094 | — | — |
| 0% | 9 KiB / 2 | 224,403 | 2,465 | 469 | 1.294 | 3.504 | — | — |
| 75% | 8 KiB | 362,722 | 1,547 | 234 | 1.435 | 2.518 | 1.898 | 2.996 |
| 75% | 9 KiB | 566,319 | 1,209 | 122 | 1.039 | 2.019 | 1.062 | 2.123 |
| 75% | 9 KiB / 4 | 510,478 | 1,277 | 136 | 1.001 | 2.225 | 1.231 | 2.447 |
| 75% | 9 KiB / 2 | 533,281 | 1,258 | 149 | 0.947 | 2.664 | 1.503 | 3.141 |
| 90% | 8 KiB | 495,883 | 1,261 | 88 | 1.149 | 2.085 | 1.514 | 2.419 |
| 90% | 9 KiB | 646,524 | 1,076 | 75 | 1.330 | 2.456 | 1.368 | 2.483 |
| 90% | 9 KiB / 4 | 636,971 | 1,059 | 102 | 1.055 | 2.307 | 1.494 | 2.717 |
| 90% | 9 KiB / 2 | 605,334 | 1,112 | 161 | 1.299 | 2.534 | 1.789 | 2.945 |
| 95% | 8 KiB | 463,753 | 1,245 | 175 | 1.505 | 2.441 | 2.086 | 3.108 |
| 95% | 9 KiB | 724,987 | 995 | 60 | 1.264 | 2.509 | 1.267 | 2.550 |
| 95% | 9 KiB / 4 | 710,052 | 1,020 | 52 | 0.981 | 1.813 | 1.347 | 2.126 |
| 95% | 9 KiB / 2 | 672,294 | 1,034 | 101 | 1.186 | 2.064 | 1.624 | 2.380 |
| 100% | 8 KiB | 535,414 | 1,152 | 114 | — | — | 1.812 | 3.004 |
| 100% | 9 KiB | 632,806 | 1,023 | 134 | — | — | 1.816 | 2.987 |
| 100% | 9 KiB / 4 | 705,368 | 1,024 | 94 | — | — | 1.645 | 2.963 |
| 100% | 9 KiB / 2 | 639,140 | 1,028 | 211 | — | — | 2.238 | 2.998 |

### Server CPU 6

| Batched | Build | POSTs/s | CPU ns/req | Wait ns/req | Single p99 | Single p99.9 | Batch p99 | Batch p99.9 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 0% | 8 KiB | 228,767 | 2,406 | 511 | 1.327 | 3.138 | — | — |
| 0% | 9 KiB | 234,396 | 2,416 | 356 | 1.129 | 2.824 | — | — |
| 0% | 9 KiB / 4 | 230,192 | 2,386 | 494 | 1.278 | 2.966 | — | — |
| 0% | 9 KiB / 2 | 235,159 | 2,383 | 352 | 1.111 | 2.692 | — | — |
| 75% | 8 KiB | 398,626 | 1,467 | 462 | 2.009 | 3.074 | 2.585 | 3.550 |
| 75% | 9 KiB | 429,871 | 1,250 | 578 | 1.943 | 3.488 | 1.896 | 3.586 |
| 75% | 9 KiB / 4 | 348,252 | 1,267 | 1,214 | 2.642 | 4.185 | 2.916 | 4.584 |
| 75% | 9 KiB / 2 | 497,059 | 1,279 | 158 | 1.162 | 2.282 | 1.529 | 2.576 |
| 90% | 8 KiB | 498,876 | 1,160 | 101 | 1.234 | 2.563 | 1.683 | 2.788 |
| 90% | 9 KiB | 418,849 | 1,075 | 1,209 | 3.074 | 6.221 | 2.986 | 6.290 |
| 90% | 9 KiB / 4 | 431,766 | 1,170 | 804 | 2.713 | 4.255 | 3.392 | 5.232 |
| 90% | 9 KiB / 2 | 552,986 | 1,096 | 205 | 1.363 | 2.547 | 1.897 | 2.791 |
| 95% | 8 KiB | 524,340 | 1,191 | 82 | 1.231 | 2.518 | 1.555 | 2.920 |
| 95% | 9 KiB | 728,286 | 1,011 | 82 | 1.273 | 2.617 | 1.312 | 2.556 |
| 95% | 9 KiB / 4 | 693,298 | 1,002 | 99 | 1.089 | 2.214 | 1.536 | 2.563 |
| 95% | 9 KiB / 2 | 735,863 | 1,006 | 44 | 0.979 | 2.091 | 1.354 | 2.466 |
| 100% | 8 KiB | 428,723 | 996 | 753 | — | — | 3.349 | 5.867 |
| 100% | 9 KiB | 512,059 | 870 | 824 | — | — | 3.496 | 6.226 |
| 100% | 9 KiB / 4 | 481,457 | 974 | 1,106 | — | — | 3.881 | 5.322 |
| 100% | 9 KiB / 2 | 497,060 | 922 | 1,100 | — | — | 4.601 | 7.053 |

## Reproduce

Use the [test prerequisites](../../README.md#tests) on Linux with taskset and readable process I/O and schedstat counters. Select two separate L3 groups with equal-size client pools using two `--group SERVER CLIENTS` arguments in `ARGS` if the default CPUs do not fit the host.

```sh
out=$(mktemp -d)
make turns OUT="$out"
for name in two four; do
  AKASHI_TEST_BINARY="$out/bin/$name-cli" python3 -B tests/runtime.py Runtime
  python3 -B bench/depth.py "$out/bin/$name" --out "$out/$name.json"
done
```

To retain individual callback logs locally, rerun the trace stage with `--raw`. The repository includes summary statistics and client results for each probe.

```sh
python3 -B bench/turn_trace.py "$out/trials.json" --bin "$out/trace" --raw "$out/events" --out "$out/replay.json"
```

Regenerate the published tables and chart without starting servers.

```sh
python3 -B bench/turn_report.py bench/turns --chart /tmp/akashi-turns.svg
```
