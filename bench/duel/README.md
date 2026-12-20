# Single POST latency in Akashi and Ohkami

**Akashi completed more POSTs per second in 35 of 36 matched pairs and had lower p99 in 24.** It used less server CPU per POST in every pair. The latency result depended on the client and the arrival schedule. With Tokio, each server won six of 12 p99 comparisons. With a fixed arrival schedule, Akashi had lower p99 from the scheduled time in nine of 16 pairs.

The [six-server comparison](../drivers/README.md) found a lower median p99 for Ohkami with all three clients. Only Tokio reproduced that ordering here. These runs used a shared host. They do not establish a general latency winner.

![Each point compares Akashi with Ohkami on the same client and CPU. Twenty-four of 36 points land in the upper right, where throughput rises and p99 falls.](pairs.svg)

## Same concurrency

The [72 uninstrumented trials](trials.json) completed 21,586,933 validated POSTs. Each point above represents two adjacent trials. The horizontal axis shows the percentage change in POSTs/s. The vertical axis shows the percentage reduction in p99. Both use Ohkami as the denominator.

The server columns show medians of individual trials. Paired change is the median of the Akashi/Ohkami ratios minus one. Wins count strict improvements within pairs. A median of ratios can differ from a ratio of medians, particularly in a small sample with changing host load.

| Client | Metric | Akashi | Ohkami | Paired change | Akashi wins |
|---|---|---:|---:|---:|---:|
| Tokio | POSTs/s | 197,252 | 135,328 | +49.4% | 12/12 |
| Tokio | p99 (ms) | 1.995 | 1.882 | -3.3% | 6/12 |
| Tokio | Server CPU (ns/POST) | 2,474 | 3,975 | -37.7% | 12/12 |
| Blocking | POSTs/s | 151,970 | 120,223 | +26.0% | 11/12 |
| Blocking | p99 (ms) | 2.133 | 2.407 | -11.9% | 9/12 |
| Blocking | Server CPU (ns/POST) | 2,670 | 4,104 | -35.4% | 12/12 |
| epoll | POSTs/s | 198,963 | 136,517 | +45.7% | 12/12 |
| epoll | p99 (ms) | 1.600 | 1.942 | -14.7% | 9/12 |
| epoll | Server CPU (ns/POST) | 2,491 | 3,994 | -36.4% | 12/12 |
| All | POSTs/s | 190,212 | 132,043 | +42.2% | 35/36 |
| All | p99 (ms) | 1.931 | 2.134 | -11.6% | 24/36 |
| All | Server CPU (ns/POST) | 2,561 | 4,028 | -36.7% | 36/36 |

Each server handled 32 persistent HTTP/1.1 loopback connections with one outstanding POST per socket. The three [load clients](../drivers/README.md#why-compare-clients) waited for a complete, validated HTTP response before the next write. The [eight cases](../mixed.py) rotate a 1 KiB ASCII title on the same parameterized JSON route. Requests are 1,152 bytes including headers. Each server kept its default response headers and socket settings. The benchmark compares Akashi with the Rason adapter and Ohkami 0.24.10 with serde_json on this route.

The [runner](../duel.py) used every permutation of the three clients on each placement. It reversed server order across placements and rounds. The HTTP worker ran on CPU 14 with clients on 8–13 or CPU 6 with clients on 0–5. Each pair ran sequentially on one placement. Fresh processes passed success and error checks and warmed up for 300 ms. The two-second measurement used fresh sockets and included the final drain in throughput.

One-minute load at trial start ranged from 89.8 to 121.5. Median HTTP thread run-queue wait from Linux schedstat was 443 ms for Akashi and 342 ms for Ohkami per trial. Server CPU uses the process clock across all threads. Both counters bracket the entire measured load process, including its setup and teardown. They cannot identify the cause of a particular slow response.

## Same scheduled arrivals

In the closed loop a faster server receives more requests. The [fixed-rate control](paced.json) scheduled the same number of requests on each side, with a dedicated pacing CPU and five Tokio workers per placement. Each socket had one credit. Due requests waited if the previous response was incomplete. Warmup and measurement shared connections. The [runner](../duel_paced.py) crossed both server orders with both rate orders on each placement. The 32 trials completed 3,840,000 measured POSTs. Load ranged from 39.8 to 71.8.

| Offered POSTs/s | p99 clock | Akashi (ms) | Ohkami (ms) | Paired change | Akashi wins |
|---:|---|---:|---:|---:|---:|
| 40,000 | Due to finish | 6.288 | 4.688 | -6.7% | 4/8 |
| 40,000 | Due to send | 5.940 | 4.364 | -14.3% | 4/8 |
| 40,000 | Send to finish | 1.145 | 1.367 | -15.5% | 6/8 |
| 80,000 | Due to finish | 6.175 | 11.546 | -44.9% | 5/8 |
| 80,000 | Due to send | 5.913 | 11.272 | -45.6% | 5/8 |
| 80,000 | Send to finish | 1.460 | 1.931 | -5.2% | 6/8 |

The clock starts at the scheduled arrival for **due to finish**. **Due to send** includes late release by the pacer, waiting for socket credit and client dispatch. **Send to finish** starts just before the client writes. Each row computes its own percentile. The two shorter intervals can have different slow requests, so adding their p99s would be misleading.

At 40,000 POSTs/s, the median p99 from the scheduled time favored Ohkami and the pair count split evenly. At 80,000 POSTs/s, Akashi won five of eight pairs on that clock. Delays varied widely. The worst trial p99 at the higher rate reached 49 ms for Akashi and 138 ms for Ohkami. The client drained all outstanding work, including 3,788 Akashi and 1,255 Ohkami requests that finished after the higher-rate deadlines across eight runs each.

## Where the slowest one percent spent time

A separate [16-trial capture](probes.json) matched all 4,046,339 exchanges by TCP peer port and per-socket order. Each one-second capture used Tokio, 32 sockets, no warmup and a fresh instrumented server. The [probe builder](../duel_build.py) edits temporary copies of Akashi and the locked Ohkami dependency. Timestamps, logging and receive probes can affect timing. Host load also differed, ranging from 46.2 to 59.5. Use these traces to locate costs within the observed requests. The comparison scores above come exclusively from uninstrumented runs.

The [join](../duel_trace.py) selects every exchange at or above each trial’s p99, including ties, using the client’s realtime timestamps from send through validation. That gives 23,474 Akashi and 16,998 Ohkami requests. The median columns use all requests and report the median of eight trial medians. Tail columns divide the sum of each interval over the selected requests by their total elapsed time. Both tables use the same denominator per server.

| Interval | Akashi median (ns) | Ohkami median (ns) | Akashi tail | Ohkami tail |
|---|---:|---:|---:|---:|
| Send to read | 79,750.0 | 123,748.0 | 55.33% | 42.54% |
| Socket read | 255.0 | 275.5 | 0.07% | 0.06% |
| HTTP parsing | 271.0 | 160.5 | 0.06% | 0.04% |
| Dispatch | 65.5 | 90.0 | 0.01% | 0.02% |
| JSON handler | 276.0 | 861.5 | 0.09% | 0.26% |
| Response preparation | 50.0 | 115.5 | 0.01% | 0.05% |
| Write entry to TCP arrival | 1,337.5 | 1,393.0 | 0.71% | 0.34% |
| TCP arrival to validation | 3,717.0 | 2,274.0 | 43.71% | 56.69% |

| Tail interval | Akashi | Ohkami |
|---|---:|---:|
| Earlier requests before write | 7.25% | 8.14% |
| Earlier writes | 26.96% | 13.32% |
| Worker preempted before read | 7.98% | 10.93% |
| Other worker switches before read | 7.48% | 4.05% |
| TCP arrival to client poll | 42.12% | 55.91% |

- **Send to read** ends at the start of the successful read. The first four entries in the second table partition part of this interval. Earlier service covers previous successful reads through write return, split at write entry. It excludes complete off-CPU intervals from Linux perf. The remaining time includes client transmission, event loop work and gaps between measured calls. Overlap alone cannot establish how much time an optimization would save.
- **HTTP parsing** runs from read completion to the routing call. **Dispatch** ends at handler entry. The JSON handler includes extraction, validation and response construction. Akashi can write directly to the response buffer. Ohkami finishes HTTP framing after the handler. Compare the full path when work moves across these boundaries.
- **Write entry to TCP arrival** ends at the first receive timestamp reported by Linux on the client. The full write call can outlast arrival. Its median duration was 1,999 ns for Akashi and 2,139 ns for Ohkami. Counting the full call in the breakdown would double-count part of the client interval.
- **TCP arrival to client poll** measures the part of the receive interval before the poll that first read data. It is zero when the poll was already in progress. This interval includes notification and client scheduling. The server switch trace alone cannot distinguish those causes.

The probes require one complete read and write per request and reject missing records, inconsistent ordering and lost perf events. The join uses complete switch pairs from the HTTP thread only. Preemption before read covered at least half of the full exchange in 912 Akashi and 997 Ohkami tail requests.

## Decision

Keep the public worker unchanged. For Akashi, the current request’s dispatch and JSON handler together accounted for about 0.10% of observed tail time. Earlier writes overlapped 26.96%, and the interval from TCP arrival to client poll accounted for 42.12%. The [previous write experiment](../writes/README.md) found inconsistent gains from bypassing the stream writer. The next useful control is to measure earlier writes and client polling on isolated CPUs, including a repeated run of the same binary to quantify noise.

## Reproduce

Use Linux x86-64 with the [project dependencies](../../README.md#quick-start), Rason, Cargo, Go, Node.js, Bun, taskset, perf switch events and TCP receive timestamps. Reserve several GiB of scratch space for disposable builds and raw traces. The repository includes summaries and per-trial counters. The full event streams stay in the scratch directory.

```sh
out=$(mktemp -d)
make duel OUT="$out"
python3 -B bench/duel_trace.py "$out/trials.json" --raw "$out/raw" --out "$out/replay.json"
cmp "$out/probes.json" "$out/replay.json"
```

Use `ARGS="--group 14 8-13 --group 6 0-5"` to select two disjoint L3 placements with equal-sized client pools. To regenerate the published tables and plot without running a server, use the following command.

```sh
python3 -B bench/duel_report.py bench/duel --chart /tmp/akashi-pairs.svg
```
