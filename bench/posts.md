# Validated JSON POST benchmark

[Akashi 7943849](https://github.com/relationalproof/akashi/commit/7943849bbd8a08bd03cd3b1f03da2a56ec59e3c9) ran with one worker. Hono 5.0.3 used @hono/node-server 2.1.13 on Node.js v26.13.1 and the native server on Bun 1.5.0. Axum 0.8.9 and Ohkami 0.24.10 ran in release mode with single-threaded Tokio 1.54.1 and serde_json 1.0.157.

The client verified the status and body of 7,047,099 measured requests over 50 trials. Each server ran on CPU 5 and the client ran on CPUs 8-13. Each trial used 1000 ms of warmup and 2000 ms of measurement. Server order rotated across 5 rounds.

The table shows medians across rounds and the observed throughput range. Each connection had one outstanding request.

| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) |
|---:|---|---:|---:|---:|---:|
| 1 | Ohkami | 44,032.5 | 36,234.5–67,241.0 | 15.8 | 46.3 |
| 1 | Akashi | 42,119.0 | 29,413.5–67,235.0 | 15.6 | 73.7 |
| 1 | Axum | 39,666.5 | 35,268.5–57,803.5 | 17.9 | 60.3 |
| 1 | Hono-Bun | 33,752.5 | 24,928.0–54,890.5 | 20.5 | 121.3 |
| 1 | Hono-Node | 20,337.5 | 18,102.5–46,885.0 | 23.3 | 1069.3 |
| 16 | Axum | 127,792.0 | 73,471.5–159,383.5 | 101.7 | 271.1 |
| 16 | Akashi | 98,273.0 | 76,300.5–146,450.0 | 100.1 | 2198.2 |
| 16 | Ohkami | 96,820.5 | 79,494.5–173,250.0 | 86.1 | 1593.0 |
| 16 | Hono-Bun | 89,116.5 | 63,404.5–125,763.5 | 126.9 | 764.1 |
| 16 | Hono-Node | 75,885.0 | 36,654.0–80,732.5 | 188.0 | 475.1 |

Other processes shared the host. One-minute load averages at trial start ranged from 16.6 to 29.6.

[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials](posts.json)
