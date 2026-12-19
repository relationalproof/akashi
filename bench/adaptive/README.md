# Adaptive HTTP/1.1 socket reads

**All four builds cleared one million responses per second in 20 of 20 full seconds.** In the adaptive build the slowest second reached 1,473,376 responses. Its median second reached 1,586,848 on CPU 14 and 1,714,704 on CPU 6. The one-minute host load average fell from 55.9 to 26.0 across the starts of the eight sustained trials. Even the unchanged default cleared the target this time, up from 6/20 in the [previous run](../read-budget/README.md). These results describe a favorable interval on a shared host.

**Keep the default unchanged.** Against the fixed 8 KiB worker buffer, adaptive reads improved paired throughput at depth 32 by 12.6% on CPU 14 and 15.6% on CPU 6. The fixed 16 KiB worker buffer had higher median throughput at that depth on both CPUs. It also had lower median p99 for single requests on both CPUs. Against the default, adaptive single-request p99 went up on CPU 14 and down on CPU 6.

The [socket trace](io.json) shows the cost of starting small. For 128 requests at depth 32, adaptive reads took five reads and five writes. Fixed 16 KiB took four of each and fixed 8 KiB took eight. All three worker variants retained about 2.3 MiB of process RSS after the 1,024-connection burst. The default retained 23.97 MiB.

## How a connection changes its read size

The [experimental patch](reads.patch) gives each worker 16 KiB of reusable input storage. Each connection starts with an 8 KiB read limit. If either of its last two successful reads supplied at least 8 KiB, the next read can use 16 KiB. The remaining request capacity still bounds every read. EOF, interrupted calls, and would-block results never advance the counter. The decoder keeps its existing 8 KiB header and 64 KiB body limits.

One 32-request burst here takes 12,624 bytes. The initial 8,192-byte read leaves 4,432 bytes. Allowing one short read lets the next burst use all 16 KiB. After two short reads, a new burst starts small again. Even at the small limit, the worker still reserves the full scratch buffer.

The [two-socket trace](io.json) records each successful read as `[requested bytes, received bytes]` under `transitions`. The [probe](../adaptive_io.py) sends a burst on A, a single request on B, then bursts on both. It sends three singles on A while B stays wide. The audit reconstructs each socket's expected limit from its own read history and reconciles the byte counts. The adaptive build also [matched the native CLI](parity.json) on status, headers, and bodies across 14,922 JSON inputs.

## Fixed-depth comparison

This repeats the [read size experiment](../read-budget/README.md#how-to-read-the-results) with the adaptive version in place of private16. The other builds are the production default (`private8`) and worker buffers with fixed limits (`borrowed8` and `borrowed16`). The paired changes and faster-round counts use `borrowed8` as the reference for the worker variants.

The [fixed-depth run](timing.json) pins one server to CPU 14 or 6 and the Rust client to six other physical cores in the same L3 group. The client uses 32 persistent loopback connections. Each batch checks the four JSON cases in sequence, including the expected schema error. At depth 1 each connection advances one case at a time. Each short trial follows a separate 400 ms warmup. The four rounds rotate the order of all builds. Absolute results are independent medians and changes are medians of paired throughput ratios. Batch p99 covers sending the batch through validation of its final response.

The sustained target requires at least one million validated responses in **every** full second of both ten-second runs at depth 32. A batch counts in the second its validation finishes. The drain is excluded from this threshold and included in short-trial throughput. Each CPU has only one sustained trial per build. CPU affinity allows other processes to share those cores. The separate socket traces and process RSS samples use the same binaries as the fixed-depth trials.

218,286,336 checked responses in 136 timed trials. Host load ranged from 26.0 to 84.7.

### Ten consecutive seconds at depth 32

| CPU | Build | Minimum/s | Median/s | Seconds ≥ 1M | CPU ns/request | CPU seconds | Batch p99 µs |
|---:|---|---:|---:|---:|---:|---:|---:|
| 6 | private8 | 1,420,192 | 1,515,584 | 10/10 | 517 | 7.82 | 1,574.0 |
| 6 | adaptive | 1,506,144 | 1,714,704 | 10/10 | 498 | 8.41 | 1,286.6 |
| 6 | borrowed8 | 1,314,528 | 1,438,544 | 10/10 | 565 | 7.97 | 1,452.0 |
| 6 | borrowed16 | 1,548,032 | 1,664,048 | 10/10 | 505 | 8.40 | 1,413.7 |
| 14 | private8 | 1,317,312 | 1,557,856 | 10/10 | 569 | 8.51 | 1,211.1 |
| 14 | adaptive | 1,473,376 | 1,586,848 | 10/10 | 576 | 9.24 | 1,407.8 |
| 14 | borrowed8 | 1,220,736 | 1,339,328 | 10/10 | 641 | 8.62 | 1,434.4 |
| 14 | borrowed16 | 1,520,160 | 1,694,656 | 10/10 | 543 | 9.22 | 1,222.0 |

private8, adaptive, borrowed8, borrowed16 met the target in every full second on both CPUs.

### Four paired rounds per CPU and depth

| CPU | Depth | Build | Requests/s | Δ vs. 8 KiB | Faster rounds | CPU ns/request | Batch p99 µs |
|---:|---:|---|---:|---:|---:|---:|---:|
| 14 | 1 | private8 | 266,279 | — | — | 2,274 | 656.7 |
| 14 | 1 | adaptive | 251,276 | +31.1% | 3/4 | 2,371 | 881.4 |
| 14 | 1 | borrowed8 | 201,406 | — | — | 2,486 | 1,831.1 |
| 14 | 1 | borrowed16 | 261,629 | +35.1% | 3/4 | 2,317 | 680.8 |
| 14 | 4 | private8 | 758,749 | — | — | 969 | 445.5 |
| 14 | 4 | adaptive | 800,789 | +4.6% | 3/4 | 925 | 399.7 |
| 14 | 4 | borrowed8 | 766,643 | — | — | 970 | 538.3 |
| 14 | 4 | borrowed16 | 849,186 | +18.1% | 3/4 | 866 | 392.3 |
| 14 | 16 | private8 | 1,160,596 | — | — | 721 | 1,423.7 |
| 14 | 16 | adaptive | 1,148,977 | +8.0% | 2/4 | 712 | 1,609.2 |
| 14 | 16 | borrowed8 | 1,068,572 | — | — | 755 | 1,696.7 |
| 14 | 16 | borrowed16 | 1,181,546 | +8.2% | 3/4 | 739 | 1,263.6 |
| 14 | 32 | private8 | 1,094,875 | — | — | 747 | 2,546.1 |
| 14 | 32 | adaptive | 1,165,616 | +12.6% | 3/4 | 763 | 2,092.6 |
| 14 | 32 | borrowed8 | 1,008,523 | — | — | 770 | 3,122.5 |
| 14 | 32 | borrowed16 | 1,194,449 | +26.4% | 4/4 | 720 | 2,334.5 |
| 6 | 1 | private8 | 274,201 | — | — | 2,319 | 434.9 |
| 6 | 1 | adaptive | 279,500 | +2.4% | 4/4 | 2,271 | 312.1 |
| 6 | 1 | borrowed8 | 272,887 | — | — | 2,231 | 563.1 |
| 6 | 1 | borrowed16 | 281,028 | +7.9% | 4/4 | 2,282 | 265.3 |
| 6 | 4 | private8 | 509,467 | — | — | 1,060 | 1,671.3 |
| 6 | 4 | adaptive | 447,270 | -8.3% | 2/4 | 1,032 | 2,062.7 |
| 6 | 4 | borrowed8 | 538,961 | — | — | 972 | 1,851.4 |
| 6 | 4 | borrowed16 | 561,003 | +1.2% | 2/4 | 1,031 | 1,423.3 |
| 6 | 16 | private8 | 1,029,596 | — | — | 703 | 1,877.4 |
| 6 | 16 | adaptive | 1,045,636 | +19.4% | 3/4 | 736 | 1,610.9 |
| 6 | 16 | borrowed8 | 947,725 | — | — | 808 | 2,032.7 |
| 6 | 16 | borrowed16 | 1,277,891 | +35.5% | 4/4 | 629 | 1,332.1 |
| 6 | 32 | private8 | 847,781 | — | — | 750 | 3,443.0 |
| 6 | 32 | adaptive | 868,922 | +15.6% | 3/4 | 726 | 4,348.6 |
| 6 | 32 | borrowed8 | 824,358 | — | — | 835 | 3,564.9 |
| 6 | 32 | borrowed16 | 879,747 | +16.0% | 3/4 | 748 | 4,529.8 |

### Successful socket reads / writes per 128 requests

| Build | Depth 1 | Depth 4 | Depth 16 | Depth 32 |
|---|---:|---:|---:|---:|
| private8 | 128 / 128 | 32 / 32 | 8 / 8 | 8 / 8 |
| adaptive | 128 / 128 | 32 / 32 | 8 / 8 | 5 / 5 |
| borrowed8 | 128 / 128 | 32 / 32 | 8 / 8 | 8 / 8 |
| borrowed16 | 128 / 128 | 32 / 32 | 8 / 8 | 4 / 4 |

### Median process RSS in MiB with 1,024 connections

| Build | Idle | Complete | Partial | Resumed | After depth 32 |
|---|---:|---:|---:|---:|---:|
| private8 | 10.44 | 10.44 | 10.44 | 10.44 | 23.97 |
| adaptive | 1.02 | 1.03 | 2.28 | 2.29 | 2.31 |
| borrowed8 | 1.01 | 1.01 | 2.27 | 2.27 | 2.29 |
| borrowed16 | 1.02 | 1.03 | 2.28 | 2.29 | 2.32 |

## Alternating bursts and singles

The [mixed run](cycles.json) repeats a six-step cycle on every connection. The client sends 32 POSTs together, then another 32, then four one at a time. Each step waits for and checks all responses before the next step. Sockets finish the whole 68-response cycle after the timer expires. Four one-second rounds per CPU rotate all four builds with the same warmup and placement as above.

The last six columns show the **median of the four trial p99 values in microseconds** at each position. Each burst covers all 32 responses. Each single covers one response. The load generator rotates the first JSON case by socket. The fixed-depth and mixed runs used the same server executables. The Rust client gained cycle support between captures, so its hash changed. Compare the builds within each run.

With adaptive reads, the second burst had a lower p99 than the first on both CPUs, falling from 835 to 535 µs on CPU 14 and from 1,310 to 873 µs on CPU 6. Each of the four singles had a lower median p99 than its counterpart with fixed 16 KiB worker reads. Against the default, the first single after the two bursts was slower on both CPUs. This distinction matters when a client alternates batch sizes.

39,567,840 checked responses in 32 mixed trials.

| CPU | Build | Requests/s | CPU ns/request | Burst 1 | Burst 2 | Single 1 | Single 2 | Single 3 | Single 4 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 14 | private8 | 1,317,288 | 643 | 802.3 | 809.2 | 447.9 | 454.5 | 467.4 | 462.5 |
| 14 | adaptive | 1,380,156 | 619 | 835.3 | 534.8 | 525.1 | 502.7 | 504.7 | 500.5 |
| 14 | borrowed8 | 1,194,717 | 706 | 906.5 | 939.6 | 542.1 | 523.2 | 536.0 | 535.9 |
| 14 | borrowed16 | 1,370,414 | 634 | 664.9 | 692.8 | 667.2 | 639.8 | 634.3 | 631.8 |
| 6 | private8 | 1,059,463 | 750 | 1,348.6 | 1,321.1 | 838.6 | 859.0 | 903.6 | 871.8 |
| 6 | adaptive | 1,153,188 | 677 | 1,309.7 | 873.2 | 873.2 | 817.0 | 820.6 | 800.5 |
| 6 | borrowed8 | 1,162,717 | 705 | 1,070.4 | 1,087.4 | 614.9 | 592.0 | 583.9 | 576.0 |
| 6 | borrowed16 | 1,269,156 | 644 | 918.8 | 943.1 | 923.6 | 928.5 | 894.9 | 884.6 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux taskset, and strace with TCP endpoint decoding and `--kill-on-exit` support. Both the client and the server need more than 1,024 file descriptors for the memory test. To select different CPUs, pass two `--group SERVER CLIENTS` pairs to `make read-budget` in `ARGS`. Each pair must share its own L3 cache and use distinct physical cores.

```sh
set -eu
out=$(mktemp -d)
make build
python3 -B bench/read_budget_build.py --adaptive --out "$out/bin"
AKASHI_TEST_BINARY="$out/bin/adaptive/akashi_cli" python3 -B tests/runtime.py Runtime
python3 -B bench/depth.py "$out/bin/adaptive/rason_server" --out "$out/parity.json"
make read-budget ARGS="--adaptive --bin $out/bin --out $out/timing.json"
python3 -B bench/read_budget_io.py --bin "$out/bin" --timing "$out/timing.json" --out "$out/io.json"
python3 -B bench/read_budget_report.py "$out/timing.json" "$out/io.json"
make read-cycles ARGS="--bin $out/bin --timing $out/timing.json --out $out/cycles.json"
```
