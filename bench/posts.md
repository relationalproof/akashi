# Validated JSON POST benchmark

[Akashi 005af48](https://github.com/relationalproof/akashi/commit/005af480a8294672443b47a1136a6d1a2bce1c63) ran with one worker. Hono 5.0.3 used @hono/node-server 2.1.13 on Node.js v26.13.1 and the native server on Bun 1.5.0. Actix Web 4.24.2 used one HTTP worker. Axum 0.8.9 and Ohkami 0.24.10 ran in release mode with single-threaded Tokio 1.54.1 and serde_json 1.0.157.

The client verified the status and body of 12,368,555 measured requests over 72 trials. Each server ran on CPU 5 and the client ran on CPUs 8-13. Each trial used 1000 ms of warmup and 2000 ms of measurement. Server order rotated across 6 rounds.

The table shows medians across rounds and the observed throughput range. Each connection had one outstanding request. The last two columns count rounds where the server had the highest throughput or lowest p99 at that connection count. Ties count for every leader. Servers ran sequentially, so load can vary within a round.

| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) | Top throughput | Lowest p99 |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | Akashi | 60,867.8 | 52,898.5–68,907.5 | 15.4 | 28.8 | 5 | 4 |
| 1 | Ohkami | 55,762.0 | 37,563.0–68,848.0 | 16.6 | 35.9 | 1 | 2 |
| 1 | Actix Web | 48,538.5 | 41,431.0–60,785.5 | 19.4 | 36.3 | 0 | 0 |
| 1 | Axum | 46,052.5 | 32,211.0–60,873.0 | 19.4 | 50.8 | 0 | 0 |
| 1 | Hono-Node | 34,060.8 | 18,826.5–46,756.5 | 25.2 | 94.7 | 0 | 0 |
| 1 | Hono-Bun | 33,866.2 | 25,702.0–52,157.5 | 24.1 | 129.8 | 0 | 0 |
| 16 | Akashi | 167,164.5 | 118,619.5–191,879.5 | 90.6 | 213.0 | 3 | 0 |
| 16 | Ohkami | 164,897.5 | 144,931.0–190,076.5 | 95.4 | 157.3 | 3 | 5 |
| 16 | Axum | 141,195.2 | 102,114.0–160,680.5 | 104.0 | 177.8 | 0 | 0 |
| 16 | Actix Web | 123,784.0 | 81,653.5–148,281.0 | 124.1 | 184.4 | 0 | 1 |
| 16 | Hono-Bun | 102,431.5 | 60,115.0–107,908.5 | 137.4 | 492.3 | 0 | 0 |
| 16 | Hono-Node | 76,004.8 | 44,005.5–84,043.0 | 191.9 | 484.5 | 0 | 0 |

Other processes shared the host. One-minute load averages at trial start ranged from 14.1 to 29.0.

[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials](posts.json)
