# Socket read size and sustained HTTP/1.1 throughput

**Akashi with a 16 KiB buffer per worker reached one million responses per second in 18 of 20 full seconds.** At depth 32 it cleared the target for ten consecutive seconds on CPU 14. On CPU 6 it fell short twice, at 977,888 and 960,256. Its median second was 1,127,664 on CPU 14 and 1,075,232 on CPU 6.

**Keep the 8 KiB per-connection default.** At depth 32 the borrowed 16 KiB candidate won all eight short comparisons against borrowed 8 KiB, with median paired gains of 12.5% and 21.9%. At depth 1 the paired changes were −2.1% and −10.3%, and median batch p99 increased on both CPUs. The [earlier fixed-rate study](../borrowed/README.md) also found mixed tail latency with borrowed buffers.

The socket trace explains where the larger budget helps. A 32-request batch fits in one 16 KiB read. Both designs went from eight reads and eight writes to four of each per 128 requests. Smaller batches saw no call savings. After 1,024 connections each processed a batch of 32, median RSS was 2.32 MiB with borrowed 16 KiB, 23.97 MiB with the default, and 34.45 MiB with private 16 KiB. Idle RSS alone would give a different picture because reserved storage may have untouched pages.

## What changed

The [builder](../read_budget_build.py) compiles the stock Akashi runtime (`private8`) and three disposable variants. The private versions store input and output buffers on each connection. The [borrowed versions](../transport/borrowed.patch) reuse worker buffers across events, keeping unfinished requests and blocked writes on the connection. The number in each build name gives the maximum socket read in KiB. A partial request, available buffer space, or the TCP stack can shorten a read.

The 16 KiB variants widen the socket read and its backing storage. All four builds use the same [HTTP decoder](../../src/http.rt) with an 8 KiB header limit and a 64 KiB body limit. Both [private16](private16.json) and [borrowed16](borrowed16.json) matched the native CLI on status, headers, and body for all 14,922 JSON inputs. The [runtime tests](../../tests/runtime.py) also queue an 8,192- or 8,193-byte header behind a short request, check partial requests across sockets, and exercise blocked writes.

## How to read the results

- Each trial pins a fresh Rason JSON server to one logical CPU. The Rust load generator uses six other physical cores sharing that server's L3 cache. The groups are CPU 14 with clients on 8–13 and CPU 6 with clients on 0–5. Other processes can use the same CPUs.
- The [load generator](../client/src/pipeline.rs) uses 32 persistent loopback sockets after a separate 400 ms warmup. Each sends a whole batch and validates every response in order before sending again. The four POST cases include a Unicode title, a 1 KiB title, and one expected HTTP 400. The counts include all four cases. A batch of 32 requests takes 12,624 bytes on this host.
- **Sustained target** — At least 1,000,000 validated responses in every full second of both ten-second depth-32 trials for a build. The second CPU runs the four builds in reverse order. Each batch counts at the instant its last response passes validation. The final drain is recorded separately in `outside_seconds`. One run per build per CPU gives a limited view of variation over time.
- **Short trials** — Four one-second rounds put each build in each position once per depth and CPU. Throughput includes the drain in both the response count and elapsed time. Changes use the median of within-round ratios against the corresponding 8 KiB version. The absolute columns are independent medians. Each socket finishes its four-case cycle.
- **Latency and CPU** — Batch p99 spans the client write through validation of the last response in that batch. It measures a closed loop and can miss delays that would accumulate under a fixed arrival rate. Server process CPU time covers the measured client invocation, including connection setup. The [timing data](timing.json) include the complete per-second series, CPU topology, and executable hashes.
- **Untimed measurements** — A [separate run](io.json) checks the same executables. For each depth, strace counts positive-byte calls on one connection and reconciles request and response bytes. The memory test samples process RSS from Linux `smaps_rollup` in four rotations. Each snapshot series follows 1,024 sockets from acceptance through a complete POST, a second POST missing its last byte, completion, and a final batch of 32 per socket. RSS includes allocator retention and excludes kernel socket buffers.

## Measurements

159,702,248 checked responses in 136 timed trials. Host load ranged from 51.9 to 91.3.

### Ten consecutive seconds at depth 32

| CPU | Build | Minimum/s | Median/s | Seconds ≥ 1M | CPU ns/request | CPU seconds | Batch p99 µs |
|---:|---|---:|---:|---:|---:|---:|---:|
| 6 | private8 | 836,160 | 892,096 | 2/10 | 822 | 7.52 | 2,685.9 |
| 6 | private16 | 943,744 | 1,039,232 | 8/10 | 762 | 7.96 | 2,798.4 |
| 6 | borrowed8 | 827,936 | 873,616 | 0/10 | 851 | 7.54 | 2,856.8 |
| 6 | borrowed16 | 960,256 | 1,075,232 | 8/10 | 686 | 8.03 | 2,773.1 |
| 14 | private8 | 781,344 | 987,264 | 4/10 | 823 | 7.84 | 2,972.0 |
| 14 | private16 | 968,064 | 1,079,680 | 8/10 | 798 | 8.64 | 2,748.3 |
| 14 | borrowed8 | 948,064 | 1,031,728 | 6/10 | 795 | 8.43 | 2,162.3 |
| 14 | borrowed16 | 1,037,824 | 1,127,664 | 10/10 | 736 | 8.70 | 2,387.1 |

No build met the target in every full second on both CPUs.

### Four paired rounds per CPU and depth

| CPU | Depth | Build | Requests/s | Δ vs. 8 KiB | Faster rounds | CPU ns/request | Batch p99 µs |
|---:|---:|---|---:|---:|---:|---:|---:|
| 14 | 1 | private8 | 190,290 | — | — | 2,514 | 1,898.9 |
| 14 | 1 | private16 | 206,647 | +4.3% | 3/4 | 2,453 | 1,719.3 |
| 14 | 1 | borrowed8 | 215,946 | — | — | 2,456 | 1,399.7 |
| 14 | 1 | borrowed16 | 206,751 | -2.1% | 2/4 | 2,470 | 1,574.6 |
| 14 | 4 | private8 | 473,770 | — | — | 1,191 | 1,809.8 |
| 14 | 4 | private16 | 418,516 | -5.2% | 2/4 | 1,251 | 2,339.0 |
| 14 | 4 | borrowed8 | 483,283 | — | — | 1,193 | 1,839.0 |
| 14 | 4 | borrowed16 | 563,788 | +10.5% | 3/4 | 1,116 | 1,429.3 |
| 14 | 16 | private8 | 817,926 | — | — | 873 | 2,556.7 |
| 14 | 16 | private16 | 810,641 | -10.1% | 1/4 | 876 | 2,742.3 |
| 14 | 16 | borrowed8 | 825,077 | — | — | 890 | 2,445.4 |
| 14 | 16 | borrowed16 | 827,641 | -2.6% | 1/4 | 828 | 2,630.0 |
| 14 | 32 | private8 | 781,349 | — | — | 894 | 3,880.8 |
| 14 | 32 | private16 | 960,915 | +23.0% | 4/4 | 844 | 3,128.7 |
| 14 | 32 | borrowed8 | 871,114 | — | — | 879 | 3,088.8 |
| 14 | 32 | borrowed16 | 979,691 | +12.5% | 4/4 | 785 | 3,484.8 |
| 6 | 1 | private8 | 189,813 | — | — | 2,373 | 1,527.3 |
| 6 | 1 | private16 | 212,854 | +7.6% | 3/4 | 2,389 | 1,520.5 |
| 6 | 1 | borrowed8 | 229,156 | — | — | 2,325 | 1,403.0 |
| 6 | 1 | borrowed16 | 187,265 | -10.3% | 1/4 | 2,361 | 1,900.9 |
| 6 | 4 | private8 | 498,431 | — | — | 1,148 | 1,828.9 |
| 6 | 4 | private16 | 472,043 | -2.2% | 2/4 | 1,146 | 1,913.4 |
| 6 | 4 | borrowed8 | 418,161 | — | — | 1,134 | 2,189.7 |
| 6 | 4 | borrowed16 | 479,041 | +4.3% | 3/4 | 1,126 | 2,021.8 |
| 6 | 16 | private8 | 871,024 | — | — | 821 | 2,477.2 |
| 6 | 16 | private16 | 846,502 | -0.1% | 2/4 | 847 | 2,375.2 |
| 6 | 16 | borrowed8 | 840,630 | — | — | 844 | 2,375.2 |
| 6 | 16 | borrowed16 | 860,641 | +9.7% | 2/4 | 819 | 2,584.1 |
| 6 | 32 | private8 | 741,350 | — | — | 844 | 3,698.8 |
| 6 | 32 | private16 | 811,954 | +20.4% | 3/4 | 807 | 4,007.4 |
| 6 | 32 | borrowed8 | 805,481 | — | — | 850 | 3,473.0 |
| 6 | 32 | borrowed16 | 969,129 | +21.9% | 4/4 | 749 | 3,310.6 |

### Successful socket reads / writes per 128 requests

| Build | Depth 1 | Depth 4 | Depth 16 | Depth 32 |
|---|---:|---:|---:|---:|
| private8 | 128 / 128 | 32 / 32 | 8 / 8 | 8 / 8 |
| private16 | 128 / 128 | 32 / 32 | 8 / 8 | 4 / 4 |
| borrowed8 | 128 / 128 | 32 / 32 | 8 / 8 | 8 / 8 |
| borrowed16 | 128 / 128 | 32 / 32 | 8 / 8 | 4 / 4 |

### Median process RSS in MiB with 1,024 connections

| Build | Idle | Complete | Partial | Resumed | After depth 32 |
|---|---:|---:|---:|---:|---:|
| private8 | 10.44 | 10.44 | 10.44 | 10.44 | 23.97 |
| private16 | 1.34 | 6.38 | 6.38 | 6.38 | 34.45 |
| borrowed8 | 1.01 | 1.02 | 2.27 | 2.27 | 2.30 |
| borrowed16 | 1.02 | 1.03 | 2.28 | 2.29 | 2.32 |

## Reproduce

Start at the repository root with the [test prerequisites](../../README.md#tests), Linux taskset, and strace with TCP endpoint decoding and `--kill-on-exit` support. The memory test needs file descriptor limits above 1,024 on both processes. To change CPU placement, pass two `--group SERVER CLIENTS` pairs in `ARGS`. Use separate L3 groups with disjoint physical cores.

```sh
set -eu
out=$(mktemp -d)
make build
python3 -B bench/read_budget_build.py --out "$out/bin"
for app in private8 private16 borrowed8 borrowed16; do
    AKASHI_TEST_BINARY="$out/bin/$app/akashi_cli" python3 -B tests/runtime.py Runtime
done
for app in private16 borrowed16; do
    python3 -B bench/depth.py "$out/bin/$app/rason_server" --out "$out/$app.json"
done
make read-budget ARGS="--bin $out/bin --out $out/timing.json"
python3 -B bench/read_budget_io.py --bin "$out/bin" --timing "$out/timing.json" --out "$out/io.json"
python3 -B bench/read_budget_report.py "$out/timing.json" "$out/io.json"
```
