# Single-pass validation with the optional Rason adapter

The [standalone server](../../examples/rason/src/main.rt) handles a POST body with one required string. Compared with Akashi's native CLI, it retired 30.9% fewer user instructions per request with both load clients on the standard mixed workload. On five types of rejected input it retired 52.9% fewer than the [poc.14 server](../depth/README.md) that retried validation. These percentages have different baselines.

In the [six-server comparison](#six-server-comparison), Akashi with Rason led on median throughput with both clients, winning five of six rounds with each. Axum had the lowest median p99 and p99.9 with Go. Ohkami led on both latency metrics with Rust. The throughput ranges overlap, and the host load average varied from 55.7 to 107.8. The ranking applies to this run and workload.

## Behavior and limits

The [adapter](../../adapters/rason/src/lib.rt) decodes the declared field and validates all skipped values. It retains the first field error while finishing the document. A syntax or nesting error anywhere takes priority. In particular, a boolean title followed by a broken array returns the native syntax error. A boolean title followed by a duplicate title in a valid document returns the type error. The handler only receives a valid string. Unescaped text borrows from the input. Escapes use owned storage until the handler returns.

The [pinned dependency](../../MODULE.bazel) includes a [small patch](../../adapters/rason/direct.patch) that sets a per-request depth budget and exposes two non-consuming prefix tests. The prefix tests select a decoder. Every value still requires a successful read or skip. The built-in CLI uses Akashi's own decoder and does not link Rason.

The server matched the native CLI on all [14,922 HTTP requests](parity.json) in the [poc.14 corpus](../depth/README.md#compatibility-over-http). The checks compare status, ordered headers and body. We also [test](../../adapters/rason/src/tests.rt) a second schema with a different field name, a one-to-two scalar length constraint and matching OpenAPI output. This evidence covers the tested schemas and inputs. It does not prove parser equivalence.

## Paired HTTP measurements

Each comparison uses 12 pairs per client at 256 connections. Each server runs on CPU 5. The Go and Rust load clients use CPUs 8–13. These are separate cores on this host. The host is shared and these CPUs are not reserved. The [server cost protocol](../costs/README.md) uses a fresh process, a separate 300 ms warmup and a 1 s measured run. The clients check every response. The tables show medians and the median of the within-round changes. A paired change can have a different sign from the change between the column medians. These comparisons include build and linkage differences between executables.

### Mixed requests against native Akashi

[Raw measurements](mixed.json) use the standard short, escaped and 1 KiB titles plus the invalid boolean. The baseline is the native CLI from this revision. Akashi in the candidate column is the standalone Rason example. The candidate retired fewer instructions in all 24 pairs. Median paired throughput rose with both clients. The p99 increased with both, and p99.9 changed in opposite directions.

6,698,650 responses in 48 trials. Host load ranged from 20.5 to 30.7.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 4,860.69 | 4,163.12 | -6.0% | 9/12 |
| User instructions/req | 13,748.10 | 9,492.70 | -30.9% | 12/12 |
| User cycles/req | 5,642.60 | 3,940.12 | -23.2% | 11/12 |
| Requests/s | 127,534.50 | 146,122.50 | +1.9% | 8/12 |
| p99 µs | 4,893.52 | 3,489.21 | +1.9% | 6/12 |
| p99.9 µs | 7,356.23 | 5,653.94 | -7.1% | 6/12 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 4,275.48 | 4,218.94 | -7.0% | 7/12 |
| User instructions/req | 13,744.16 | 9,493.15 | -30.9% | 12/12 |
| User cycles/req | 4,955.24 | 3,988.02 | -23.1% | 12/12 |
| Requests/s | 143,572.00 | 145,994.00 | +5.7% | 7/12 |
| p99 µs | 3,081.42 | 3,033.93 | +5.2% | 5/12 |
| p99.9 µs | 4,723.43 | 4,822.78 | +12.4% | 5/12 |

### Rejected requests against the previous adapter

[Raw measurements](rejected.json) compare the same new server with the exact executable from the [poc.14 decoder run](../depth/decoders.json). The [five cases](../costs.py) rotate a boolean, a missing title, an escaped duplicate key, a type error followed by a malformed array and a null title followed by 64 unused metadata records. Each returns 400. The previous adapter invokes the native decoder after a failed record decode. The new adapter finishes validation without restarting. The improvements here describe this mix, including the longer metadata case.

4,432,708 responses in 48 trials. Host load ranged from 30.7 to 57.3.
All five POST cases return HTTP 400.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 6,277.24 | 5,380.74 | -14.0% | 12/12 |
| User instructions/req | 23,889.67 | 11,257.67 | -52.9% | 12/12 |
| User cycles/req | 9,475.21 | 5,228.21 | -44.5% | 12/12 |
| Requests/s | 87,699.00 | 95,261.50 | +14.6% | 11/12 |
| p99 µs | 12,617.41 | 11,705.71 | -15.7% | 9/12 |
| p99.9 µs | 22,232.22 | 22,715.42 | -10.0% | 8/12 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 5,987.81 | 5,432.28 | -12.3% | 8/12 |
| User instructions/req | 23,870.27 | 11,244.66 | -52.9% | 12/12 |
| User cycles/req | 8,713.46 | 5,185.67 | -42.4% | 12/12 |
| Requests/s | 108,505.00 | 106,656.00 | +7.8% | 7/12 |
| p99 µs | 4,998.06 | 5,457.25 | +3.4% | 5/12 |
| p99.9 µs | 6,961.50 | 8,546.40 | -1.1% | 6/12 |

## Tail latency and scheduling

The [separate Go traces](tail.json) align the client intervals with Linux scheduler switches on the single server worker. The [analysis](../tail.py) computes p99.9 within each trial and includes ties at the cutoff. For each selected request, it clips every overlapping interval when the worker was off CPU to the request's start and end. The off-CPU column divides the sum of these overlaps by total selected request time. The last column counts requests where the worker was off CPU for at least half the interval.

| Trial | Requests | p99.9 µs | At or above p99.9 | Off CPU | At least half off CPU |
|---:|---:|---:|---:|---:|---:|
| 1 | 122,509 | 26,163.5 | 123 | 37.7% | 0 |
| 2 | 133,297 | 24,101.6 | 134 | 34.6% | 0 |
| 3 | 105,794 | 20,817.4 | 106 | 40.8% | 20 |
| 4 | 120,960 | 19,662.6 | 121 | 34.0% | 5 |
| 5 | 117,673 | 22,923.6 | 118 | 38.3% | 0 |
| 6 | 127,856 | 16,664.5 | 128 | 35.3% | 2 |

Across 728,089 requests, 730 met their trial's p99.9 cutoff. The worker was off CPU for 36.8% of their combined duration. Explicit preemption accounted for 6.1% of the combined duration. Only 27 requests had at least half their time overlap an off-CPU interval. Several requests can overlap one switch. The worker may have been serving other sockets while on CPU, and these traces do not measure client scheduling. The remaining time cannot be attributed to JSON decoding from these measurements.

## Six-server comparison

The [raw measurements](servers.json) use the [two-client protocol](../cross/README.md#six-frameworks) with 256 persistent connections. In the table, Akashi runs the optional Rason example. An initial attempt stopped when a connection completed no measured requests. That incomplete set was discarded. We restarted the full rotation and kept the requirement that every connection complete a request. All latency samples in completed trials are included.

8,947,305 responses across 72 trials at 256 connections. The host load average ranged from 55.7 to 107.8.

| Client | Server | Req/s | Req/s range | p50 µs | p99 µs | p99.9 µs | p99.9 range µs | Leads (rate / p99 / p99.9) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Go | Akashi | 82,599.0 | 50,364–119,048 | 2,270.1 | 17,754.1 | 28,903.4 | 17,466–37,478 | 5 / 0 / 0 |
| Go | Ohkami | 80,036.0 | 42,340–107,864 | 2,581.9 | 15,552.3 | 28,921.9 | 22,081–40,565 | 1 / 1 / 0 |
| Go | Axum | 64,936.2 | 30,750–81,642 | 3,633.6 | 10,902.9 | 19,132.7 | 10,083–31,516 | 0 / 4 / 2 |
| Go | Actix Web | 62,716.8 | 35,090–80,550 | 3,504.9 | 16,888.5 | 26,954.1 | 17,071–33,366 | 0 / 0 / 2 |
| Go | Hono-Bun | 43,271.8 | 25,727–61,482 | 4,971.5 | 18,519.2 | 27,238.7 | 14,658–34,870 | 0 / 1 / 2 |
| Go | Hono-Node | 26,072.2 | 17,383–38,866 | 8,001.1 | 33,128.7 | 50,411.6 | 25,434–77,012 | 0 / 0 / 0 |
| Rust | Akashi | 99,555.0 | 77,294–136,294 | 2,312.4 | 7,396.1 | 11,264.5 | 4,855–12,856 | 5 / 3 / 3 |
| Rust | Ohkami | 92,868.8 | 62,184–103,702 | 2,490.3 | 6,940.0 | 10,201.6 | 9,793–17,637 | 0 / 2 / 1 |
| Rust | Actix Web | 59,684.2 | 42,334–103,214 | 3,553.3 | 12,001.5 | 16,612.0 | 4,355–33,979 | 0 / 0 / 1 |
| Rust | Axum | 58,413.2 | 36,045–89,942 | 3,899.5 | 11,177.7 | 16,547.7 | 5,982–22,512 | 1 / 1 / 1 |
| Rust | Hono-Bun | 47,493.0 | 35,475–68,550 | 4,747.2 | 13,592.5 | 22,717.5 | 8,010–45,491 | 0 / 0 / 0 |
| Rust | Hono-Node | 30,235.0 | 22,292–39,692 | 7,639.7 | 20,265.5 | 33,708.1 | 21,834–79,150 | 0 / 0 / 0 |

| Server | Go p99.9 µs | Rust p99.9 µs | Median paired change | Lower with Rust |
|---|---:|---:|---:|---:|
| Akashi | 28,903.38 | 11,264.48 | -61.5% | 6/6 |
| Hono-Node | 50,411.62 | 33,708.10 | -26.4% | 4/6 |
| Hono-Bun | 27,238.69 | 22,717.47 | +7.6% | 2/6 |
| Axum | 19,132.69 | 16,547.72 | -33.1% | 5/6 |
| Ohkami | 28,921.88 | 10,201.63 | -59.0% | 6/6 |
| Actix Web | 26,954.10 | 16,611.96 | -40.2% | 4/6 |

## Reproduce

Use the [Akashi test prerequisites](../../README.md#tests), Linux perf with access to user counters and switch events, and the CPU IDs above. The old probe requires a local Git checkout of Rason. Its build path can change the executable digest. The checked-in results record the actual binaries used.

```sh
make rason-check
out=$(mktemp -d)
server=bazel-bin/examples/rason/rason_server
python3 -B bench/depth.py "$server" --out "$out/parity.json"
make costs ARGS="--baseline bazel-bin/cli/akashi_cli --candidate $server --out $out/mixed.json"

git clone https://github.com/relationalproof/rason.git "$out/rason"
git worktree add --detach ../akashi-poc14 v0.1.0-poc.14
make -C ../akashi-poc14 rason ARGS="--checkout $out/rason --revision 93c85bd --server-out $out/old --out $out/old.json"
make costs ARGS="--baseline $out/old --candidate $server --rejected --out $out/rejected.json"
make tail ARGS="--binary $server --clients 256 --threshold-us 5000 --out $out/tail.json"
make cross ARGS="--candidate $server --out $out/servers.json"
python3 -B bench/cost_report.py "$out/mixed.json"
python3 -B bench/cost_report.py "$out/rejected.json"
python3 -B bench/cross_report.py "$out/servers.json"
```
