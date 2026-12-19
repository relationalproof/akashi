# HTTP/1.1 pipelining on one server CPU

**Akashi had the highest throughput in all 21 rounds of the main comparison.** Its median rose from 192,961 requests/s with one outstanding POST per connection to 723,217 at depth 32. At depth 16 the server used the least CPU per request, 873 ns. The p99 for the whole batch rose from 1.37 ms at depth 1 to 3.89 ms at depth 32.

These results cover a busy Linux loopback host, 32 persistent sockets and a client that deliberately pipelines. A sequential client cannot assume the same throughput. Greater depth also increases the amount of work in flight. The [previous write study](../writes/README.md) waited for one response before sending the next request on that socket.

## Workload and controls

- Each trial runs a fresh process on CPU 14. The [Rust load client](../client/src/pipeline.rs) uses six Tokio I/O threads on CPUs 8–13. The server CPU is shared by all threads of that server. Other host processes can also use these CPUs.
- Each client connection sends a prebuilt batch with one write_all, then reads and checks every HTTP/1.1 response in order. The [four JSON POSTs](../posts.py) include Unicode, a 1 KiB title and a schema error. The client checks status, Content-Length framing, persistence and exact body bytes. Response headers and total bytes vary by server.
- A 400 ms warmup uses separate connections to the same server. The measurement opens 32 fresh connections, starts them together and runs for at least one second. Each socket finishes its last batch and a complete four-case cycle. Throughput divides all measured responses by elapsed time from the start barrier through the final response. Batch p99 runs from the beginning of the client write through validation of the last response in that batch.
- CPU time comes from the Linux process CPU clock across all server threads around the measured client invocation. This includes connection setup and any teardown within the interval. Each table reports medians of individual trial metrics. The depth multiplier divides two throughput medians. Fastest rounds count the highest throughput within each rotation.
- The [untimed strace run](../pipeline_io.py) uses a separate connection for each depth and server. It counts positive-byte socket calls for that TCP pair and reconciles both directions against the wire byte counts. Retries and EOF reads are excluded. Socket calls do not measure TCP packet counts.

## Framework comparison

The [timed trials](trials.json) use Akashi's Rason example, Hono on Node and Bun, Axum and Ohkami. Axum-ND uses the same Axum executable with TCP_NODELAY enabled. Akashi enables this option by default. At depth 4 Axum went from 3,188 to 119,503 requests/s with the option enabled. Socket configuration clearly matters for this workload.

Each preflight cell counts complete responses to an entire batch on three independent connections with different starting cases. Depth 2 is a compatibility check. Only servers passing all three probes at a given depth enter its rotation. Each eligible server takes each position once. Ohkami 0.24.10 on the pinned Tokio setup completed only the first response on each deeper probe. The client timed out waiting for the second response at depths 2 and 4 after one second and observed connection resets at depths 16 and 32. We left those cells unranked.

The [socket traces](io.json) show how the Akashi worker amortizes writes. At depth 16 one batch carries 6,312 request bytes and fits in a single 8 KiB read. The decoder appends complete responses into one output vector. At depth 32 the 12,624-byte batch spans two reads and two sends in this trace. The 128 replies totaled 50,432 bytes on Akashi, 55,168 on Axum and Hono-Bun, and 61,184 on Hono-Node.

16,415,408 checked responses in 111 timed trials. Host load ranged from 70.3 to 125.2.

| Server | Depth 1 | Depth 2 | Depth 4 | Depth 16 | Depth 32 |
|---|---:|---:|---:|---:|---:|
| Akashi | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Axum | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Axum-ND | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Hono-Bun | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Hono-Node | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Ohkami | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 |

### Timed results

| Depth | Server | Requests/s | vs. depth 1 | CPU ns/request | Batch p99 µs | Fastest rounds |
|---:|---|---:|---:|---:|---:|---:|
| 1 | Akashi | 192,961 | 1.00× | 2,463 | 1,373.4 | 6/6 |
| 1 | Ohkami | 157,161 | 1.00× | 3,137 | 1,520.3 | 0/6 |
| 1 | Axum-ND | 105,527 | 1.00× | 4,912 | 1,713.7 | 0/6 |
| 1 | Axum | 96,459 | 1.00× | 5,081 | 2,129.8 | 0/6 |
| 1 | Hono-Bun | 55,616 | 1.00× | 10,114 | 2,787.1 | 0/6 |
| 1 | Hono-Node | 16,737 | 1.00× | 41,902 | 13,054.1 | 0/6 |
| 4 | Akashi | 379,804 | 1.97× | 1,199 | 2,196.3 | 5/5 |
| 4 | Axum-ND | 119,503 | 1.13× | 4,493 | 3,058.0 | 0/5 |
| 4 | Hono-Bun | 65,085 | 1.17× | 10,107 | 5,642.8 | 0/5 |
| 4 | Hono-Node | 22,684 | 1.36× | 33,257 | 36,687.3 | 0/5 |
| 4 | Axum | 3,188 | 0.03× | 6,255 | 44,489.3 | 0/5 |
| 16 | Akashi | 643,251 | 3.33× | 873 | 3,301.0 | 5/5 |
| 16 | Axum-ND | 120,703 | 1.14× | 4,543 | 7,794.2 | 0/5 |
| 16 | Hono-Bun | 69,510 | 1.25× | 9,386 | 14,651.1 | 0/5 |
| 16 | Hono-Node | 24,289 | 1.45× | 30,921 | 99,333.8 | 0/5 |
| 16 | Axum | 12,634 | 0.13× | 4,453 | 46,788.5 | 0/5 |
| 32 | Akashi | 723,217 | 3.75× | 890 | 3,886.3 | 5/5 |
| 32 | Axum-ND | 123,782 | 1.17× | 4,541 | 18,027.9 | 0/5 |
| 32 | Hono-Bun | 62,674 | 1.13× | 9,856 | 31,157.0 | 0/5 |
| 32 | Axum | 25,022 | 0.26× | 3,610 | 45,138.6 | 0/5 |
| 32 | Hono-Node | 23,738 | 1.42× | 30,132 | 208,641.3 | 0/5 |

### Successful socket calls per request

128 requests on a single connection per server and depth. Each cell shows reads / writes.

| Server | Depth 1 | Depth 4 | Depth 16 | Depth 32 |
|---|---:|---:|---:|---:|
| Akashi | 1.0000 / 1.0000 | 0.2500 / 0.2500 | 0.0625 / 0.0625 | 0.0625 / 0.0625 |
| Axum | 1.0078 / 1.0000 | 0.2578 / 1.0000 | 0.0703 / 1.0000 | 0.0391 / 1.0000 |
| Axum-ND | 1.0078 / 1.0000 | 0.2578 / 1.0000 | 0.0703 / 1.0000 | 0.0391 / 1.0000 |
| Hono-Bun | 1.0000 / 1.0000 | 0.2500 / 1.0000 | 0.0625 / 1.0000 | 0.0312 / 1.0000 |
| Hono-Node | 1.0000 / 1.0000 | 0.2500 / 1.0000 | 0.0625 / 1.0000 | 0.0312 / 1.0000 |
| Ohkami | 1.0000 / 1.0000 | — | — | — |

## Axum with Hyper flush aggregation

The [second sweep](flush.json) runs the same Axum handler with Hyper 1.12.0's HTTP/1 builder. Both configurations use the same executable and enable TCP_NODELAY. The only difference between Axum-Off and Axum-On is the experimental pipeline_flush option. Both run alongside the original Akashi executable. All six server orders appear at each depth. The [separate syscall counts](flush-io.json) use the same byte reconciliation as the first sweep. Host load changed between sweeps, so compare the three entries within each depth here.

At depth 16, enabling aggregation brought Axum from 169,536 to 342,371 requests/s. Akashi reached 821,987 requests/s in the same sweep, 2.40 times the aggregated Axum median. Both used eight writes for 128 responses in the socket trace. At depth 32 Axum used just four writes and Akashi used eight. Fewer writes alone cannot explain the throughput difference.

24,439,632 checked responses in 72 timed trials. Host load ranged from 51.4 to 65.6.

| Server | Depth 1 | Depth 2 | Depth 4 | Depth 16 | Depth 32 |
|---|---:|---:|---:|---:|---:|
| Akashi | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Axum-Off | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Axum-On | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |

### Timed results

| Depth | Server | Requests/s | vs. depth 1 | CPU ns/request | Batch p99 µs | Fastest rounds |
|---:|---|---:|---:|---:|---:|---:|
| 1 | Akashi | 228,128 | 1.00× | 2,459 | 1,120.6 | 6/6 |
| 1 | Axum-On | 128,352 | 1.00× | 4,530 | 1,637.8 | 0/6 |
| 1 | Axum-Off | 127,176 | 1.00× | 4,541 | 1,682.1 | 0/6 |
| 4 | Akashi | 485,339 | 2.13× | 1,170 | 1,783.2 | 6/6 |
| 4 | Axum-On | 261,878 | 2.04× | 2,951 | 2,012.7 | 0/6 |
| 4 | Axum-Off | 141,393 | 1.11× | 4,334 | 2,888.8 | 0/6 |
| 16 | Akashi | 821,987 | 3.60× | 882 | 2,784.5 | 6/6 |
| 16 | Axum-On | 342,371 | 2.67× | 2,559 | 3,704.5 | 0/6 |
| 16 | Axum-Off | 169,536 | 1.33× | 4,162 | 7,339.8 | 0/6 |
| 32 | Akashi | 819,092 | 3.59× | 871 | 3,885.9 | 6/6 |
| 32 | Axum-On | 335,680 | 2.62× | 2,694 | 6,855.2 | 0/6 |
| 32 | Axum-Off | 150,972 | 1.19× | 4,429 | 16,168.9 | 0/6 |

### Successful socket calls per request

128 requests on a single connection per server and depth. Each cell shows reads / writes.

| Server | Depth 1 | Depth 4 | Depth 16 | Depth 32 |
|---|---:|---:|---:|---:|
| Akashi | 1.0000 / 1.0000 | 0.2500 / 0.2500 | 0.0625 / 0.0625 | 0.0625 / 0.0625 |
| Axum-Off | 1.0000 / 1.0000 | 0.2500 / 1.0000 | 0.0625 / 1.0000 | 0.0391 / 1.0000 |
| Axum-On | 1.0000 / 1.0000 | 0.2500 / 0.2500 | 0.0625 / 0.0625 | 0.0391 / 0.0312 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux taskset, and strace with TCP endpoint decoding and --kill-on-exit support. The captured traces used strace 7.3. The tracer runs only on the local benchmark servers it launches. Timed runs work without strace. Select disjoint physical cores available on your host. The tables use [per-trial data](trials.json) and executable hashes. The original comparison predates the additional Hyper modes, so rebuilding the Axum binary at a later commit can change its hash.

```sh
set -eu
out=$(mktemp -d)
make pipeline ARGS="--out $out/trials.json"
make pipeline ARGS="--flush --out $out/flush.json"
for run in trials flush; do
    python3 -B bench/pipeline_io.py --trials "$out/$run.json" --out "$out/$run-io.json"
    python3 -B bench/pipeline_report.py "$out/$run.json" "$out/$run-io.json"
done
```
