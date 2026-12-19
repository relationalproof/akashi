# Scheduled requests with HTTP/1.1 pipelining

**64 sockets at depth 4 had the lowest median scheduled p99.9 on both CPUs at 200,000 requests/s.** It measured 3.70 and 4.20 ms, compared with 12.63 and 14.95 ms for 256 sockets at depth 1. Both configurations allow up to 256 outstanding requests. The 64×4 client beat both 256×1 controls in 14 of 20 paired comparisons. Increasing the depth to eight on 64 sockets improved p99.9 against depth one in just 10 of 20 pairs.

At **400,000 requests/s**, 64×8 beat both 256×1 controls on scheduled p99.9 in all 20 comparisons. Against 64×1, the median paired changes were −78.9% for p99.9 and −37.8% for server CPU time per request. Even so, 64×8 still met the overload criteria in 9 of 20 trials. Median p99.9 was 238.23 and 240.05 ms. The full runs delivered 365,717 and 361,869 responses/s, including warmup and drain.

With a fixed limit of 256 outstanding requests at the higher rate, 32×8 beat both 256×1 controls on p99.9 in 19 of 20 comparisons. It used less CPU per request in all 20. Its p99.9 varied substantially by placement, from 184.86 ms on CPU 14 to 527.88 ms on CPU 6.

The 400 timed trials covered 120,000,000 measured responses. This experiment changes the client. Akashi uses the same server binary as the [saturation sweep](../saturation/README.md). The new client, host load and trial times differ from that sweep, so compare configurations within each run. For a client that cannot pipeline, the depth-one rows are the directly relevant comparisons.

At 400,000 scheduled requests/s with 64 sockets and depth 8, a separate counter run saw 5.28 and 4.21 requests per positive socket read. Depth one gave 1.00 on each CPU. The existing worker can share read and write calls across requests. In the timed trials at depth 8, waiting for a free window slot still accounted for 96.5% and 97.8% of total time for the slowest 0.1% of requests. The results support testing client concurrency before changing the server's I/O path.

![Every scheduled p99.9 measurement on both server CPUs](latency.svg)

## What changes when more requests can be in flight

A connection with a window of eight can have up to eight outstanding requests. The [client](../client/src/paced/window.rs) writes each request separately when its scheduled slot is due and the window has space. After validating a complete reply it can reuse that one slot immediately. It never waits to fill a batch. The [earlier pipeline test](../pipeline/README.md) sent a prebuilt batch per write and timed the whole batch.

The [runner](../windows.py) crosses 32, 64 and 256 connections with depths 1, 4 and 8. **32×8, 64×4 and 256×1 have the same limit of 256 outstanding requests.** A second 256×1 trial labeled `repeat` uses the same client and server binaries. All cells, including both controls, run the sliding window code.

Each trial launches a fresh [single-worker Rason server](../../examples/rason/src/main.rt), checks the JSON API, and opens persistent HTTP/1.1 sockets. Arrivals use the same four [POST cases](../posts.py) in the same order across configurations. Consecutive slots go to successive sockets, so each socket repeats one payload. The client checks status, framing and body for every response. Reordering identical replies is unobservable. A [controlled peer test](../../tests/load_clients.py) uses distinct payloads to exercise ordering, partial frames, and replies that span warmup.

The [pacer](../client/src/paced.rs) computes each deadline from a monotonic start time, independent of earlier responses. Warmup lasts 300 ms, followed by one second of measured arrivals on the same connections. Each socket drains its queue after the window ends. A late release can bunch writes together. When a read and a scheduled write are both ready, the client favors the write until the window is full. The depth is a limit, and the actual number outstanding varies.

## How to read the results

- A round contains each configuration once per server CPU. Ten rounds put each configuration in each position once, following each other configuration once within rounds. The two CPU groups use opposite orders. Which CPU runs first alternates between rounds. CPU 14 uses pacing CPU 8 and five Tokio workers on CPUs 9–13. CPU 6 uses pacing CPU 0 and workers on CPUs 1–5. The groups have separate L3 caches. Affinity does not reserve CPU time.
- **Paired changes** are medians of within-round ratios minus one at the same load and CPU. **Beats both** requires a strictly lower value than each 256×1 control. The depth 1 comparison uses the same socket count as the row and the first control for 256 sockets. Wins count strictly lower p99.9. The two rates ran sequentially on a shared host, with different background loads.
- **Scheduled latency** runs from the original slot to the full response read. Send lag ends at the start of the write. From send spans the write through reading the full response. The client sorts each trial and selects zero-based index `floor(p × count)`. The CPU tables give medians of individual trial metrics. The three p99.9 columns can describe different requests.
- **Full/s** divides all validated responses by warmup, measurement and drain time combined. **CPU ns/req** divides server schedstat CPU time around the client invocation by the same response count. It includes setup and teardown during that interval. **Overload** uses the [saturation criteria](../saturation/README.md#where-the-backlog-grew) and counts flagged trials.
- **Overlapping sends** gives the fraction of measured writes that started with a prior request outstanding on that socket. **Mean outstanding** counts that socket's outstanding requests at each measured write, including the new one. It is an average over sends.
- **Tail requests** include all ties at or above each trial's scheduled p99.9. Percentages pool elapsed time for those requests across trials. **Release** covers pacing delay. **Window full** covers the additional wait for the reply from one window length earlier on the same socket. **Dispatch** covers the remaining time before starting the write. **Response** includes transport, the server and client processing up to the response read. These stages locate the wait without isolating which component caused it.

## 200,000 scheduled requests/s

[Raw timing](trials.json) · [Independent I/O counters](probe.json)

40,000,000 measured responses in 200 trials. Host load ranged from 24.1 to 77.9. The runner resumed at completed trial counts of 160, 180.

The process was interrupted during the lower-rate experiment. Only complete rotations were retained. Resumed runs checked the server and client hashes, CPU topology and settings before continuing.

### Paired comparisons

| Sockets × depth | p99.9 vs. 256×1 | vs. repeat | Beats both | p99.9 vs. depth 1 | Wins | CPU vs. depth 1 |
|---|---:|---:|---:|---:|---:|---:|
| 32×1 | -19.4% | -24.9% | 10/20 | – | – | – |
| 32×4 | -68.0% | -64.5% | 13/20 | -41.4% | 16/20 | -8.4% |
| 32×8 | -59.3% | -65.2% | 14/20 | -56.8% | 16/20 | -7.9% |
| 64×1 | -34.0% | -42.8% | 10/20 | – | – | – |
| 64×4 | -56.9% | -77.6% | 14/20 | -32.7% | 16/20 | -1.3% |
| 64×8 | -29.7% | -56.5% | 14/20 | +0.4% | 10/20 | -3.4% |
| 256×4 | -14.6% | -43.7% | 10/20 | -14.6% | 12/20 | -4.8% |
| 256×8 | -21.7% | -47.2% | 12/20 | -21.7% | 13/20 | -4.3% |

### Equal capacity by CPU

| CPU | Sockets × depth | p99.9 vs. 256×1 | vs. repeat | Beats both | CPU vs. 256×1 | vs. repeat | Beats both |
|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 32x8 | -64.2% | -67.6% | 6/10 | -19.2% | -17.7% | 9/10 |
| 14 | 64x4 | -67.2% | -82.1% | 6/10 | -11.0% | -11.3% | 10/10 |
| 6 | 32x8 | -43.1% | -57.7% | 8/10 | -17.2% | -14.6% | 9/10 |
| 6 | 64x4 | -44.1% | -66.3% | 8/10 | -12.0% | -10.3% | 8/10 |

### CPU 14

| Sockets × depth | p99 ms | p99.9 ms | Send lag p99.9 ms | From send p99.9 ms | Full/s | CPU ns/req | Overload |
|---|---:|---:|---:|---:|---:|---:|---:|
| 32x1 | 7.04 | 10.68 | 10.54 | 1.93 | 199,660 | 2,501 | 1/10 |
| 32x4 | 3.27 | 5.86 | 5.30 | 2.90 | 199,928 | 2,356 | 0/10 |
| 32x8 | 3.47 | 5.61 | 4.75 | 3.56 | 199,962 | 2,286 | 0/10 |
| 64x1 | 2.43 | 4.62 | 4.30 | 1.83 | 199,911 | 2,520 | 1/10 |
| 64x4 | 2.28 | 3.70 | 2.69 | 2.43 | 199,927 | 2,468 | 0/10 |
| 64x8 | 5.16 | 8.73 | 7.02 | 4.97 | 199,892 | 2,396 | 0/10 |
| 256x1 | 9.39 | 12.63 | 11.53 | 4.57 | 199,677 | 2,825 | 0/10 |
| 256x4 | 4.75 | 8.65 | 6.30 | 6.63 | 199,773 | 2,731 | 0/10 |
| 256x8 | 5.99 | 13.29 | 8.26 | 8.56 | 199,811 | 2,692 | 0/10 |
| repeat | 14.53 | 18.87 | 17.59 | 6.53 | 199,801 | 2,808 | 1/10 |

### CPU 6

| Sockets × depth | p99 ms | p99.9 ms | Send lag p99.9 ms | From send p99.9 ms | Full/s | CPU ns/req | Overload |
|---|---:|---:|---:|---:|---:|---:|---:|
| 32x1 | 12.71 | 15.81 | 15.65 | 2.47 | 199,857 | 2,372 | 0/10 |
| 32x4 | 3.61 | 5.50 | 5.06 | 3.35 | 199,958 | 2,268 | 0/10 |
| 32x8 | 2.74 | 4.64 | 3.78 | 2.91 | 199,946 | 2,217 | 0/10 |
| 64x1 | 5.44 | 7.53 | 7.21 | 2.29 | 199,972 | 2,472 | 1/10 |
| 64x4 | 2.45 | 4.20 | 3.36 | 3.13 | 199,979 | 2,365 | 0/10 |
| 64x8 | 2.87 | 5.99 | 3.92 | 4.43 | 199,943 | 2,421 | 0/10 |
| 256x1 | 11.76 | 14.95 | 13.86 | 4.37 | 199,464 | 2,756 | 1/10 |
| 256x4 | 4.87 | 8.98 | 6.33 | 6.83 | 199,899 | 2,578 | 0/10 |
| 256x8 | 6.78 | 10.15 | 7.06 | 6.41 | 199,729 | 2,548 | 0/10 |
| repeat | 15.01 | 18.73 | 17.45 | 4.96 | 199,746 | 2,692 | 2/10 |

### Outstanding requests and tail latency

| CPU | Sockets × depth | Overlapping sends | Mean outstanding | Tail requests | Release | Window full | Dispatch | Response |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 14 | 32x1 | 0.0% | 1.00 | 2,000 | 1.3% | 97.9% | 0.1% | 0.7% |
| 14 | 32x4 | 29.6% | 1.56 | 2,000 | 7.2% | 79.8% | 3.9% | 9.2% |
| 14 | 32x8 | 33.2% | 2.17 | 2,000 | 12.0% | 59.2% | 7.3% | 21.4% |
| 14 | 64x1 | 0.0% | 1.00 | 2,000 | 0.8% | 98.0% | 0.1% | 1.1% |
| 14 | 64x4 | 17.2% | 1.30 | 2,000 | 7.3% | 47.1% | 13.4% | 32.2% |
| 14 | 64x8 | 34.3% | 2.13 | 2,000 | 14.4% | 39.7% | 14.3% | 31.7% |
| 14 | 256x1 | 0.0% | 1.00 | 2,000 | 0.7% | 94.0% | 0.8% | 4.5% |
| 14 | 256x4 | 19.0% | 1.31 | 2,000 | 3.4% | 50.5% | 15.8% | 30.3% |
| 14 | 256x8 | 24.5% | 1.61 | 2,000 | 0.9% | 43.6% | 13.0% | 42.5% |
| 14 | repeat | 0.0% | 1.00 | 2,000 | 0.5% | 98.3% | 0.1% | 1.1% |
| 6 | 32x1 | 0.0% | 1.00 | 2,000 | 1.9% | 97.0% | 0.1% | 1.0% |
| 6 | 32x4 | 32.8% | 1.64 | 2,000 | 45.7% | 42.7% | 2.6% | 9.0% |
| 6 | 32x8 | 32.7% | 2.15 | 2,000 | 11.9% | 62.0% | 6.2% | 19.9% |
| 6 | 64x1 | 0.0% | 1.00 | 2,000 | 2.5% | 95.5% | 0.3% | 1.7% |
| 6 | 64x4 | 26.7% | 1.50 | 2,000 | 16.6% | 60.3% | 5.5% | 17.6% |
| 6 | 64x8 | 33.5% | 2.14 | 2,000 | 1.3% | 84.3% | 3.5% | 10.8% |
| 6 | 256x1 | 0.0% | 1.00 | 2,000 | 1.9% | 94.3% | 0.8% | 3.0% |
| 6 | 256x4 | 24.7% | 1.43 | 2,000 | 1.5% | 84.2% | 2.9% | 11.5% |
| 6 | 256x8 | 33.3% | 1.87 | 2,000 | 7.9% | 32.1% | 21.4% | 38.5% |
| 6 | repeat | 0.0% | 1.00 | 2,000 | 1.6% | 96.4% | 0.2% | 1.8% |

### Server reads and writes

| Sockets × depth | CPU | Requests/read | Requests/write | Requests in multi-request reads |
|---|---:|---:|---:|---:|
| 32x1 | 14 | 1.00 | 1.00 | 0.0% |
| 32x1 | 6 | 1.00 | 1.00 | 0.0% |
| 32x4 | 14 | 2.10 | 2.10 | 75.4% |
| 32x4 | 6 | 2.22 | 2.22 | 79.8% |
| 32x8 | 14 | 3.19 | 3.19 | 87.4% |
| 32x8 | 6 | 2.86 | 2.86 | 86.1% |
| 64x1 | 14 | 1.00 | 1.00 | 0.0% |
| 64x1 | 6 | 1.00 | 1.00 | 0.0% |
| 64x4 | 14 | 2.56 | 2.56 | 85.0% |
| 64x4 | 6 | 2.83 | 2.83 | 89.3% |
| 64x8 | 14 | 3.24 | 3.24 | 87.1% |
| 64x8 | 6 | 3.47 | 3.47 | 89.4% |
| 256x1 | 14 | 1.00 | 1.00 | 0.0% |
| 256x1 | 6 | 1.00 | 1.00 | 0.0% |
| 256x4 | 14 | 3.54 | 3.54 | 97.2% |
| 256x4 | 6 | 3.77 | 3.77 | 99.2% |
| 256x8 | 14 | 3.31 | 3.31 | 91.3% |
| 256x8 | 6 | 6.97 | 6.97 | 99.1% |

## 400,000 scheduled requests/s

[Raw timing](stress.json) · [Independent I/O counters](stress-probe.json)

80,000,000 measured responses in 200 trials. Host load ranged from 39.7 to 128.9.

### Paired comparisons

| Sockets × depth | p99.9 vs. 256×1 | vs. repeat | Beats both | p99.9 vs. depth 1 | Wins | CPU vs. depth 1 |
|---|---:|---:|---:|---:|---:|---:|
| 32×1 | -49.5% | -41.2% | 16/20 | – | – | – |
| 32×4 | -69.5% | -66.5% | 20/20 | -46.5% | 18/20 | -21.2% |
| 32×8 | -84.9% | -86.9% | 19/20 | -67.3% | 20/20 | -35.6% |
| 64×1 | -44.8% | -40.4% | 15/20 | – | – | – |
| 64×4 | -77.5% | -74.7% | 20/20 | -54.6% | 19/20 | -28.0% |
| 64×8 | -87.7% | -89.5% | 20/20 | -78.9% | 20/20 | -37.8% |
| 256×4 | -51.8% | -40.5% | 16/20 | -51.8% | 18/20 | -29.9% |
| 256×8 | -66.3% | -63.8% | 18/20 | -66.3% | 19/20 | -44.6% |

### Equal capacity by CPU

| CPU | Sockets × depth | p99.9 vs. 256×1 | vs. repeat | Beats both | CPU vs. 256×1 | vs. repeat | Beats both |
|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 32x8 | -88.5% | -90.7% | 9/10 | -54.8% | -54.8% | 10/10 |
| 14 | 64x4 | -79.8% | -74.7% | 10/10 | -48.7% | -47.8% | 10/10 |
| 6 | 32x8 | -81.3% | -80.3% | 10/10 | -51.0% | -54.6% | 10/10 |
| 6 | 64x4 | -75.5% | -74.3% | 10/10 | -48.9% | -49.6% | 10/10 |

### CPU 14

| Sockets × depth | p99 ms | p99.9 ms | Send lag p99.9 ms | From send p99.9 ms | Full/s | CPU ns/req | Overload |
|---|---:|---:|---:|---:|---:|---:|---:|
| 32x1 | 1,019.30 | 1,040.24 | 1,040.16 | 3.65 | 224,193 | 2,432 | 10/10 |
| 32x4 | 530.21 | 542.02 | 541.70 | 5.92 | 285,761 | 1,792 | 9/10 |
| 32x8 | 170.78 | 184.86 | 184.23 | 6.87 | 376,367 | 1,548 | 4/10 |
| 64x1 | 1,177.07 | 1,190.65 | 1,190.49 | 3.56 | 209,658 | 2,461 | 10/10 |
| 64x4 | 411.79 | 425.41 | 424.79 | 6.42 | 303,631 | 1,737 | 9/10 |
| 64x8 | 225.02 | 238.23 | 236.96 | 7.92 | 365,717 | 1,529 | 4/10 |
| 256x1 | 2,027.90 | 2,049.23 | 2,048.59 | 10.80 | 156,051 | 3,414 | 10/10 |
| 256x4 | 908.64 | 924.95 | 922.40 | 17.38 | 235,861 | 2,358 | 9/10 |
| 256x8 | 546.17 | 582.63 | 577.56 | 23.77 | 287,063 | 1,878 | 9/10 |
| repeat | 1,740.71 | 1,761.51 | 1,760.87 | 9.23 | 170,826 | 3,302 | 10/10 |

### CPU 6

| Sockets × depth | p99 ms | p99.9 ms | Send lag p99.9 ms | From send p99.9 ms | Full/s | CPU ns/req | Overload |
|---|---:|---:|---:|---:|---:|---:|---:|
| 32x1 | 1,130.71 | 1,143.61 | 1,143.53 | 3.52 | 213,856 | 2,339 | 10/10 |
| 32x4 | 754.12 | 775.06 | 774.76 | 6.57 | 253,674 | 1,894 | 9/10 |
| 32x8 | 518.54 | 527.88 | 527.25 | 7.88 | 289,054 | 1,550 | 8/10 |
| 64x1 | 1,070.26 | 1,093.22 | 1,093.06 | 4.29 | 219,472 | 2,373 | 10/10 |
| 64x4 | 665.59 | 680.16 | 679.53 | 6.92 | 265,118 | 1,725 | 8/10 |
| 64x8 | 230.64 | 240.05 | 238.83 | 9.46 | 361,869 | 1,467 | 5/10 |
| 256x1 | 2,420.61 | 2,444.81 | 2,444.17 | 10.00 | 139,312 | 3,595 | 10/10 |
| 256x4 | 1,151.32 | 1,171.76 | 1,169.20 | 18.65 | 212,939 | 2,366 | 9/10 |
| 256x8 | 886.64 | 923.87 | 918.76 | 30.16 | 241,948 | 1,937 | 9/10 |
| repeat | 2,160.05 | 2,181.69 | 2,181.05 | 9.18 | 150,080 | 3,444 | 10/10 |

### Outstanding requests and tail latency

| CPU | Sockets × depth | Overlapping sends | Mean outstanding | Tail requests | Release | Window full | Dispatch | Response |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 14 | 32x1 | 0.0% | 1.00 | 4,000 | 0.3% | 99.7% | 0.0% | 0.0% |
| 14 | 32x4 | 72.5% | 2.44 | 4,000 | 0.4% | 99.5% | 0.0% | 0.1% |
| 14 | 32x8 | 86.7% | 4.40 | 4,000 | 0.8% | 98.9% | 0.0% | 0.3% |
| 14 | 64x1 | 0.0% | 1.00 | 4,000 | 0.1% | 99.9% | 0.0% | 0.0% |
| 14 | 64x4 | 75.1% | 2.50 | 4,000 | 0.5% | 99.4% | 0.0% | 0.1% |
| 14 | 64x8 | 90.3% | 4.56 | 4,000 | 2.8% | 96.5% | 0.0% | 0.6% |
| 14 | 256x1 | 0.0% | 1.00 | 4,000 | 0.3% | 99.7% | 0.0% | 0.0% |
| 14 | 256x4 | 75.1% | 2.50 | 4,000 | 1.5% | 98.2% | 0.0% | 0.3% |
| 14 | 256x8 | 90.3% | 4.59 | 4,000 | 0.2% | 98.7% | 0.0% | 1.1% |
| 14 | repeat | 0.0% | 1.00 | 4,000 | 0.1% | 99.9% | 0.0% | 0.0% |
| 6 | 32x1 | 0.0% | 1.00 | 4,000 | 0.1% | 99.9% | 0.0% | 0.0% |
| 6 | 32x4 | 75.2% | 2.51 | 4,000 | 0.5% | 99.4% | 0.0% | 0.1% |
| 6 | 32x8 | 90.1% | 4.60 | 4,000 | 2.0% | 97.9% | 0.0% | 0.2% |
| 6 | 64x1 | 0.0% | 1.00 | 4,000 | 0.2% | 99.8% | 0.0% | 0.0% |
| 6 | 64x4 | 74.1% | 2.47 | 4,000 | 0.7% | 99.2% | 0.0% | 0.1% |
| 6 | 64x8 | 90.6% | 4.65 | 4,000 | 1.9% | 97.8% | 0.0% | 0.4% |
| 6 | 256x1 | 0.0% | 1.00 | 4,000 | 0.1% | 99.9% | 0.0% | 0.0% |
| 6 | 256x4 | 73.3% | 2.45 | 4,000 | 0.3% | 99.5% | 0.0% | 0.2% |
| 6 | 256x8 | 90.5% | 4.64 | 4,000 | 0.2% | 99.2% | 0.0% | 0.6% |
| 6 | repeat | 0.0% | 1.00 | 4,000 | 0.1% | 99.9% | 0.0% | 0.0% |

### Server reads and writes

| Sockets × depth | CPU | Requests/read | Requests/write | Requests in multi-request reads |
|---|---:|---:|---:|---:|
| 32x1 | 14 | 1.00 | 1.00 | 0.0% |
| 32x1 | 6 | 1.00 | 1.00 | 0.0% |
| 32x4 | 14 | 2.18 | 2.18 | 80.1% |
| 32x4 | 6 | 2.38 | 2.38 | 85.5% |
| 32x8 | 14 | 3.28 | 3.28 | 88.8% |
| 32x8 | 6 | 3.96 | 3.96 | 93.2% |
| 64x1 | 14 | 1.00 | 1.00 | 0.0% |
| 64x1 | 6 | 1.00 | 1.00 | 0.0% |
| 64x4 | 14 | 2.47 | 2.47 | 85.7% |
| 64x4 | 6 | 2.93 | 2.93 | 93.2% |
| 64x8 | 14 | 5.28 | 5.28 | 95.9% |
| 64x8 | 6 | 4.21 | 4.21 | 94.2% |
| 256x1 | 14 | 1.00 | 1.00 | 0.0% |
| 256x1 | 6 | 1.00 | 1.00 | 0.0% |
| 256x4 | 14 | 3.58 | 3.58 | 97.6% |
| 256x4 | 6 | 3.69 | 3.69 | 98.4% |
| 256x8 | 14 | 3.27 | 3.27 | 89.9% |
| 256x8 | 6 | 5.19 | 5.19 | 96.0% |

## Independent I/O counters

The [probe](../windows_probe.py) applies a [counter patch](count.patch) to a disposable source tree. The timed server contains no added counters. The probe runs each distinct configuration once per CPU at each rate, after all timed trials. It uses the same client and includes warmup. The histogram at index `i` counts positive reads that completed exactly `i` requests. A partial request can span reads. The final column counts requests that completed alongside at least one other request in a read. The client sends each POST individually.

The probe checks decoded request totals, request bytes, and response bytes against the workload and a separate four-response exchange with the stock server. It counts only positive reads and writes. Retry attempts, EOF and TCP packet counts are outside these totals. A probe run cannot explain an individual outlier in a different execution.

## Reproduce

From the repository root, use the [test prerequisites](../../README.md#tests) and two disjoint CPU groups. Supply `--group SERVER CLIENTS` twice to change placement. The first CPU in each client pool runs the pacer. Use a fresh checkpoint path for each new run. Reusing one resumes after the last complete round.

```sh
set -eu
out=$(mktemp -d)
make windows ARGS="--rate 200000 --checkpoint $out/low.checkpoint --out $out/trials.json"
make windows ARGS="--rate 400000 --checkpoint $out/high.checkpoint --out $out/stress.json"
python3 -B bench/windows_report.py "$out/trials.json" --stress "$out/stress.json" --chart "$out/latency.svg"
python3 -B bench/windows_probe.py --bin "$out/bin" \
    --timing "$out/trials.json" "$out/stress.json" \
    --out "$out/probe.json" "$out/stress-probe.json"
```
