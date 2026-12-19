# Single-pass JSON encoding

**The new writer reduced server CPU time per request in 30 of 32 short HTTP pairs.** The median reduction was 3.8%. All 18 observed sends reused the warm buffer without allocating or resizing it, even when escaping increased the number of digits in Content-Length.

Throughput and p99 varied by CPU and read policy. The best ten-second median reached 1,108,032 responses/s with the experimental 16 KiB buffer. No sustained trial reached two million responses in any full second.

The [Rason example](../../examples/rason/src/main.rt) uses the experimental [direct JSON API](../../README.md#direct-json-output-experimental). This study compares two implementations of that API against the [poc.28 two-pass writer](../direct-output/README.md). The public handler API, middleware behavior, JSON escaping rules, and default 8 KiB socket read budget are unchanged.

## How the writer works

For a nonempty object with *n* string pairs, the unescaped length is one byte plus six bytes per pair plus the byte lengths of all keys and values. The six bytes cover four quotes, a colon, and a comma. The extra byte accounts for two braces and the missing first comma. An empty object is two bytes.

The [HTTP writer](../../src/http.rt) uses these slice lengths to write a provisional Content-Length and reserve space. It then [escapes and emits](../../src/json.rt) each string once. The provisional length is exact for unescaped strings, including non-ASCII UTF-8. Otherwise, the writer calculates the byte count from the output offsets and fixes the header before the batch can be sent.

A control byte expands to at most six bytes. That bounds the length increase to one extra decimal digit. If a digit is needed, the writer shifts only this response's body one byte to the right. It never pads a length with zeros or spaces. The tradeoff is an occasional overlapping copy. An undersized buffer can also grow while encoding escaped strings.

[Core tests](../../src/http.rt) compare complete HTTP bytes for adjacent frames with lengths around 10, 100, 1,000, 10,000, and 100,000 bytes. They cover escapes in both keys and values. A [socket test](../../tests/rason_server.py) interleaves both width changes below with other responses in a persistent connection, including a large title and an expected 400 error.

## Heap measurements

All 18 warmed sends had zero allocations and zero resizes, including the six that shifted the body. Both versions used the same allocations across each full request. Escaped input still required decoding storage.

The [GDB probe](../direct_output.py) checks allocator calibration before each case, warms the output vector, and verifies all wire bytes after each request. The first four inputs are the [standard POST workload](../posts.py). Two additional inputs place a newline or NUL at the end of a title. The arrows show the raw and encoded response body sizes. The first grows from 99 to 100 bytes. The second grows from 999 to 1,004 bytes.

The [heap data](heap.json) reports allocations / resizes per complete request in the call columns. Bytes sum the requested allocation and resize sizes. The final column counts calls from the start of the new writer's send through the end of the decoder call. The probes use baseline code generation to retain allocator symbols.

| Case | Two-pass calls | Single-pass calls | Two-pass bytes | Single-pass bytes | After send begins |
|---|---:|---:|---:|---:|---:|
| Short title | 0 / 0 | 0 / 0 | 0 | 0 | 0 / 0 |
| Escaped Unicode | 1 / 2 | 1 / 2 | 56 | 56 | 0 / 0 |
| 1 KiB ASCII | 0 / 0 | 0 / 0 | 0 | 0 | 0 / 0 |
| Schema error | 0 / 0 | 0 / 0 | 0 | 0 | 0 / 0 |
| 99 → 100 bytes | 1 / 1 | 1 / 1 | 189 | 189 | 0 / 0 |
| 999 → 1,004 bytes | 1 / 1 | 1 / 1 | 2,889 | 2,889 | 0 / 0 |

## CPU time per request

Escaped Unicode and schema errors used less CPU in the paired medians on both cores. For 1 KiB ASCII, all six pairs on CPU 14 favored the new writer, while CPU 6 split evenly. For the two width changes, the paired changes ranged from −0.6% to +1.4%. These results include decoding and routing, so they do not isolate the cost of moving the body.

Each [timing sample](../measure.rt) covers HTTP decoding, routing, Rason validation, response writing, and a comparison against independently constructed HTTP bytes. The measurement excludes socket I/O. Each case runs for at least 50 ms of Linux thread CPU time. Six pairs alternate which version runs first. Absolute values are medians. Changes use the median of the within-pair percentage changes.

### CPU 14

The [first run](cpu.json) uses two optimized O3 binaries.

| Case | Two-pass ns/request | Single-pass ns/request | Paired change | Lower CPU |
|---|---:|---:|---:|---:|
| Short title | 554.05 | 566.10 | +2.2% | 3/6 |
| Escaped Unicode | 772.86 | 759.95 | -1.6% | 3/6 |
| 1 KiB ASCII | 714.22 | 673.41 | -5.6% | 6/6 |
| Schema error | 438.92 | 424.23 | -7.8% | 5/6 |
| 99 → 100 bytes | 649.97 | 656.18 | +0.8% | 3/6 |
| 999 → 1,004 bytes | 848.83 | 834.84 | -0.6% | 4/6 |

### CPU 6

The [replay](replay.json) uses the same binaries. The runner checks their SHA-256 digests before and after timing.

| Case | Two-pass ns/request | Single-pass ns/request | Paired change | Lower CPU |
|---|---:|---:|---:|---:|
| Short title | 569.22 | 558.43 | -0.7% | 4/6 |
| Escaped Unicode | 774.77 | 741.32 | -3.2% | 5/6 |
| 1 KiB ASCII | 660.87 | 662.27 | +0.2% | 3/6 |
| Schema error | 428.15 | 431.12 | -2.4% | 4/6 |
| 99 → 100 bytes | 653.81 | 652.19 | +0.1% | 3/6 |
| 999 → 1,004 bytes | 806.86 | 818.71 | +1.4% | 2/6 |

## HTTP over loopback

The stock server showed higher paired throughput at depth 1 on both CPUs. At depth 32, each policy improved on one CPU and regressed on the other. The new stock server had a lower ten-second median on both CPUs. Host contention varied considerably. For example, the old stock server on CPU 6 ranged from 413,952 to 1,367,136 responses/s within a single sustained trial. A single run per build per CPU gives limited evidence about sustained differences.

Both the [stock 8 KiB connection buffer](private8.json) and the [experimental 16 KiB worker buffer](borrowed16.json) matched poc.28 under the same socket policy on 14,922 inputs each. This check compares status, ordered headers, and body, including 765 successful POSTs and 14,157 expected errors.

The [timed trials](timing.json) use one server worker on CPU 14 or 6 with the Rust client on CPUs 8–13 or 0–5, respectively. Each trial uses 32 persistent connections after a separate 400 ms warmup. A connection sends one request or a batch of 32, waits for all responses, and checks status, framing, and exact body bytes. Timed socket trials use the four standard cases. The two decimal width changes are measured separately in the in-process trials above.

Four short rounds rotate the four builds. Throughput includes the final drain. The columns show independent medians and arrows from old to new. Changes and win counts compare throughput within each round. Batch p99 includes the write and validation of the last response. The ten-second runs reverse build order on the second CPU. Only complete seconds count toward the goal of at least two million responses every second on both CPUs.

94,618,316 checked responses in 72 trials. Host load ranged from 75.8 to 130.2.

### One-second comparisons

| CPU | Depth | Policy | Old req/s | New req/s | Paired change | Faster | CPU ns/request | Batch p99 µs |
|---:|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 1 | stock | 143,759 | 174,205 | +23.4% | 3/4 | 2588 → 2521 | 2,355.4 → 2,054.6 |
| 14 | 1 | wide | 151,526 | 144,468 | -4.9% | 1/4 | 2541 → 2489 | 2,430.5 → 2,521.7 |
| 14 | 32 | stock | 696,976 | 674,242 | -3.3% | 1/4 | 896 → 850 | 4,607.0 → 5,240.9 |
| 14 | 32 | wide | 819,607 | 899,553 | +19.1% | 3/4 | 821 → 763 | 4,380.8 → 3,812.0 |
| 6 | 1 | stock | 198,482 | 199,959 | +0.8% | 2/4 | 2422 → 2390 | 1,754.4 → 1,937.2 |
| 6 | 1 | wide | 204,043 | 205,975 | +4.9% | 2/4 | 2410 → 2319 | 1,892.8 → 1,954.8 |
| 6 | 32 | stock | 736,425 | 762,991 | +7.1% | 4/4 | 859 → 818 | 5,360.9 → 4,124.0 |
| 6 | 32 | wide | 967,888 | 816,559 | -12.3% | 1/4 | 780 → 742 | 3,505.0 → 4,920.2 |

### Ten consecutive seconds at depth 32

| CPU | Build | Minimum/s | Median/s | Maximum/s | Seconds ≥ 2M | CPU ns/request | Batch p99 µs |
|---:|---|---:|---:|---:|---:|---:|---:|
| 6 | stock-old | 413,952 | 687,952 | 1,367,136 | 0/10 | 700 | 5,596.1 |
| 6 | stock-new | 355,072 | 389,792 | 481,408 | 0/10 | 887 | 6,947.6 |
| 6 | wide-old | 382,880 | 429,120 | 500,480 | 0/10 | 834 | 7,657.4 |
| 6 | wide-new | 466,176 | 1,061,360 | 1,216,128 | 0/10 | 705 | 5,122.1 |
| 14 | stock-old | 754,528 | 872,224 | 1,174,080 | 0/10 | 781 | 2,808.2 |
| 14 | stock-new | 589,152 | 861,072 | 1,022,368 | 0/10 | 779 | 4,010.0 |
| 14 | wide-old | 390,976 | 1,029,168 | 1,112,064 | 0/10 | 763 | 5,093.9 |
| 14 | wide-new | 842,496 | 1,108,032 | 1,418,208 | 0/10 | 713 | 3,129.0 |

### Paired server CPU time

For each one-second round, divide server process CPU time by the number of completed requests. Compare the new cost to the old cost on the same core, depth, and buffer policy. This includes socket work. The table shows medians of paired changes. The sustained runs above have only one observation per build on each core and are excluded here.

Server CPU time per request fell in 30 of 32 short pairs. The median change across pairs was -3.8%.

| CPU | Depth | Policy | Paired CPU change | Lower CPU |
|---:|---:|---|---:|---:|
| 14 | 1 | stock | -3.0% | 4/4 |
| 14 | 1 | wide | -1.2% | 3/4 |
| 14 | 32 | stock | -4.6% | 3/4 |
| 14 | 32 | wide | -7.4% | 4/4 |
| 6 | 1 | stock | -1.3% | 4/4 |
| 6 | 1 | wide | -3.9% | 4/4 |
| 6 | 32 | stock | -6.1% | 4/4 |
| 6 | 32 | wide | -3.3% | 4/4 |

## Framework comparison

Akashi had the highest median throughput with both clients. It led three of six rounds with Go and five of six with Rust. Ohkami ranked second by median throughput with both clients. Actix Web recorded the lowest median p99 with Go and Ohkami led that metric with Rust. Trial ranges overlap, and these results apply only to this workload and host.

The [six-server comparison](peers.json) uses the same stock Akashi binary and the same four JSON POSTs. Each server runs on CPU 14 with 32 persistent connections and one outstanding request per connection. The [Go](../load.go) and [Rust](../client/src/main.rs) clients run separately on CPUs 8–13. Each trial starts a new server, warms up for 400 ms and measures for one second. Server order rotates across six rounds. Go runs first in odd rounds and Rust runs first in even rounds.

The first table reports medians, ranges, and the number of rounds each server led on throughput, p99 and p99.9. The second compares each server's p99.9 between load clients within rounds. These are closed-loop results from a shared machine. Client behavior and scheduling affect both throughput and tail latency.

11,465,894 responses across 72 trials at 32 connections. The host load average ranged from 34.2 to 73.5.

| Client | Server | Req/s | Req/s range | p50 µs | p99 µs | p99.9 µs | p99.9 range µs | Leads (rate / p99 / p99.9) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Go | Akashi | 206,813.5 | 64,522–388,117 | 94.1 | 1,910.6 | 3,827.3 | 326–9,586 | 3 / 2 / 0 |
| Go | Ohkami | 199,622.5 | 140,852–313,787 | 121.4 | 1,255.3 | 3,002.7 | 428–6,430 | 2 / 1 / 1 |
| Go | Actix Web | 151,368.5 | 47,861–215,938 | 199.5 | 971.0 | 2,216.6 | 298–8,042 | 1 / 1 / 1 |
| Go | Axum | 138,430.0 | 69,428–240,771 | 179.9 | 1,610.1 | 3,740.9 | 456–8,738 | 0 / 2 / 2 |
| Go | Hono-Bun | 108,271.5 | 55,602–193,243 | 270.5 | 1,085.9 | 2,045.6 | 1,090–5,623 | 0 / 0 / 2 |
| Go | Hono-Node | 67,766.5 | 24,838–104,409 | 342.6 | 2,724.7 | 9,828.3 | 2,744–13,638 | 0 / 0 / 0 |
| Rust | Akashi | 261,784.5 | 130,989–415,540 | 102.4 | 659.7 | 1,542.1 | 156–4,457 | 5 / 1 / 2 |
| Rust | Ohkami | 226,526.0 | 142,476–346,483 | 123.5 | 484.8 | 1,393.1 | 142–4,663 | 1 / 4 / 2 |
| Rust | Axum | 173,097.5 | 124,864–237,532 | 178.6 | 709.4 | 1,492.7 | 208–2,629 | 0 / 0 / 1 |
| Rust | Actix Web | 139,556.5 | 96,463–213,846 | 228.2 | 1,136.0 | 1,788.5 | 237–4,284 | 0 / 1 / 1 |
| Rust | Hono-Bun | 108,121.0 | 58,642–191,354 | 263.6 | 993.5 | 1,741.7 | 1,079–2,916 | 0 / 0 / 0 |
| Rust | Hono-Node | 52,650.5 | 25,798–106,213 | 452.4 | 3,750.6 | 12,234.0 | 2,608–19,571 | 0 / 0 / 0 |

| Server | Go p99.9 µs | Rust p99.9 µs | Median paired change | Lower with Rust |
|---|---:|---:|---:|---:|
| Akashi | 3,827.29 | 1,542.11 | -63.2% | 6/6 |
| Hono-Node | 9,828.26 | 12,233.97 | +33.2% | 2/6 |
| Hono-Bun | 2,045.61 | 1,741.66 | -15.1% | 6/6 |
| Axum | 3,740.87 | 1,492.68 | -62.1% | 5/6 |
| Ohkami | 3,002.68 | 1,393.07 | -58.7% | 5/6 |
| Actix Web | 2,216.60 | 1,788.49 | -33.6% | 5/6 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux x86-64, GDB, taskset, and the poc.28 Git tag. Run from the repository root. The temporary worktree shares the sibling Rattle and Rason checkouts. Adjust the [CPU groups](../read-budget/README.md#reproduce) for your host and choose two distinct CPUs for the in-process measurements.

```sh
set -eu
out=$(mktemp -d)
old=$(mktemp -d ../akashi-before.XXXXXX)
git worktree add --detach "$old" v0.1.0-poc.28
(cd "$old" && python3 -B bench/read_budget_build.py --out "$out/old")
git worktree remove "$old"
python3 -B bench/read_budget_build.py --out "$out/new"
for build in private8 borrowed16; do
    python3 -B bench/depth.py "$out/new/$build/rason_server" \
        --baseline "$out/old/$build/rason_server" --out "$out/$build.json"
done
python3 -B bench/direct_output.py --backfill --cpu 14 --bin "$out/cpu" --out "$out/cpu.json"
python3 -B bench/direct_output.py --backfill --bin "$out/heap" --out "$out/heap.json"
python3 -B bench/direct_output.py --replay "$out/cpu.json" --cpu 6 --bin "$out/cpu" --out "$out/replay.json"
make read-budget ARGS="--response-baseline $out/old --bin $out/new --out $out/timing.json"
make cross ARGS="--cpu 14 --clients-cpu 8-13 --candidate $out/new/private8/rason_server --clients 32 --rounds 6 --warm-ms 400 --measure-ms 1000 --out $out/peers.json"
python3 -B bench/direct_report.py --backfill "$out"
```
