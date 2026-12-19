# JSON POST latency at a fixed offered rate

Akashi had the lowest median p50 and p99 of six servers at both offered rates in both runs. The p99.9 lead changed hands. At 10,000 scheduled requests per second, Axum led on CPU 14 and Akashi led on CPU 6. At 30,000, Akashi led on CPU 14 and Ohkami led on CPU 6. Akashi recorded the lowest p99.9 in 8 of 24 rounds across the four comparisons.

At 30,000 scheduled requests per second on CPU 14, Akashi's median p99.9 was 3.70 ms and Hono on Bun's was 9.14 ms. Hono on Node.js accumulated a backlog, with 39.43% of responses completing after the window. On CPU 6 the corresponding p99.9 values were 3.25 ms and 4.61 ms, and 19.76% of Hono on Node.js responses finished after the window.

## How to read the results

The [Rust client](../client/src/paced.rs) schedules a fixed number of requests at equal intervals. A server slowdown can delay a send, but cannot reduce the number of samples. The client drains all scheduled work and verifies every HTTP status and response body. A missing or incorrect response fails the run.

- **p50, p99 and p99.9** measure time from the scheduled arrival through reading the full response body. This includes any delay before sending.
- **Release** measures how late the pacing thread was when it reached a slot. It can fall behind if it loses CPU time. When that happens, it releases overdue work in order.
- **Send lag** measures time from the scheduled arrival to the start of the socket write. It includes release delay, Tokio scheduling and any wait for the previous response on that connection.
- **From send** starts just before the write and ends after the full body is read. It includes both client and server work and loopback transport.
- **Past end** is the fraction of measured responses that completed at or after the end of the one-second window, pooled over rounds. A request scheduled near the boundary may cross it even on an idle system. Large fractions indicate a backlog. The raw data also gives the time needed to drain it.

The six-server tables show microseconds. Each time is the median of six per-trial percentiles. The client sorts each trial and takes the sample at zero-based index `floor(p × count)`. Different percentiles can come from different requests, so their components cannot be added or subtracted to reconstruct server time. Wins count rounds with the lowest scheduled p99.9 at the same offered rate.

## Six servers

Each trial starts a fresh single-core server, checks the [JSON contract](../posts.py) and connects 256 persistent HTTP/1.1 sockets. Akashi uses the [Rason example](../../examples/rason/src/main.rt) with one worker. Each test schedules 300 ms of warmup followed by one second of measured arrivals. Work scheduled during warmup can still delay later requests. Every socket has at most one request in flight. The pacing thread and five Tokio workers share six physical cores.

The client uses a monotonic clock and computes each deadline from the start of the run to avoid cumulative rounding error. It assigns consecutive arrivals to sockets round-robin and cycles through four payloads in the same order across all servers. With 256 sockets each socket repeats one payload. The [runner](../paced.py) alternates which rate comes first. For each rate, each server occupies every position once and follows every other server once within rounds.

Both runs used the same binaries on a shared Linux host. Client and server cores share an L3 cache within each run. The repeat uses the other L3 group. CPU affinity does not reserve cores. Delays on the pacing thread can reach milliseconds and change the actual spacing of writes. These loopback trials measure the entire system under a scheduled workload. They cannot establish a stable ranking for other hosts, network paths or traffic patterns.

### Server on CPU 14

[Raw trials](servers.json) with client CPUs 8–13.

1,440,000 measured responses in 72 trials. Host load ranged from 46.0 to 65.9.

#### 10,000 scheduled requests per second

| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Axum | 38.2 | 2,212.8 | 3,395.5 | 2,362.0 | 2,608.6 | 2,664.4 | 0.02% | 2/6 |
| Akashi | 31.7 | 1,925.6 | 3,593.1 | 1,429.7 | 2,055.5 | 3,356.8 | 0.02% | 1/6 |
| Ohkami | 33.3 | 2,143.9 | 3,598.3 | 2,817.3 | 3,466.6 | 2,115.4 | 0.13% | 2/6 |
| Actix Web | 35.9 | 1,967.4 | 4,246.7 | 2,134.9 | 3,392.0 | 2,860.4 | 0.01% | 1/6 |
| Hono-Bun | 42.7 | 2,497.5 | 4,862.0 | 1,669.3 | 2,121.1 | 2,850.4 | 0.02% | 0/6 |
| Hono-Node | 143.5 | 8,481.6 | 28,689.8 | 2,165.1 | 22,211.6 | 9,760.9 | 0.01% | 0/6 |

#### 30,000 scheduled requests per second

| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Akashi | 26.8 | 2,451.9 | 3,702.2 | 1,799.0 | 3,027.6 | 2,583.3 | 0.01% | 3/6 |
| Axum | 33.9 | 5,039.3 | 8,021.7 | 2,254.4 | 4,507.8 | 5,566.8 | 0.07% | 1/6 |
| Actix Web | 32.4 | 3,985.2 | 8,919.0 | 3,056.1 | 4,613.7 | 3,820.8 | 0.04% | 1/6 |
| Hono-Bun | 108.6 | 7,190.3 | 9,144.8 | 1,971.7 | 4,387.2 | 8,354.9 | 0.02% | 1/6 |
| Ohkami | 26.9 | 6,374.7 | 12,178.9 | 4,520.2 | 5,330.5 | 9,293.3 | 0.01% | 0/6 |
| Hono-Node | 339,305.4 | 597,153.8 | 626,146.9 | 3,228.8 | 617,715.6 | 60,651.2 | 39.43% | 0/6 |

### Server on CPU 6

[Raw trials](repeat.json) with client CPUs 0–5.

1,440,000 measured responses in 72 trials. Host load ranged from 41.8 to 61.0.

#### 10,000 scheduled requests per second

| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Akashi | 28.9 | 1,342.1 | 2,077.5 | 1,111.0 | 1,769.1 | 1,719.0 | 0.01% | 3/6 |
| Ohkami | 31.5 | 1,562.8 | 2,628.2 | 865.3 | 1,840.8 | 2,063.2 | 0.01% | 0/6 |
| Axum | 37.2 | 1,731.0 | 2,820.7 | 756.4 | 1,822.3 | 1,795.4 | 0.01% | 2/6 |
| Actix Web | 35.6 | 1,645.0 | 3,588.0 | 1,569.7 | 2,520.8 | 2,475.0 | 0.04% | 1/6 |
| Hono-Bun | 41.6 | 2,380.7 | 4,888.2 | 2,386.2 | 3,287.1 | 2,619.9 | 0.03% | 0/6 |
| Hono-Node | 67.7 | 7,529.8 | 10,607.3 | 894.8 | 2,012.0 | 9,558.7 | 4.41% | 0/6 |

#### 30,000 scheduled requests per second

| Server | p50 | p99 | p99.9 | Release p99.9 | Send lag p99.9 | From send p99.9 | Past end | p99.9 wins |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Ohkami | 24.8 | 1,840.5 | 2,580.0 | 1,276.4 | 1,918.9 | 2,119.2 | 0.00% | 2/6 |
| Actix Web | 29.2 | 2,006.1 | 2,948.6 | 1,146.5 | 2,131.9 | 2,637.4 | 0.04% | 2/6 |
| Akashi | 22.5 | 1,507.8 | 3,249.1 | 1,036.3 | 1,616.1 | 2,951.2 | 0.00% | 1/6 |
| Axum | 37.2 | 2,444.5 | 3,620.5 | 1,347.4 | 2,250.4 | 2,784.7 | 0.01% | 0/6 |
| Hono-Bun | 32.2 | 2,371.1 | 4,608.3 | 909.8 | 2,129.2 | 4,218.5 | 0.04% | 1/6 |
| Hono-Node | 90,717.5 | 317,174.1 | 365,806.2 | 1,769.6 | 359,793.3 | 73,294.7 | 19.76% | 0/6 |

## Rechecking epoll before sleeping

We kept the default blocking wait. After a batch of events the [experimental loop](../repoll.py) checks for new work up to eight times with a zero timeout. It stops on the first event or error and otherwise returns to the usual blocking wait. The intent was to avoid a sleep and wakeup when new data arrives just after a batch. The candidate matched the native CLI on [14,922 HTTP responses](parity.json).

The rechecks increased paired CPU time per request at both rates and lowered scheduled p99.9 in only three of eight pairs at each rate. At 10,000 requests per second, release p99.9 also rose substantially. The observed latency difference includes client scheduling noise.

[Paired trials](repoll.json) used CPU 14 for each server and CPUs 8–13 for the client. Over eight rounds each combination of rate order and binary order occurs twice. The first two numeric columns are separate medians. Paired changes use the median of the candidate-to-default ratios within rounds. These summaries can differ in direction. CPU time comes from Linux schedstat for the single server thread across the client process lifetime, including connection setup, warmup and drain. The divisor includes both warmup and measured requests.

640,000 measured responses in 32 trials. Host load ranged from 56.4 to 61.0.

#### 10,000 scheduled requests per second

| Metric | Default | Recheck | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 10,105.69 | 10,641.74 | +5.6% | 2/8 |
| p50 µs | 33.49 | 33.13 | -1.4% | 5/8 |
| p99 µs | 1,617.67 | 2,724.27 | +72.7% | 2/8 |
| p99.9 µs | 2,554.98 | 5,168.14 | +104.2% | 3/8 |
| Release p99.9 µs | 1,866.21 | 4,102.65 | +59.9% | 3/8 |
| Send lag p99.9 µs | 2,426.20 | 4,494.45 | +58.8% | 3/8 |
| From send p99.9 µs | 1,850.95 | 2,317.78 | +20.6% | 2/8 |

#### 30,000 scheduled requests per second

| Metric | Default | Recheck | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 7,462.06 | 7,538.87 | +4.1% | 2/8 |
| p50 µs | 26.63 | 27.14 | +2.8% | 3/8 |
| p99 µs | 3,093.53 | 2,592.44 | -7.6% | 4/8 |
| p99.9 µs | 5,710.84 | 4,929.34 | +2.9% | 3/8 |
| Release p99.9 µs | 3,320.94 | 2,187.51 | -36.4% | 5/8 |
| Send lag p99.9 µs | 5,403.18 | 3,336.28 | -12.9% | 4/8 |
| From send p99.9 µs | 2,976.30 | 2,367.51 | +1.7% | 4/8 |

## Reproduce

Use the [test dependencies](../../README.md#tests) and Linux `taskset`. Choose distinct physical cores available on the host. Keep the same affinity for both binaries in paired runs. The temporary builder may produce a different executable digest on a rebuild.

```sh
out=$(mktemp -d)
make paced ARGS="--out $out/servers.json"
python3 -B bench/repoll.py --attempts 8 --out "$out"
AKASHI_TEST_BINARY="$out/akashi_cli" python3 tests/runtime.py Runtime
make build
python3 -B bench/depth.py "$out/rason_server"
make paced ARGS="--candidate $out/rason_server --out $out/repoll.json"
make paced ARGS="--cpu 6 --clients-cpu 0-5 --out $out/repeat.json"
for file in "$out"/*.json; do python3 -B bench/paced_report.py "$file"; done
```

To change the offered load, pass two increasing rates with `--rates 10000 30000`. Each window must contain a whole number of requests at each rate. Use multiples of six rounds for the six-server comparison and multiples of four for a paired run.
