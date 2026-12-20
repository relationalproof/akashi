# Sustained JSON POSTs on a shared host

**Akashi met all three targets at 75,000 requests/s for 30 seconds with 64 sockets and up to eight requests outstanding per socket.** Scheduled p99 was 7.25 ms on CPU 14 and 8.87 ms on CPU 6. The 90,000/s screen missed on both. With one outstanding request per socket, Akashi missed the 30-second target at both 25,000/s and 15,000/s.

At **400,000/s**, the 20-second run left millions of requests waiting to be sent. The [earlier 250 ms results](../window-cross/README.md) measured a burst. Using those figures to size a service for sustained traffic would overstate what this setup delivered.

Actix Web also passed a 30-second test at 10,000/s and depth 1. The passing Akashi trial started at the lowest one-minute host load average among the 30-second tests (44.9). Its depth-1 trials started at 107.8 and 126.2. The different load conditions and offered rates make these observations unsuitable for ranking frameworks or estimating a speedup from pipelining.

![Five-second screens and 30-second tests by server, depth and offered rate](grid.svg)

## Which rates passed?

All rates are scheduled requests per second per server. A pass requires **all three** conditions on **each** CPU placement.

- Scheduled p99 is at most 10 ms, including time spent waiting for the client to send.
- At least 99% of the measured requests finish by the end of the measurement window.
- Completions in the second half reach at least 99% of the volume scheduled for that half. These can include requests that were pending at the midpoint.

We chose these thresholds for this experiment. A dash means no observed pass or miss in that column. The last column requires a 30-second pass. A 5-second pass alone cannot qualify.

| Server | Depth | Highest 5 s pass | Lowest 5 s miss | 30 s pass |
|---|---:|---:|---:|---:|
| Akashi | 1 | 25,000 | 30,000 | — |
| Hono-Node | 1 | — | 5,000 | — |
| Hono-Bun | 1 | 25,000 | 30,000 | — |
| Axum-ND | 1 | 25,000 | 30,000 | — |
| Ohkami | 1 | 75,000 | 90,000 | — |
| Actix Web | 1 | 10,000 | 15,000 | 10,000 |
| Akashi | 8 | 75,000 | 90,000 | 75,000 |
| Hono-Node | 8 | — | 5,000 | — |
| Hono-Bun | 8 | — | 5,000 | — |
| Axum-ND | 8 | 10,000 | 15,000 | — |
| Actix Web | 8 | — | 5,000 | — |

63,200,000 measured responses and 6,590,000 warmup responses in 124 trials. The one-minute host load average ranged from 33.9 to 133.7.

## How the search works

The [runner](../sustained.py) uses the same builds and four [JSON POST cases](../posts.py) as the [short-window comparison](../window-cross/README.md). A fresh single-core server passes API checks before each trial. Akashi runs the [Rason example](../../examples/rason/src/main.rt). Hono runs on Node.js and Bun. Axum-ND enables TCP_NODELAY. Actix Web uses one HTTP worker and Ohkami uses current-thread Tokio.

The [Rust client](../client/src/paced/window.rs) assigns scheduled requests round-robin to 64 persistent loopback connections. Each connection repeats one payload. The client checks framing, status and body on every reply, including warmup and drain. The depth limits the number of requests per connection awaiting replies. The depth-8 runs require a pipeline-capable client. Ohkami passed the [ordered reply probes](../pipeline.py) only at depth 1 on this build.

The two placements run concurrently on separate L3 caches. Each has one server CPU (14 or 6), a pacing thread (8 or 0) and five client workers sharing the rest of that group (9–13 or 1–5). The processes share the host with unrelated work. Placement does not reserve a core. The earlier 250 ms comparison ran one server at a time. Both duration and contention changed.

1. Warm up for one second on the same connections before every measured run. Late warmup requests can delay measured work.
2. Start at 75,000/s and use binary search over the 19 rates in the chart. Each step runs for five seconds. Move higher if both placements pass, lower otherwise. Interleave the searches, reversing configuration order between passes through the list.
3. Test the highest passing screen for 30 seconds. On a miss, try once more at the largest grid rate at or below 75% of the candidate, if available.
4. For configurations without any passing screen, test the grid minimum of 5,000/s for 30 seconds. We added this final step after seeing short-window misses at low rates. The [raw data](trials.json) records the checkpoint and revision. Earlier trials and decision rules were preserved.

The search assumes that higher rates are harder. Scheduling noise, JIT warmup and batching can violate that assumption. There is one pair per tested point, and servers run at different times. These observations cannot establish an exact maximum, isolate framework overhead or predict production capacity.

## 30-second results

Client scheduling matters here. For example, at 25,000/s and depth 1, the Akashi runs had release p99 of 20.91 and 19.62 ms. Even an immediate response to each write would have missed the 10 ms scheduled latency target. We keep these trials in the results. A miss alone cannot tell us how much traffic the server would handle on an isolated machine.

**Pending** counts measured requests unfinished at the deadline. **Second half** divides measured completions during that half by half the scheduled count. **Full/s** divides all validated replies by the scheduled warmup and measurement time plus drain. **Release p99** measures lateness of the client thread that releases work. **From send p99** starts immediately before the write. These percentiles can refer to different requests and cannot be subtracted to estimate server time.

Of 16 pairs, 14 missed at least one target. In 12 of those pairs, release p99 alone exceeded 10 ms on at least one CPU.

| Server | Depth | Step | Offered/s | CPU | p99 ms | p99.9 ms | Release p99 ms | From send p99 ms | Pending | Second half | Full/s | Pass |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Akashi | 1 | confirm | 25,000 | 14 | 23.30 | 36.91 | 20.91 | 2.41 | 0.028% | 100.01% | 24,994 | No |
| Akashi | 1 | confirm | 25,000 | 6 | 22.04 | 35.12 | 19.62 | 2.60 | 0.004% | 100.00% | 24,995 | No |
| Akashi | 1 | fallback | 15,000 | 14 | 17.58 | 29.72 | 15.96 | 2.23 | 0.000% | 100.00% | 15,000 | No |
| Akashi | 1 | fallback | 15,000 | 6 | 11.94 | 17.90 | 9.24 | 3.95 | 0.000% | 100.01% | 14,999 | No |
| Hono-Node | 1 | floor | 5,000 | 14 | 111.02 | 162.74 | 64.70 | 9.55 | 0.031% | 99.94% | 4,997 | No |
| Hono-Node | 1 | floor | 5,000 | 6 | 43.45 | 66.71 | 34.94 | 11.44 | 0.001% | 100.07% | 5,000 | No |
| Hono-Bun | 1 | confirm | 25,000 | 14 | 22.66 | 55.28 | 15.97 | 3.80 | 0.001% | 100.00% | 24,998 | No |
| Hono-Bun | 1 | confirm | 25,000 | 6 | 88.18 | 135.74 | 11.00 | 4.41 | 0.003% | 99.99% | 24,999 | No |
| Hono-Bun | 1 | fallback | 15,000 | 14 | 16.70 | 26.56 | 13.71 | 3.12 | 0.007% | 100.00% | 15,000 | No |
| Hono-Bun | 1 | fallback | 15,000 | 6 | 9.42 | 15.56 | 6.90 | 2.84 | 0.006% | 99.99% | 15,000 | Yes |
| Axum-ND | 1 | confirm | 25,000 | 14 | 12.63 | 43.51 | 8.78 | 2.75 | 0.002% | 100.08% | 24,999 | No |
| Axum-ND | 1 | confirm | 25,000 | 6 | 14.60 | 22.15 | 9.12 | 3.18 | 0.004% | 100.05% | 24,999 | No |
| Axum-ND | 1 | fallback | 15,000 | 14 | 7.94 | 14.18 | 6.29 | 2.21 | 0.005% | 99.99% | 14,999 | Yes |
| Axum-ND | 1 | fallback | 15,000 | 6 | 16.95 | 32.22 | 14.19 | 2.95 | 0.000% | 100.00% | 15,000 | No |
| Ohkami | 1 | confirm | 75,000 | 14 | 28.63 | 44.83 | 11.90 | 3.06 | 0.005% | 100.00% | 74,993 | No |
| Ohkami | 1 | confirm | 75,000 | 6 | 72.52 | 116.56 | 9.24 | 3.09 | 0.044% | 99.91% | 74,988 | No |
| Ohkami | 1 | fallback | 50,000 | 14 | 10.45 | 24.94 | 5.41 | 2.11 | 0.001% | 100.00% | 49,998 | No |
| Ohkami | 1 | fallback | 50,000 | 6 | 14.90 | 27.30 | 7.23 | 2.75 | 0.000% | 100.00% | 50,000 | No |
| Actix Web | 1 | confirm | 10,000 | 14 | 1.93 | 7.12 | 0.75 | 0.97 | 0.000% | 100.00% | 10,000 | Yes |
| Actix Web | 1 | confirm | 10,000 | 6 | 2.98 | 10.15 | 1.62 | 1.44 | 0.000% | 100.01% | 10,000 | Yes |
| Akashi | 8 | confirm | 75,000 | 14 | 7.25 | 13.81 | 4.17 | 2.31 | 0.000% | 100.00% | 74,999 | Yes |
| Akashi | 8 | confirm | 75,000 | 6 | 8.87 | 15.45 | 5.95 | 2.85 | 0.007% | 99.99% | 74,990 | Yes |
| Hono-Node | 8 | floor | 5,000 | 14 | 50.64 | 106.86 | 27.22 | 45.25 | 0.001% | 100.04% | 5,000 | No |
| Hono-Node | 8 | floor | 5,000 | 6 | 46.78 | 96.23 | 28.01 | 24.48 | 0.001% | 100.00% | 5,000 | No |
| Hono-Bun | 8 | floor | 5,000 | 14 | 23.68 | 34.73 | 20.76 | 4.04 | 0.009% | 100.17% | 4,999 | No |
| Hono-Bun | 8 | floor | 5,000 | 6 | 18.81 | 29.95 | 16.05 | 3.45 | 0.002% | 100.00% | 5,000 | No |
| Axum-ND | 8 | confirm | 10,000 | 14 | 9.68 | 28.92 | 7.98 | 2.08 | 0.001% | 100.00% | 9,999 | Yes |
| Axum-ND | 8 | confirm | 10,000 | 6 | 16.96 | 31.29 | 14.39 | 2.92 | 0.000% | 100.00% | 10,000 | No |
| Axum-ND | 8 | fallback | 5,000 | 14 | 30.68 | 52.32 | 28.52 | 3.06 | 0.088% | 99.82% | 4,998 | No |
| Axum-ND | 8 | fallback | 5,000 | 6 | 14.26 | 27.57 | 11.88 | 2.44 | 0.001% | 100.00% | 5,000 | No |
| Actix Web | 8 | floor | 5,000 | 14 | 25.34 | 48.48 | 23.64 | 2.57 | 0.008% | 99.98% | 5,000 | No |
| Actix Web | 8 | floor | 5,000 | 6 | 17.61 | 79.99 | 15.89 | 2.30 | 0.016% | 99.97% | 4,999 | No |

## Five seconds at the common rate of 75,000/s

Only Ohkami met all three targets on both placements at depth 1. Akashi did so at depth 8. Actix Web had the lowest depth-8 p99 on CPU 14 (4.09 ms), but its 10.45 ms on CPU 6 missed the target. Akashi used the least server CPU per request on both CPUs at both depths.

**CPU ns/req** divides Linux server process CPU time around the client invocation by all validated requests, including warmup. It includes every server thread.

| Server | Depth | CPU | Full/s | p99 ms | p99.9 ms | Release p99 ms | Pending | CPU ns/req |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Akashi | 1 | 14 | 74,971 | 11.84 | 18.31 | 6.60 | 0.013% | 3,469 |
| Akashi | 1 | 6 | 74,999 | 11.02 | 13.97 | 8.46 | 0.001% | 3,406 |
| Hono-Node | 1 | 14 | 32,448 | 7,767.59 | 7,866.15 | 5.91 | 52.777% | 17,975 |
| Hono-Node | 1 | 6 | 51,121 | 2,788.52 | 2,808.91 | 9.60 | 43.796% | 15,973 |
| Hono-Bun | 1 | 14 | 40,568 | 5,072.07 | 5,111.64 | 11.01 | 64.225% | 10,721 |
| Hono-Bun | 1 | 6 | 74,896 | 38.65 | 52.92 | 6.52 | 0.142% | 8,894 |
| Axum-ND | 1 | 14 | 73,365 | 184.12 | 190.45 | 3.94 | 2.913% | 4,743 |
| Axum-ND | 1 | 6 | 74,998 | 7.58 | 23.11 | 0.00 | 0.000% | 5,386 |
| Ohkami | 1 | 14 | 74,990 | 6.32 | 9.43 | 2.60 | 0.019% | 3,708 |
| Ohkami | 1 | 6 | 74,999 | 7.06 | 29.08 | 3.52 | 0.000% | 3,943 |
| Actix Web | 1 | 14 | 67,314 | 694.44 | 702.90 | 6.54 | 12.866% | 5,775 |
| Actix Web | 1 | 6 | 74,999 | 11.13 | 15.10 | 4.48 | 0.000% | 6,063 |
| Akashi | 8 | 14 | 74,973 | 9.00 | 12.65 | 8.24 | 0.045% | 3,265 |
| Akashi | 8 | 6 | 74,977 | 1.84 | 3.14 | 0.03 | 0.011% | 3,340 |
| Hono-Node | 8 | 14 | 73,565 | 158.18 | 170.65 | 11.31 | 1.651% | 11,409 |
| Hono-Node | 8 | 6 | 74,484 | 113.57 | 151.27 | 0.19 | 0.681% | 11,423 |
| Hono-Bun | 8 | 14 | 74,979 | 74.29 | 105.52 | 5.10 | 0.021% | 8,779 |
| Hono-Bun | 8 | 6 | 74,982 | 231.93 | 298.91 | 6.56 | 0.017% | 8,540 |
| Axum-ND | 8 | 14 | 74,993 | 19.38 | 30.36 | 3.57 | 0.011% | 5,653 |
| Axum-ND | 8 | 6 | 74,991 | 66.01 | 76.78 | 8.42 | 0.001% | 5,567 |
| Actix Web | 8 | 14 | 74,979 | 4.09 | 7.74 | 2.08 | 0.014% | 5,884 |
| Actix Web | 8 | 6 | 74,979 | 10.45 | 17.21 | 3.64 | 0.067% | 5,358 |

## Where 400,000/s accumulated

The Akashi-only runs use depth 8. They are separate from rate selection. At this rate, 20 seconds yields eight million measured requests per placement, below the client's ten-million-sample limit. The 5-second trial preceded the screens at a host load average of 33.9. The 20-second trial followed them at 86.6.

In 20 seconds, each placement scheduled eight million measured requests. The backlog grew at every snapshot, ending at 4.17 million and 3.57 million requests. Both runs took about 19.5 more seconds to drain. Across requests at or above p99.9, waiting for a free pipeline slot accounted for 94.38% and 99.94% of elapsed time. This locates the queue at the client. Server progress, client scheduling and the per-socket limit can all affect when a slot becomes free.

The backlog snapshots count measured requests at the quarter boundaries. Unreleased work still waits for the pacing thread. Queued work has been released but has not started its write. At most 512 requests can be in flight. The last table adds up the intervals for the same requests at or above each trial's p99.9. **Wait for socket credit** runs from release until a prior reply frees a slot. **Dispatch** covers the remaining delay before the write. **Response** includes the write, server work, network and client read.

| Seconds | CPU | Full/s | CPU ns/req | p99 ms | p99.9 ms | Release p99.9 ms | From send p99.9 ms | Drain ms |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 14 | 371,051 | 1,314 | 1,197.28 | 1,226.49 | 100.69 | 13.50 | 468.11 |
| 5 | 6 | 386,169 | 1,325 | 403.15 | 430.96 | 29.60 | 8.87 | 214.90 |
| 20 | 14 | 207,245 | 1,694 | 19,399.95 | 19,559.12 | 1,750.86 | 15.47 | 19,531.82 |
| 20 | 6 | 207,467 | 1,627 | 19,480.64 | 19,565.34 | 160.36 | 16.80 | 19,488.44 |

| Seconds | CPU | Pending at 25% | 50% | 75% | End | Unreleased at end | Queued at end | In flight at end |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 14 | 174,424 | 282,346 | 444,666 | 331,043 | 817 | 329,718 | 508 |
| 5 | 6 | 6,063 | 81,888 | 106,255 | 100,273 | 0 | 99,761 | 512 |
| 20 | 14 | 1,050,596 | 2,046,835 | 3,130,213 | 4,168,375 | 437,445 | 3,730,418 | 512 |
| 20 | 6 | 929,370 | 1,755,368 | 2,655,018 | 3,573,371 | 0 | 3,572,859 | 512 |

| Seconds | CPU | Tail requests | Release | Wait for socket credit | Dispatch | Response |
|---:|---:|---:|---:|---:|---:|---:|
| 5 | 14 | 2,000 | 0.034% | 99.860% | 0.003% | 0.103% |
| 5 | 6 | 2,000 | 0.251% | 99.427% | 0.003% | 0.319% |
| 20 | 14 | 8,000 | 5.613% | 94.380% | 0.000% | 0.006% |
| 20 | 6 | 8,000 | 0.050% | 99.943% | 0.000% | 0.006% |

## Does a deeper pipeline help?

Depth 16 delivered higher full-run throughput and lower p99.9 than depth 8 in all four comparisons matched by CPU and round. It also used less server CPU per request. However, the server spent less time waiting for CPU in all four comparisons, and even at depth 16 the best p99.9 was 992 ms. Increasing the limit alone did not sustain 400,000/s here.

The next test should alternate depths on dedicated server and load-generator cores and count requests per server read and write. That would help separate batching gains from scheduling delays before changing the Akashi event loop.

The [serial diagnostic](../sustained_pressure.py) runs one placement at a time at 400,000/s. It reverses the order of depths 8 and 16 for each CPU on the second pass. Linux schedstat covers the single server thread around the client run. Runnable wait measures time waiting to be scheduled. It excludes time asleep waiting for I/O. These [eight additional trials](pressure.json) use five seconds of measured arrivals after a one-second warmup. The serial measurements do not affect the search.

| Round | CPU | Depth | Full/s | p99.9 ms | Release p99.9 ms | CPU ns/req | Runnable wait ms | Pending | Credit wait in tail |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 14 | 8 | 263,295 | 3,240.37 | 135.35 | 1,728 | 3,210.2 | 44.10% | 99.91% |
| 1 | 14 | 16 | 359,847 | 992.37 | 78.62 | 1,533 | 1,579.4 | 14.96% | 99.17% |
| 1 | 6 | 16 | 312,559 | 1,775.89 | 240.89 | 1,486 | 2,586.1 | 24.27% | 99.72% |
| 1 | 6 | 8 | 267,600 | 3,017.74 | 55.37 | 1,612 | 3,352.6 | 43.15% | 99.72% |
| 2 | 6 | 8 | 268,380 | 2,984.46 | 28.33 | 1,640 | 3,154.6 | 41.00% | 99.78% |
| 2 | 6 | 16 | 340,257 | 1,196.06 | 16.75 | 1,387 | 2,495.7 | 18.48% | 99.57% |
| 2 | 14 | 16 | 307,749 | 2,329.58 | 24.75 | 1,446 | 3,039.2 | 34.07% | 99.86% |
| 2 | 14 | 8 | 263,009 | 3,200.56 | 85.10 | 1,656 | 3,463.1 | 40.12% | 99.95% |

## Reproduce

Use the [test prerequisites](../../README.md#tests) and Linux taskset. For different CPU placements, pass two `--group SERVER CLIENTS` options to the runner. Use a fresh output path to start over. Reusing a compatible file resumes from the last validated pair.

```sh
set -eu
out=$(mktemp -d)
make sustained ARGS="--out $out/trials.json"
python3 -B bench/sustained_report.py "$out/trials.json" --chart "$out/grid.svg"
python3 -B bench/sustained_pressure.py "$out/trials.json" --out "$out/pressure.json"
```
