# Scheduling JSON requests and server workers

Giving the pacing thread its own CPU improved scheduled p99.9 in **7 of 32 pairs**. We kept the shared client pool as the default. On a busy host, a thread restricted to one CPU cannot move to another core when that CPU is busy.

With four workers sharing a CPU pool, median paired p99.9 fell 8.3% at 30,000 scheduled requests per second and 27.1% at 90,000, relative to one worker. Four workers improved p99.9 in five of eight pairs at each rate. Server CPU time per request increased in all 16 pairs. Pinning those four workers to individual CPUs raised paired p99.9 by 26.0% at the lower rate and lowered it by 15.3% at the higher rate. The Rason example continues to default to one worker.

At 90,000, the one-worker trials spent 72.2% of the slowest requests' elapsed time waiting for an earlier response on the same socket. With four pooled workers this share was 34.0%. The paired p99.9 measured from the socket write rose 1.2%. The improvement in scheduled latency at this rate includes time queued before sending. The fraction finishing past the window also rose from 0.03% to 0.11%.

## Measurement

Each trial uses 256 persistent loopback connections, 300 ms of warmup and one second of scheduled [JSON POST requests](../posts.py). The [Rust client](../client/src/paced.rs) validates every response and drains all arrivals. Scheduled time starts at the intended arrival, even if the client sends late. **Past end** counts measured requests completed at or after the window boundary. See the [original protocol](../paced/README.md#how-to-read-the-results) for percentile definitions.

The client now records four consecutive intervals for each request. At each trial's p99.9 cutoff we select every request at or above it, including ties. The breakdown divides the summed time in each interval by the summed duration of those same requests across rounds.

- **Release** runs from the intended arrival until the pacing thread reaches that slot.
- **Busy socket** covers any further time until the preceding response on this connection finishes. This includes a preceding warmup response when applicable.
- **Dispatch** covers the remaining time until the client starts the socket write, including queue operations and Tokio scheduling.
- **Response** runs from the start of that write through reading the full response. Both processes, their scheduling and the kernel contribute to this interval.

The percentages describe elapsed time across overlapping requests. They cannot identify server CPU time or predict how far a percentile would move after an optimization. The release, send lag and from-send percentiles use all measured requests, so they can come from different samples.

For paired comparisons the two absolute columns show separate medians. The paired change is the median of within-round ratios minus one. They can differ in direction. Lower values count as improvements. Host load is the one-minute load average at trial start. CPU masks restrict where these processes run. Other processes can still use those CPUs.

## Pacing thread placement

The [runner](../paced.py) uses one Akashi Rason worker. In **shared** trials all six client threads can run on all six client cores. In **split** trials one core handles releases and the other five run the five Tokio workers. The client reads the Linux affinity masks for every thread before warmup. Each of the two placement orders runs twice with each rate order over eight rounds.

On CPU 14 the split layout reduced paired release p99.9 at both rates. On CPU 6 release p99.9 rose at both rates. Scheduled p99.9 increased in all four median paired comparisons. The client and server shared one L3 group in each run, with a different group for the repeat.

### Server on CPU 14

[Raw trials](pairs.json) on client CPUs 8–13. The split layout uses CPU 8 for releases.

640,000 measured responses in 32 trials. Host load ranged from 9.5 to 19.9.

#### 10,000 scheduled requests per second

| Metric | Shared | Split | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| p50 µs | 30.19 | 29.98 | +4.4% | 3/8 |
| p99 µs | 1,326.22 | 1,219.99 | +20.4% | 3/8 |
| p99.9 µs | 2,047.55 | 1,980.31 | +19.8% | 1/8 |
| Release p99.9 µs | 674.46 | 522.71 | -24.4% | 5/8 |
| Send lag p99.9 µs | 1,754.85 | 1,653.55 | +24.5% | 2/8 |
| From send p99.9 µs | 1,603.65 | 1,580.49 | +12.9% | 2/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| shared | 80 | 10.9% | 0.0% | 26.2% | 63.0% |
| split | 80 | 22.3% | 0.0% | 25.3% | 52.4% |

#### 30,000 scheduled requests per second

| Metric | Shared | Split | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| p50 µs | 21.99 | 37.39 | +3.3% | 4/8 |
| p99 µs | 2,054.27 | 1,661.28 | +6.5% | 3/8 |
| p99.9 µs | 3,124.32 | 2,808.19 | +9.8% | 3/8 |
| Release p99.9 µs | 1,170.62 | 556.70 | -71.0% | 6/8 |
| Send lag p99.9 µs | 2,236.21 | 1,912.55 | -6.9% | 5/8 |
| From send p99.9 µs | 2,625.45 | 2,134.09 | +7.9% | 3/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| shared | 240 | 6.8% | 0.0% | 29.1% | 64.1% |
| split | 240 | 23.8% | 0.0% | 32.3% | 43.9% |

### Server on CPU 6

[Raw trials](repeat.json) on client CPUs 0–5. The split layout uses CPU 0 for releases.

640,000 measured responses in 32 trials. Host load ranged from 20.9 to 42.7.

#### 10,000 scheduled requests per second

| Metric | Shared | Split | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| p50 µs | 27.60 | 33.64 | +13.3% | 0/8 |
| p99 µs | 1,847.16 | 2,074.08 | +46.2% | 3/8 |
| p99.9 µs | 2,800.32 | 3,953.44 | +36.1% | 1/8 |
| Release p99.9 µs | 2,009.05 | 2,818.36 | +49.3% | 3/8 |
| Send lag p99.9 µs | 2,348.86 | 3,647.16 | +53.9% | 1/8 |
| From send p99.9 µs | 1,766.78 | 1,951.93 | +22.0% | 3/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| shared | 80 | 52.1% | 0.0% | 23.5% | 24.4% |
| split | 80 | 59.7% | 0.0% | 30.3% | 10.0% |

#### 30,000 scheduled requests per second

| Metric | Shared | Split | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| p50 µs | 25.95 | 26.24 | +5.3% | 3/8 |
| p99 µs | 2,266.11 | 4,575.76 | +53.9% | 3/8 |
| p99.9 µs | 4,779.66 | 7,250.55 | +32.7% | 2/8 |
| Release p99.9 µs | 2,880.42 | 5,257.82 | +40.2% | 3/8 |
| Send lag p99.9 µs | 4,308.40 | 6,967.78 | +41.5% | 3/8 |
| From send p99.9 µs | 3,024.48 | 3,268.52 | +22.8% | 3/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| shared | 240 | 46.2% | 0.0% | 23.5% | 30.3% |
| split | 240 | 24.4% | 14.8% | 12.4% | 48.4% |

## Six servers with a separate pacing CPU

[Raw trials](servers.json) use CPU 14 for each server, CPU 8 for releases and CPUs 9–13 for I/O. The six rounds rotate server order at both rates. Times are medians of per-trial percentiles in microseconds. Wins count the lowest scheduled p99.9 in each round.

Akashi led by median scheduled p99.9 at 10,000 requests per second (2.96 ms), winning four rounds. At 30,000, Axum led at 3.71 ms and Akashi followed at 3.82 ms. The lead changed across rounds. For Akashi, release and client dispatch together accounted for about 61% and 50% of the elapsed time of the slowest 0.1% at the two rates. At 30,000, the largest interval for both Hono runtimes was waiting for an earlier response on the same connection. These aggregates include trials with substantial backlogs.

1,440,000 measured responses in 72 trials. Host load ranged from 29.5 to 49.1.

#### 10,000 scheduled requests per second

| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Akashi | 39.2 | 2,004.7 | 2,961.2 | 1,740.5 | 2,185.6 | 2,805.6 | 0.03% | 4/6 |
| Actix Web | 55.0 | 2,186.6 | 3,768.3 | 1,268.5 | 2,575.7 | 2,669.4 | 0.03% | 1/6 |
| Ohkami | 35.3 | 2,561.6 | 3,779.5 | 1,629.1 | 2,078.7 | 2,273.6 | 0.02% | 0/6 |
| Axum | 69.2 | 2,413.8 | 3,821.0 | 2,369.1 | 2,778.7 | 3,017.8 | 0.07% | 0/6 |
| Hono-Bun | 62.5 | 3,464.8 | 5,337.8 | 1,972.4 | 2,568.0 | 4,036.9 | 0.03% | 1/6 |
| Hono-Node | 498.2 | 74,837.8 | 118,556.7 | 839.7 | 106,464.4 | 20,317.3 | 18.12% | 0/6 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 60 | 48.5% | 0.0% | 12.7% | 38.8% |
| Hono-Node | 60 | 0.0% | 98.7% | 0.0% | 1.3% |
| Hono-Bun | 60 | 14.7% | 0.0% | 9.9% | 75.3% |
| Axum | 60 | 34.8% | 0.0% | 16.6% | 48.6% |
| Ohkami | 60 | 41.5% | 0.0% | 15.2% | 43.3% |
| Actix Web | 60 | 37.6% | 0.0% | 22.3% | 40.1% |

#### 30,000 scheduled requests per second

| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Axum | 107.0 | 2,575.7 | 3,708.8 | 1,806.5 | 2,248.7 | 3,307.0 | 0.01% | 2/6 |
| Akashi | 29.6 | 2,641.2 | 3,824.4 | 941.2 | 2,350.5 | 2,655.3 | 0.06% | 1/6 |
| Actix Web | 58.0 | 2,958.3 | 4,047.0 | 2,943.1 | 3,285.1 | 2,460.8 | 0.07% | 2/6 |
| Ohkami | 50.0 | 3,026.6 | 4,217.9 | 3,019.3 | 3,664.4 | 2,278.0 | 0.05% | 0/6 |
| Hono-Bun | 394.0 | 5,767.8 | 8,944.8 | 313.7 | 3,898.4 | 8,927.4 | 5.77% | 1/6 |
| Hono-Node | 274,333.7 | 421,925.3 | 475,861.6 | 4,503.8 | 467,333.2 | 71,674.1 | 33.03% | 0/6 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 180 | 29.3% | 0.0% | 20.9% | 49.8% |
| Hono-Node | 180 | 0.0% | 98.9% | 0.0% | 1.1% |
| Hono-Bun | 180 | 0.5% | 90.1% | 0.3% | 9.1% |
| Axum | 180 | 30.2% | 0.0% | 12.6% | 57.2% |
| Ohkami | 180 | 59.8% | 0.0% | 16.3% | 23.8% |
| Actix Web | 180 | 51.5% | 0.0% | 8.9% | 39.6% |

## Scheduled load with multiple workers

The [worker runner](../paced_workers.py) compares one, two and four Rason workers sharing CPUs 2–5. The fourth configuration pins each of four workers to a different CPU in that pool. The [recorded trials](workers.json) use the same client and server binaries as the placement experiment. All client threads share CPUs 8–13. This matches the CPU pools of the [earlier worker test](../latency/README.md#worker-scaling), which sent a new request whenever the previous response finished.

Here we hold the offered rate constant to see what changes when adding workers. The 90,000 request rate probes higher load. Each mode occupies each position twice over eight rounds at each rate. The runner checks the thread count and CPU masks and sums Linux schedstat CPU time across all server workers over the client process lifetime. The CPU divisor includes warmup and measured requests. The drain column measures how long after the end of the window the last response finished.

3,840,000 measured responses in 64 trials. Host load ranged from 36.3 to 45.2.

#### 30,000 scheduled requests per second

| Change | Baseline | Alternative | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| one → two, CPU ns/request | 7,912.05 | 8,459.69 | +7.0% | 0/8 |
| one → two, p50 µs | 33.42 | 30.30 | -12.2% | 5/8 |
| one → two, p99 µs | 2,229.56 | 2,264.64 | +8.3% | 3/8 |
| one → two, p99.9 µs | 3,293.56 | 3,525.06 | +16.9% | 3/8 |
| one → two, From send p99.9 µs | 2,585.88 | 2,766.84 | +1.4% | 4/8 |
| one → four, CPU ns/request | 7,912.05 | 9,129.60 | +14.0% | 0/8 |
| one → four, p50 µs | 33.42 | 31.12 | -8.1% | 6/8 |
| one → four, p99 µs | 2,229.56 | 1,875.13 | -13.2% | 6/8 |
| one → four, p99.9 µs | 3,293.56 | 2,873.91 | -8.3% | 5/8 |
| one → four, From send p99.9 µs | 2,585.88 | 2,400.61 | -17.2% | 6/8 |
| four → pinned, CPU ns/request | 9,129.60 | 9,790.46 | +14.2% | 0/8 |
| four → pinned, p50 µs | 31.12 | 37.45 | +9.2% | 2/8 |
| four → pinned, p99 µs | 1,875.13 | 2,100.11 | +10.9% | 2/8 |
| four → pinned, p99.9 µs | 2,873.91 | 4,050.09 | +26.0% | 3/8 |
| four → pinned, From send p99.9 µs | 2,400.61 | 2,613.04 | +12.8% | 3/8 |

| Server | Past end | Median drain (ms) |
|---|---:|---:|
| one | 0.02% | 0.38 |
| two | 0.02% | 0.07 |
| four | 0.01% | 0.13 |
| pinned | 0.01% | 0.30 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| one | 240 | 22.1% | 0.0% | 29.2% | 48.7% |
| two | 240 | 18.4% | 0.0% | 28.8% | 52.8% |
| four | 240 | 3.1% | 0.0% | 33.1% | 63.8% |
| pinned | 240 | 27.6% | 0.0% | 35.9% | 36.6% |

#### 90,000 scheduled requests per second

| Change | Baseline | Alternative | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| one → two, CPU ns/request | 5,745.40 | 6,350.78 | +12.4% | 0/8 |
| one → two, p50 µs | 211.89 | 33.30 | +11.3% | 4/8 |
| one → two, p99 µs | 6,990.22 | 3,471.87 | -17.7% | 5/8 |
| one → two, p99.9 µs | 10,576.17 | 6,044.78 | -19.1% | 5/8 |
| one → two, From send p99.9 µs | 4,434.73 | 4,227.51 | -6.2% | 6/8 |
| one → four, CPU ns/request | 5,745.40 | 6,818.25 | +21.2% | 0/8 |
| one → four, p50 µs | 211.89 | 48.59 | +5.9% | 3/8 |
| one → four, p99 µs | 6,990.22 | 3,524.21 | -39.5% | 5/8 |
| one → four, p99.9 µs | 10,576.17 | 6,035.72 | -27.1% | 5/8 |
| one → four, From send p99.9 µs | 4,434.73 | 3,993.04 | +1.2% | 4/8 |
| four → pinned, CPU ns/request | 6,818.25 | 6,786.58 | -0.4% | 4/8 |
| four → pinned, p50 µs | 48.59 | 34.31 | -19.2% | 5/8 |
| four → pinned, p99 µs | 3,524.21 | 4,159.64 | -16.6% | 5/8 |
| four → pinned, p99.9 µs | 6,035.72 | 8,280.26 | -15.3% | 6/8 |
| four → pinned, From send p99.9 µs | 3,993.04 | 2,902.40 | -8.8% | 6/8 |

| Server | Past end | Median drain (ms) |
|---|---:|---:|
| one | 0.03% | 0.76 |
| two | 0.35% | 1.02 |
| four | 0.11% | 0.96 |
| pinned | 0.20% | 0.85 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| one | 720 | 7.8% | 72.2% | 7.8% | 12.2% |
| two | 720 | 6.2% | 62.6% | 6.6% | 24.5% |
| four | 720 | 24.4% | 34.0% | 13.4% | 28.2% |
| pinned | 720 | 18.9% | 45.0% | 18.7% | 17.4% |

## Reproduce

Install the [test dependencies](../../README.md#tests) and Linux `taskset`. The experiments read `/proc` and Linux CPU topology. Adjust CPU numbers for the host and keep server and client physical cores distinct. Choose the pacing CPU from the client pool.

```sh
out=$(mktemp -d)
make paced ARGS="--pacer-cpu 8 --compare-pacer --out $out/pairs.json"
make paced ARGS="--cpu 6 --clients-cpu 0-5 --pacer-cpu 0 --compare-pacer --out $out/repeat.json"
make paced ARGS="--pacer-cpu 8 --out $out/servers.json"
make paced-workers ARGS="--out $out/workers.json"
for file in "$out"/*.json; do python3 -B bench/paced_report.py "$file"; done
```
