# Where the Rason server's p99.9 time went

At 256 connections on loopback, the two load clients saw different delays. Go spent 87.0% of the combined time of its slowest 0.1% of requests in the two client-side intervals at the end of a request. Rust spent 49.4% there. HTTP parsing, routing, JSON processing and response encoding together accounted for about 0.01% of this group's elapsed time with either client.

Four workers roughly doubled paired throughput compared with one worker, but increased paired p99.9 with both clients. The example still defaults to one worker. Choose the worker count using both throughput and tail measurements on the deployment host.

## Request intervals

The [phase probe](../phases.py) builds a temporary instrumented copy of the Rason example. The [Go client](../load.go) and [Rust client](../client/src/main.rs) alternate which goes first in six rounds on the same server build. The server runs on CPU 5 and clients on CPUs 8–13. Each trial warms up for 300 ms and measures for one second. The clients check every response on the [standard JSON POST mix](../posts.py). The [recorded aggregates](phases.json) contain 1,508,668 requests.

| Client | Group | Requests | To poll | In batch | Read | Dispatch | Write | Until first read | Receive |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Go | All | 769,882 | 67.37% | 10.45% | 0.05% | 0.04% | 0.26% | 17.27% | 4.57% |
| Go | ≥ p99 | 7,702 | 14.94% | 2.05% | 0.01% | 0.01% | 0.05% | 50.85% | 32.10% |
| Go | ≥ p99.9 | 773 | 11.53% | 1.45% | 0.01% | 0.01% | 0.04% | 34.33% | 52.63% |
| Rust | All | 738,786 | 82.03% | 11.49% | 0.05% | 0.04% | 0.27% | 6.10% | 0.02% |
| Rust | ≥ p99 | 7,390 | 51.77% | 8.75% | 0.02% | 0.02% | 0.13% | 39.06% | 0.24% |
| Rust | ≥ p99.9 | 742 | 42.09% | 8.36% | 0.02% | 0.01% | 0.07% | 48.97% | 0.47% |

The table divides the sum of each interval by the sum of request times for that group. The p99 and p99.9 groups include ties at each trial's own cutoff. Intervals on different connections overlap. Each percentage measures elapsed request time. It does not measure CPU usage or predict a change in the percentile.

- **To poll** starts immediately before the client sends a request and ends when the server returns from epoll. It includes the send, any wait for earlier batches, and scheduling.
- **In batch** ends when the server starts reading this connection. **Read** ends when it has received the request. **Dispatch** includes parsing, routing, validation and response generation.
- **Write** ends at the earlier of the server's return from writing and the client's first read. This avoids double counting overlapping I/O. **Until first read** ends at the first observation in the client. Go uses a buffered one-byte peek. Rust timestamps the first successful read before parsing headers.
- **Receive** ends after the full body has been read. These last two intervals can include kernel delivery, task scheduling, buffering, parsing and interruptions. They cannot identify when the first byte reached the kernel.

The probe joins by TCP source port and per-connection request ordinal. It excludes warmup and the last exchange crossing the deadline. It checks event counts, clock ordering and the sum of durations. The extra clock reads, tracing buffers and Go peek may affect timing. The comparisons below use ordinary server builds and load clients without tracing.

## CPU placement on loopback

The [placement runner](../placement.py) checks the host's Linux L3 sharing and hardware thread lists. Each pair keeps the server on the same core and changes the load client between six physical cores outside and inside the server's L3 group. Client and server never share a physical core. Swapping which group runs the server makes each client pool serve both roles. The eight rounds balance client and server order and reverse the placement order each round.

These experiments run on a shared AMD Ryzen AI Max+ 395 host with two 32 MiB L3 groups. Affinity constrains these processes without reserving CPUs. Core load, scheduling and communication costs can all change with placement. This is a loopback measurement. It cannot establish how remote clients behave or isolate the effect of the cache alone.

Across the two runs, throughput rose in all 64 pairs when the load client shared the server's L3 group. Rust p99.9 fell in 29 of 32 pairs, with median paired reductions of 25.6–38.3% across the four server cores. Go p99.9 fell in 16 of 32 pairs. Keep placement consistent when comparing frameworks and check tail results with both clients.

The following tables use separate 300 ms warmups and one-second measurement windows. Each has 256 persistent connections and one request outstanding per connection. The first two numeric columns show medians across trials. The percentage is the median of within-round changes. Its sign can differ from the change between the column medians. Higher throughput and lower times count as improvements.

### First run

[Server CPUs 5 and 14](placement.json) use client pools 0–4 plus 6 and 8–13. This single-worker server matches the [poc.15 binary](../single/parity.json).

6,945,273 responses across 64 trials. Host load ranged from 49.1 to 66.1.

| Server and client | Separate L3 | Shared L3 | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU 5, Go req/s | 33,748.50 | 34,716.00 | +16.7% | 8/8 |
| CPU 5, Go CPU ns/req | 6,336.57 | 5,477.59 | -13.4% | 8/8 |
| CPU 5, Go p99 µs | 17,812.30 | 17,617.05 | -12.6% | 6/8 |
| CPU 5, Go p99.9 µs | 21,784.96 | 21,040.56 | -12.8% | 4/8 |
| CPU 5, Rust req/s | 34,014.00 | 58,507.00 | +99.8% | 8/8 |
| CPU 5, Rust CPU ns/req | 6,962.75 | 4,452.19 | -38.0% | 8/8 |
| CPU 5, Rust p99 µs | 14,011.24 | 11,047.29 | -29.0% | 8/8 |
| CPU 5, Rust p99.9 µs | 16,284.31 | 12,558.87 | -29.2% | 8/8 |
| CPU 14, Go req/s | 76,981.50 | 123,912.00 | +62.7% | 8/8 |
| CPU 14, Go CPU ns/req | 5,975.63 | 3,593.13 | -41.1% | 8/8 |
| CPU 14, Go p99 µs | 12,783.53 | 13,691.27 | +3.4% | 3/8 |
| CPU 14, Go p99.9 µs | 20,446.36 | 20,749.65 | +13.3% | 4/8 |
| CPU 14, Rust req/s | 80,015.50 | 170,967.50 | +119.2% | 8/8 |
| CPU 14, Rust CPU ns/req | 5,768.39 | 2,905.47 | -49.2% | 8/8 |
| CPU 14, Rust p99 µs | 7,824.74 | 5,290.50 | -33.5% | 8/8 |
| CPU 14, Rust p99.9 µs | 10,434.99 | 8,640.45 | -37.8% | 7/8 |

### Repeat with different cores

[Server CPUs 13 and 6](repeat.json) use client pools 8–12 plus 14 and 0–5. The server now accepts a worker argument and still runs with one worker. The repeat starts on the other L3 group.

10,469,409 responses across 64 trials. Host load ranged from 44.6 to 70.0.

| Server and client | Separate L3 | Shared L3 | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU 13, Go req/s | 106,116.00 | 200,374.00 | +86.4% | 8/8 |
| CPU 13, Go CPU ns/req | 5,326.47 | 2,993.46 | -40.9% | 8/8 |
| CPU 13, Go p99 µs | 11,497.31 | 8,730.33 | -11.8% | 5/8 |
| CPU 13, Go p99.9 µs | 20,427.74 | 15,747.30 | +0.9% | 4/8 |
| CPU 13, Rust req/s | 113,380.00 | 238,864.00 | +111.2% | 8/8 |
| CPU 13, Rust CPU ns/req | 5,168.52 | 2,717.01 | -48.2% | 8/8 |
| CPU 13, Rust p99 µs | 6,044.66 | 3,109.16 | -44.7% | 8/8 |
| CPU 13, Rust p99.9 µs | 10,834.85 | 6,137.19 | -38.3% | 7/8 |
| CPU 6, Go req/s | 79,391.50 | 154,113.50 | +75.9% | 8/8 |
| CPU 6, Go CPU ns/req | 6,047.91 | 3,413.62 | -38.8% | 8/8 |
| CPU 6, Go p99 µs | 13,281.73 | 11,483.80 | -3.2% | 4/8 |
| CPU 6, Go p99.9 µs | 22,840.52 | 22,031.66 | -1.7% | 4/8 |
| CPU 6, Rust req/s | 114,854.50 | 263,296.00 | +119.4% | 8/8 |
| CPU 6, Rust CPU ns/req | 5,062.74 | 2,425.96 | -50.4% | 8/8 |
| CPU 6, Rust p99 µs | 5,061.93 | 3,022.61 | -38.4% | 8/8 |
| CPU 6, Rust p99.9 µs | 8,603.20 | 5,754.05 | -25.6% | 7/8 |

## Worker scaling

The [worker experiment](workers.json) restricts the server to CPUs 2–5 and clients to CPUs 8–13. Each of the six worker and client combinations occupies each time slot twice over 12 rounds. Workers share the CPU set. Linux assigns incoming connections to listeners with SO_REUSEPORT. The [runner](../worker_costs.py) verifies the number of server threads and sums their CPU times from Linux schedstat before dividing by completed requests.

10,153,042 responses across 72 trials. Host load ranged from 56.4 to 71.9.

| Server and client | 1 worker | More workers | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 2 workers, Go req/s | 84,081.50 | 130,317.00 | +73.7% | 12/12 |
| 2 workers, Go CPU ns/req | 5,764.90 | 5,431.60 | -5.1% | 11/12 |
| 2 workers, Go p99 µs | 9,836.27 | 13,782.22 | +35.8% | 0/12 |
| 2 workers, Go p99.9 µs | 16,973.59 | 21,213.07 | +38.6% | 1/12 |
| 4 workers, Go req/s | 84,081.50 | 141,637.00 | +113.1% | 11/12 |
| 4 workers, Go CPU ns/req | 5,764.90 | 5,699.94 | -3.3% | 8/12 |
| 4 workers, Go p99 µs | 9,836.27 | 13,882.96 | +40.0% | 4/12 |
| 4 workers, Go p99.9 µs | 16,973.59 | 22,528.92 | +48.3% | 4/12 |
| 2 workers, Rust req/s | 94,583.00 | 144,330.50 | +52.4% | 11/12 |
| 2 workers, Rust CPU ns/req | 5,489.21 | 5,203.52 | -3.4% | 8/12 |
| 2 workers, Rust p99 µs | 6,752.36 | 6,738.64 | +1.1% | 5/12 |
| 2 workers, Rust p99.9 µs | 10,003.74 | 11,470.50 | +6.7% | 5/12 |
| 4 workers, Rust req/s | 94,583.00 | 189,566.00 | +104.0% | 11/12 |
| 4 workers, Rust CPU ns/req | 5,489.21 | 5,290.50 | -2.2% | 8/12 |
| 4 workers, Rust p99 µs | 6,752.36 | 6,973.88 | +5.1% | 5/12 |
| 4 workers, Rust p99.9 µs | 10,003.74 | 12,268.28 | +16.9% | 4/12 |

This is a closed-loop experiment. With one outstanding request per socket, faster completions result in more requests arriving. The experiment measures tail latency at fixed concurrency. It does not compare latency at a fixed request rate. The multi-worker figures are separate from the single-core framework rankings.

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux perf and the CPU topology above. On another host, pass two `--group SERVER CLIENTS` arguments matching its topology. Run the [report checker](../latency_report.py) on each file.

```sh
make rust-client rason-check
out=$(mktemp -d)
make phases ARGS="--both --rason --rounds 6 --clients 256 --out $out/phases.json"
make placement ARGS="--group 5 0-4,6 --group 14 8-13 --out $out/placement.json"
make placement ARGS="--group 13 8-12,14 --group 6 0-5 --out $out/repeat.json"
make worker-costs ARGS="--out $out/workers.json"
for file in "$out"/*.json; do python3 -B bench/latency_report.py "$file"; done
```

For the original phase and first placement builds, use [commit 45354c2](https://github.com/relationalproof/akashi/tree/45354c2) before the worker flag was added. Rebuilding a temporary probe can change its digest. Both placement runs, the worker run and the phase capture used the same Go and Rust load client binaries.
