# Does the load client change the framework ranking?

**Akashi led throughput in 16 of 18 single-request rounds.** It won all six with Tokio and all six with epoll. With blocking sockets it won four of six, but Ohkami had the higher six-trial median, 93,036 vs. 81,476 POSTs/s. Akashi recorded the lowest single-request p99 in seven of the 18 rounds. Ohkami had the lowest median single-request p99 with each client.

With **95% of POSTs in batches of eight**, Akashi led throughput in 15 of 15 rounds among the five servers that completed the batch probes. It had the lowest p99 for the remaining singles in 11 rounds. Ohkami is absent from this comparison because it did not complete the eight-request preflight.

The chart uses each server’s default settings. [Enabling TCP_NODELAY](#tcp_nodelay-follow-up) raised Axum’s mixed throughput by a factor of 12.8 to 19.0 in a separate check.

![Median POST throughput for three load clients, comparing single writes with 95 percent batched traffic](comparison.svg)

43,325,856 validated POSTs in 219 measured trials. One-minute host load at trial start ranged from 44.9 to 138.8. The smallest mixed comparison sample had 512 singles and the smallest batch sample had 1,216 batches.

## Why compare clients?

The [receive study](../receive/README.md) found long intervals when all six Tokio client workers were off CPU. This experiment changes the way the load client waits on sockets, keeps the server implementations fixed and times each complete exchange without receive probes. The results support keeping Tokio as the default client with two additional I/O paths available for cross-checks.

- **Tokio** runs a task for each connection on a six-thread runtime.
- **Blocking** uses one fixed OS thread per persistent connection. All 32 threads share the same six logical CPUs.
- **epoll** uses six threads with a level-triggered epoll loop per thread. Each owns five or six nonblocking sockets, assigned round-robin. Partial writes resume at the saved offset, with the original start time.

All three modes are part of [one Rust binary](../client/src/pipeline.rs). They share request generation, [cycle construction](../client/src/pipeline/mixed.rs), the incremental HTTP/1.1 response decoder, status and exact body checks, and percentile calculations. The [native modes](../client/src/pipeline/native.rs) start without a Tokio runtime. All sockets use TCP_NODELAY on the client side.

## Traffic and compatibility

Each fresh server listens on loopback, passes JSON route checks and handles a 300 ms warmup on separate connections. For measurement the client opens 32 new connections, prepares the requests and releases the sockets together. Every request is a 1,152-byte POST with a 1 KiB ASCII title. Eight distinct titles expose response reordering. The test exercises one successful JSON route. Each server keeps its own response headers and default socket settings in the main comparison.

Each socket waits for complete validated replies before its next write. The all-single test sends one POST per exchange. In the mixed test a cycle has eight single writes and 19 writes of eight POSTs. That puts 152 of 160 requests in batches. The starting phase varies by socket. Every connection finishes the current cycle, including the part after the deadline. Throughput counts validated POSTs divided by actual elapsed time through the last completion. This is a closed-loop benchmark and excludes time to assemble a batch.

The [runner](../drivers.py) checks one and eight POSTs per write on three new connections with different starting titles. All three probes must finish in order before the server enters the respective rotation. In this configuration Ohkami 0.24.10 returned the first response and then reset the connection in all three eight-POST probes. It participates in the all-single comparison only.

| Server | One POST | Eight POSTs |
|---|---:|---:|
| Akashi | 3/3 | 3/3 |
| Hono-Node | 3/3 | 3/3 |
| Hono-Bun | 3/3 | 3/3 |
| Axum | 3/3 | 3/3 |
| Ohkami | 3/3 | 0/3 |
| Actix Web | 3/3 | 3/3 |

## Calibrating on Akashi

The 36 calibration trials use the public Akashi worker with the Rason adapter, 95% batched traffic and two seconds of measured work per trial. At each placement we run all six permutations of the clients. The other placement reverses the order. Each entry below is the median of six trials. Latencies are in **ms**, from the start of the write through validation of the last response in that exchange.

| CPU | Client | POSTs/s | Server ns/req | Client ns/req | Single p99 | Single p99.9 | Batch p99.9 |
|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | Tokio | 288,947 | 1,282 | 1,168 | 2.323 | 3.939 | 5.355 |
| 14 | Blocking | 218,159 | 1,347 | 1,566 | 3.570 | 6.768 | 9.743 |
| 14 | epoll | 253,916 | 1,346 | 1,269 | 3.327 | 5.515 | 6.799 |
| 6 | Tokio | 478,634 | 1,218 | 992 | 1.564 | 2.748 | 3.285 |
| 6 | Blocking | 457,630 | 1,214 | 1,226 | 1.638 | 4.216 | 5.104 |
| 6 | epoll | 518,171 | 1,195 | 1,107 | 1.253 | 3.212 | 3.747 |

These changes are medians of ratios paired by CPU and round, relative to Tokio. Neither native client consistently reduced the tail. Blocking had higher single p99.9 in every pair. On CPU 6, epoll had a higher standalone throughput median than Tokio but a slightly lower median paired ratio. Reporting both helps distinguish a typical measurement from the outcome of a matched comparison.

| CPU | Client vs. Tokio | POSTs/s | Client CPU/req | Single p99.9 | Lower single p99.9 |
|---:|---|---:|---:|---:|---:|
| 14 | Blocking | -25.3% | +34.1% | +80.5% | 0/6 |
| 14 | epoll | -9.1% | +5.8% | +16.8% | 2/6 |
| 6 | Blocking | -10.1% | +22.3% | +51.1% | 0/6 |
| 6 | epoll | -0.2% | +9.9% | +38.4% | 2/6 |

## Framework results

The [timing records](trials.json) include one second of measured traffic plus drain per comparison trial. The six servers rotate through every position once per client for single writes. The five eligible servers do the same for mixed writes. One placement runs at a time, alternating server CPU 14 with clients on CPUs 8–13 and server CPU 6 with clients on CPUs 0–5. All threads in a server process share its one logical CPU. These CPUs are shared with other host processes. Client order varies by round.

Each row gives medians of individual trial metrics. Wins count a strict first place within a round on the same CPU, client and mix. A tie gives no win. Latency is in **ms**. We show p99 for the cross-framework comparison because the smallest samples have limited tail resolution. Some batches on slower servers take a substantial fraction of the measurement window.

Server CPU cost uses the Linux process clock across all server threads around the measured client. Client CPU cost uses the change in child resource usage for that client process. CPU includes setup, teardown and client-side sample processing within each counter interval. The throughput timer covers the workload and drain only.

### Single requests only

| Client | Server | POSTs/s | Most POSTs/s | Server ns/req | Client ns/req | Single p99 | Lowest single p99 | Batch p99 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Tokio | Akashi | 178,555 | 6/6 | 2,586 | 2,730 | 2.100 | 3/6 | — |
| Tokio | Ohkami | 121,323 | 0/6 | 4,068 | 3,917 | 1.900 | 1/6 | — |
| Tokio | Axum | 93,768 | 0/6 | 5,566 | 4,923 | 2.212 | 1/6 | — |
| Tokio | Actix Web | 85,645 | 0/6 | 6,628 | 5,243 | 2.267 | 1/6 | — |
| Tokio | Hono-Bun | 63,052 | 0/6 | 10,631 | 5,759 | 2.683 | 0/6 | — |
| Tokio | Hono-Node | 18,532 | 0/6 | 43,315 | 7,672 | 12.930 | 0/6 | — |
| Blocking | Ohkami | 93,036 | 2/6 | 4,365 | 5,527 | 3.179 | 4/6 | — |
| Blocking | Akashi | 81,476 | 4/6 | 3,053 | 5,442 | 5.547 | 0/6 | — |
| Blocking | Actix Web | 57,333 | 0/6 | 7,129 | 6,749 | 5.176 | 1/6 | — |
| Blocking | Axum | 48,307 | 0/6 | 6,642 | 6,207 | 6.017 | 1/6 | — |
| Blocking | Hono-Bun | 36,581 | 0/6 | 11,990 | 7,246 | 6.303 | 0/6 | — |
| Blocking | Hono-Node | 13,549 | 0/6 | 48,973 | 11,231 | 15.162 | 0/6 | — |
| epoll | Akashi | 139,218 | 6/6 | 2,613 | 3,159 | 2.747 | 4/6 | — |
| epoll | Ohkami | 125,054 | 0/6 | 4,098 | 4,041 | 2.273 | 2/6 | — |
| epoll | Axum | 83,947 | 0/6 | 5,865 | 5,216 | 2.811 | 0/6 | — |
| epoll | Actix Web | 68,218 | 0/6 | 6,845 | 5,351 | 3.795 | 0/6 | — |
| epoll | Hono-Bun | 50,079 | 0/6 | 11,209 | 6,144 | 3.753 | 0/6 | — |
| epoll | Hono-Node | 18,883 | 0/6 | 43,957 | 8,789 | 12.676 | 0/6 | — |

### 95% of requests in batches of eight

| Client | Server | POSTs/s | Most POSTs/s | Server ns/req | Client ns/req | Single p99 | Lowest single p99 | Batch p99 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Tokio | Akashi | 388,372 | 5/5 | 1,309 | 1,185 | 2.123 | 5/5 | 2.750 |
| Tokio | Actix Web | 146,217 | 0/5 | 4,628 | 1,404 | 4.365 | 0/5 | 4.400 |
| Tokio | Hono-Bun | 65,858 | 0/5 | 10,080 | 4,368 | 6.758 | 0/5 | 6.865 |
| Tokio | Hono-Node | 26,991 | 0/5 | 29,651 | 5,204 | 46.331 | 0/5 | 48.093 |
| Tokio | Axum | 6,420 | 0/5 | 5,556 | 3,525 | 2.595 | 0/5 | 44.478 |
| Blocking | Akashi | 277,557 | 5/5 | 1,387 | 1,616 | 3.976 | 3/5 | 5.144 |
| Blocking | Actix Web | 111,352 | 0/5 | 4,863 | 2,208 | 6.380 | 0/5 | 6.486 |
| Blocking | Hono-Bun | 49,073 | 0/5 | 11,050 | 5,547 | 11.598 | 0/5 | 11.801 |
| Blocking | Hono-Node | 17,872 | 0/5 | 39,011 | 6,879 | 56.943 | 0/5 | 68.042 |
| Blocking | Axum | 6,410 | 0/5 | 6,365 | 4,334 | 3.241 | 2/5 | 45.059 |
| epoll | Akashi | 354,528 | 5/5 | 1,339 | 1,313 | 2.637 | 3/5 | 3.301 |
| epoll | Actix Web | 115,215 | 0/5 | 4,809 | 1,827 | 6.051 | 0/5 | 6.133 |
| epoll | Hono-Bun | 51,834 | 0/5 | 10,745 | 4,899 | 12.528 | 0/5 | 10.117 |
| epoll | Hono-Node | 21,512 | 0/5 | 36,507 | 6,293 | 49.447 | 0/5 | 54.148 |
| epoll | Axum | 6,434 | 0/5 | 5,991 | 3,709 | 2.867 | 2/5 | 44.812 |

### Matched throughput ratios

Each cell is the median of Akashi POSTs/s divided by the reference server's POSTs/s within each round. Parentheses count how often Akashi was faster than that reference. A ratio greater than one favors Akashi. The ratio of two separate medians can give a different result.

| Batched | Reference | Tokio | Blocking | epoll |
|---:|---|---:|---:|---:|
| 0% | Hono-Node | 9.70× (6/6) | 8.33× (6/6) | 9.59× (6/6) |
| 0% | Hono-Bun | 3.03× (6/6) | 2.38× (6/6) | 3.36× (6/6) |
| 0% | Axum | 2.03× (6/6) | 1.49× (5/6) | 2.16× (6/6) |
| 0% | Ohkami | 1.47× (6/6) | 1.08× (4/6) | 1.50× (6/6) |
| 0% | Actix Web | 2.09× (6/6) | 1.43× (5/6) | 2.34× (6/6) |
| 95% | Hono-Node | 14.85× (5/5) | 13.42× (5/5) | 16.48× (5/5) |
| 95% | Hono-Bun | 6.73× (5/5) | 5.55× (5/5) | 6.26× (5/5) |
| 95% | Axum | 60.47× (5/5) | 43.15× (5/5) | 54.95× (5/5) |
| 95% | Actix Web | 2.74× (5/5) | 2.49× (5/5) | 3.04× (5/5) |

### Results by CPU placement

| Batched | Server CPU | Client | Rounds | Median Akashi POSTs/s | Most POSTs/s | Lowest single p99 |
|---:|---:|---|---:|---:|---:|---:|
| 0% | 14 | Tokio | 3 | 183,529 | 3 | 1 |
| 0% | 14 | Blocking | 3 | 113,656 | 2 | 0 |
| 0% | 14 | epoll | 3 | 206,344 | 3 | 2 |
| 0% | 6 | Tokio | 3 | 105,381 | 3 | 2 |
| 0% | 6 | Blocking | 3 | 48,372 | 2 | 0 |
| 0% | 6 | epoll | 3 | 80,972 | 3 | 2 |
| 95% | 14 | Tokio | 3 | 349,767 | 3 | 3 |
| 95% | 14 | Blocking | 3 | 206,135 | 3 | 2 |
| 95% | 14 | epoll | 3 | 321,614 | 3 | 1 |
| 95% | 6 | Tokio | 2 | 484,353 | 2 | 2 |
| 95% | 6 | Blocking | 2 | 301,397 | 2 | 1 |
| 95% | 6 | epoll | 2 | 386,059 | 2 | 2 |

## TCP_NODELAY follow-up

Akashi enables TCP_NODELAY on accepted sockets. The [Axum harness](../rust/src/bin/akashi-axum.rs) uses the default listener in the main study. In [18 additional trials](nodelay.json) covering 2,654,880 validated POSTs, we rotated Akashi and the same Axum binary with and without `--nodelay`. Each combination of CPU and driver has one three-server sequence with 95% batched traffic. We reverse the server order on the second CPU. These individual observations are separate from the ranking. Batch p99 is in **ms**.

| CPU | Client | Akashi POSTs/s | Axum POSTs/s | Axum with NODELAY | Axum batch p99 | With NODELAY |
|---:|---|---:|---:|---:|---:|---:|
| 14 | Tokio | 316,663 | 6,337 | 89,736 | 51.773 | 7.685 |
| 14 | Blocking | 171,191 | 6,386 | 83,134 | 46.141 | 8.227 |
| 14 | epoll | 380,575 | 6,381 | 100,245 | 50.937 | 5.043 |
| 6 | epoll | 309,742 | 6,420 | 102,962 | 44.971 | 5.705 |
| 6 | Blocking | 325,476 | 6,441 | 82,213 | 43.446 | 6.480 |
| 6 | Tokio | 430,822 | 6,449 | 122,216 | 44.681 | 4.369 |

Axum with TCP_NODELAY delivered 12.8 to 19.0 times its default throughput in these observations. One-minute load at trial start ranged from 145.9 to 154.9, above the range in the main comparison. Akashi exceeded the TCP_NODELAY variant in 6 of 6 throughput comparisons. The default Axum results are sensitive to socket configuration.

## Scope and reproduction

The main run used the client from `a46e7b5`. The TCP_NODELAY follow-up reused the identical binary. A later test-only addition to the client can change the digest on a fresh build.

The measured builds were Akashi with Rason, Hono 5.0.3 with @hono/node-server 2.1.13 on Node v26.13.1 or Hono on Bun 1.5.0, Axum 0.8.9, Ohkami 0.24.10 and Actix Web 4.24.2. The JSON files record executable hashes, CPU topology, per-socket progress, class sample counts and load averages. Short runs, varying host load, a single large payload size, shared loopback and a single server CPU limit generalization. Rankings can change with the client and with the latency metric.

Use the [test prerequisites](../../README.md#tests) on Linux with taskset and two disjoint L3 groups. Supply two `--group SERVER CLIENTS` options in `ARGS` for other CPU placements. The runner checkpoints each completed trial. Reuse the results directory to resume with matching binaries and settings.

```sh
out=$(mktemp -d)
make drivers OUT="$out"
```

Rebuild the published tables and chart from the summaries without starting servers.

```sh
python3 -B bench/driver_report.py bench/drivers/trials.json --nodelay bench/drivers/nodelay.json --chart /tmp/akashi-drivers.svg
```
