# Rason direct decoding with a 64-container limit

With the same 64-container limit as Akashi, the direct decoder reduced median paired CPU time per in-process request by 46.2% for a 1 KiB title and 66.2% for a short title with 32 metadata records. A boolean title cost 12.1% more. Over HTTP, the server retired 28.8% fewer user instructions per request with each client. The clients disagreed on the direction of the throughput change.

The experimental server ranked first by median throughput among the six servers with both clients. It led two of six Go rounds and five of six Rust rounds. Actix Web had the lowest median p99 and p99.9 with Go. Akashi had the lowest with Rust. The wide ranges and changing host load limit how well this ranking predicts performance on another machine.

## What changed

The [first experiment](../rason/README.md) found that the Rason record decoder accepted documents deeper than Akashi allows. The new [entry point](direct.patch) accepts a per-request depth limit. It passes the smaller of that limit and Rason's global cap of 127 to the existing decoder. Opening an array or object spends one level even in skipped metadata. Scalars consume no levels. Siblings share the same remaining budget.

The [experimental POST handler](../rason.rt) sets the limit to 64. It borrows unescaped text, decodes escapes into owned storage, validates skipped fields and rejects duplicate title keys after unescaping. On a successful record it can produce the response without building a full JSON tree or scanning the document twice. On failure it calls Akashi's typed handler to preserve detailed validation errors. The public CLI keeps its native handler.

The [builder](../rason.py) copies [Rason 93c85bd](https://github.com/relationalproof/rason/tree/93c85bdb6801a0bb4bedeec4702e3f96acafa4e6) from Git into a temporary Bazel target and applies the patch only to a recognized source file. A revision that already provides the API needs no patch. The timing file records the base revision, patch digest, maximum depth and executable digest. All experiments below use the same candidate executable.

## Compatibility over HTTP

All [14,922 comparisons](parity.json) matched the native Akashi CLI on status, ordered headers and body bytes. The servers returned 765 successful responses and 14,157 errors. The [test](../depth.py) uses one persistent connection per server. It includes the following cases.

- 60 combinations of arrays, objects or mixed containers, with the skipped field before or after the title. Both handlers accept depth 64 and return 400 at depths 65, 66, 127, 128 and 1,024.
- Duplicate keys, escaped field names, surrogate pairs, malformed UTF-8, trailing data, numeric extremes, empty input and a 65,536-byte document.
- Two valid seeds, each single-byte deletion and all 255 alternate byte values at each position.

The adapter also checks the decoder's own depth errors before starting the server. This covers a specific title schema. General equivalence between Rason and Akashi remains unproven.

## CPU time in one process

The [12 paired rounds](decoders.json) use the [original CPU protocol](../rason/README.md#direct-decoding-on-the-same-route). Each mode processes the full HTTP POST and checks the serialized response. The native route, bounded direct route and bounded route with Akashi syntax validation run in all six orders twice. Each sample uses at least 50 ms of thread CPU time. Columns show median nanoseconds per request and the median of within-round percentage changes from native. Negative values indicate less CPU time.

| Adapter and input | Akashi ns | Adapter ns | Median paired change | Faster pairs |
|---|---:|---:|---:|---:|
| direct, 23 bytes | 719.92 | 629.02 | -12.9% | 11/12 |
| direct, 49 bytes | 995.94 | 799.42 | -21.6% | 12/12 |
| direct, 1,037 bytes | 1,304.21 | 702.15 | -46.2% | 12/12 |
| direct, 15 bytes | 485.53 | 566.72 | +12.1% | 0/12 |
| direct, 923 bytes | 5,146.92 | 1,722.06 | -66.2% | 12/12 |
| guarded, 23 bytes | 719.92 | 685.67 | -5.6% | 10/12 |
| guarded, 49 bytes | 995.94 | 919.81 | -6.4% | 12/12 |
| guarded, 1,037 bytes | 1,304.21 | 1,433.25 | +9.3% | 2/12 |
| guarded, 15 bytes | 485.53 | 613.02 | +24.1% | 0/12 |
| guarded, 923 bytes | 5,146.92 | 3,680.93 | -28.3% | 12/12 |

Both larger successful inputs improved in all 12 direct pairs. The boolean error paid for the failed decode and the native error path in all 12. With an extra syntax pass the 1 KiB case used 9.3% more CPU time than native in this run.

## Paired server costs

[Raw trials](costs.json) compare the public Akashi CLI (baseline) with the bounded direct server (Akashi) at 256 connections. Both use the four [standard POST requests](../posts.py), including the 400 case. The additional metadata case appears only in the in-process timings. The [counter protocol](../costs/README.md) uses a 300 ms warmup and 1 s of measurement. Server CPU and user instructions are normalized by completed requests. The server binaries differ in how they link the route and library. These measurements include those differences.

The candidate retired fewer instructions and cycles in every pair. The median paired throughput change was +11.0% with Go and −2.7% with Rust. CPU time per request fell 7.0% and 0.7% respectively. Shared-host scheduling varied across trials. Each percentage comes from the median of the twelve paired changes, so the sign can differ from the change between the two column medians.

4,402,570 responses in 48 trials. Host load ranged from 81.7 to 137.5.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 5,904.07 | 5,475.60 | -7.0% | 11/12 |
| User instructions/req | 13,778.07 | 9,818.08 | -28.8% | 12/12 |
| User cycles/req | 6,552.30 | 5,039.24 | -22.0% | 12/12 |
| Requests/s | 77,786.50 | 73,160.50 | +11.0% | 8/12 |
| p99 µs | 17,283.03 | 18,702.38 | -9.7% | 6/12 |
| p99.9 µs | 26,860.51 | 28,586.06 | -26.4% | 7/12 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 5,351.96 | 5,052.45 | -0.7% | 8/12 |
| User instructions/req | 13,753.87 | 9,793.63 | -28.8% | 12/12 |
| User cycles/req | 6,138.68 | 4,671.91 | -19.4% | 12/12 |
| Requests/s | 110,880.50 | 114,032.50 | -2.7% | 5/12 |
| p99 µs | 5,947.37 | 6,485.30 | +13.4% | 4/12 |
| p99.9 µs | 9,602.49 | 10,678.81 | +2.6% | 5/12 |

## Six servers at 256 connections

[Raw trials](servers.json) follow the [two-client protocol](../cross/README.md#six-frameworks). Each server uses CPU 5 and both clients use CPUs 8–13. Six rotations balance server order. Client order alternates by round. Each trial starts a fresh server, warms up for 1 s and measures for 2 s. Akashi denotes the experimental direct handler. The tables show medians, ranges and the number of rounds led on throughput, p99 and p99.9. These rankings describe this shared host and workload.

An earlier 300 ms warmup and 1 s measurement attempt stopped on an idle Hono-Node connection with the Rust client. We discarded the incomplete run and restarted the full comparison with the standard durations. Every connection had to complete a measured request.

9,126,783 responses across 72 trials at 256 connections. The host load average ranged from 36.5 to 79.7.

| Client | Server | Req/s | Req/s range | p50 µs | p99 µs | p99.9 µs | p99.9 range µs | Leads (rate / p99 / p99.9) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Go | Akashi | 83,397.8 | 31,911–148,138 | 2,350.7 | 19,305.4 | 32,435.1 | 3,842–111,066 | 2 / 2 / 2 |
| Go | Actix Web | 69,458.2 | 39,229–111,091 | 3,306.7 | 14,026.0 | 20,733.1 | 3,830–85,449 | 3 / 2 / 3 |
| Go | Ohkami | 48,158.8 | 30,650–150,527 | 3,601.9 | 24,078.5 | 41,881.2 | 3,925–70,299 | 1 / 1 / 0 |
| Go | Hono-Bun | 44,318.5 | 31,570–93,029 | 4,505.5 | 24,818.1 | 34,518.7 | 6,782–51,593 | 0 / 1 / 1 |
| Go | Axum | 38,039.5 | 13,262–98,773 | 4,451.7 | 28,638.5 | 43,438.4 | 4,627–106,227 | 0 / 0 / 0 |
| Go | Hono-Node | 29,365.2 | 10,456–54,704 | 7,462.7 | 30,744.3 | 48,006.9 | 9,560–265,767 | 0 / 0 / 0 |
| Rust | Akashi | 96,927.2 | 43,954–180,634 | 2,142.6 | 9,877.1 | 15,958.2 | 2,474–38,460 | 5 / 3 / 4 |
| Rust | Actix Web | 68,888.2 | 49,826–99,909 | 3,446.8 | 12,864.8 | 28,073.8 | 5,300–125,759 | 1 / 3 / 2 |
| Rust | Ohkami | 66,290.5 | 44,358–147,616 | 2,974.1 | 18,345.1 | 29,015.1 | 3,121–39,193 | 0 / 0 / 0 |
| Rust | Axum | 58,005.0 | 32,796–112,010 | 3,926.2 | 17,037.4 | 41,151.6 | 4,113–149,050 | 0 / 0 / 0 |
| Rust | Hono-Bun | 43,428.8 | 20,274–92,006 | 4,695.5 | 27,241.4 | 47,878.3 | 6,155–76,523 | 0 / 0 / 0 |
| Rust | Hono-Node | 23,946.5 | 15,287–48,362 | 7,927.9 | 44,144.0 | 78,261.0 | 10,220–170,550 | 0 / 0 / 0 |

| Server | Go p99.9 µs | Rust p99.9 µs | Median paired change | Lower with Rust |
|---|---:|---:|---:|---:|
| Akashi | 32,435.14 | 15,958.21 | -48.6% | 5/6 |
| Hono-Node | 48,006.92 | 78,261.03 | +6.4% | 2/6 |
| Hono-Bun | 34,518.68 | 47,878.32 | +50.1% | 3/6 |
| Axum | 43,438.36 | 41,151.56 | -6.1% | 4/6 |
| Ohkami | 41,881.22 | 29,015.11 | -40.0% | 6/6 |
| Actix Web | 20,733.06 | 28,073.83 | +20.4% | 2/6 |

## Reproduce

Use the [build and test prerequisites](../../README.md#tests) and Linux perf with access to user counters. The commands assume a Linux host with the CPU IDs above. The server output path must be new.

```sh
git clone https://github.com/relationalproof/rason.git ../rason
make build
out=$(mktemp -d)
make rason ARGS="--checkout ../rason --revision 93c85bdb6801a0bb4bedeec4702e3f96acafa4e6 --server-out $out/server --out $out/decoders.json"
python3 -B bench/depth.py "$out/server" --out "$out/parity.json"
make costs ARGS="--baseline bazel-bin/cli/akashi_cli --candidate $out/server --out $out/costs.json"
make cross ARGS="--candidate $out/server --out $out/servers.json"
python3 -B bench/rason.py --report "$out/decoders.json"
python3 -B bench/cost_report.py "$out/costs.json"
python3 -B bench/cross_report.py "$out/servers.json"
```
