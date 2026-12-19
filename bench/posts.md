# Validated JSON POST benchmark

[Akashi 1079e32](https://github.com/relationalproof/akashi/commit/1079e32e2f03e05993ec51ca373d6f8eaff250f2) ran with one worker. Hono 5.0.3 used @hono/node-server 2.1.13 on Node.js v26.13.1 and the native server on Bun 1.5.0. Actix Web 4.24.2 used one HTTP worker. Axum 0.8.9 and Ohkami 0.24.10 ran in release mode with single-threaded Tokio 1.54.1 and serde_json 1.0.157.

The client verified the status and body of 10,161,500 measured requests over 72 trials. Each server ran on CPU 5 and the client ran on CPUs 8-13. Each trial used 1000 ms of warmup and 2000 ms of measurement. Server order rotated across 6 rounds.

The table shows medians across rounds and the observed throughput range. Each connection had one outstanding request. The last two columns count rounds where the server had the highest throughput or lowest p99 at that connection count. Ties count for every leader. Servers ran sequentially, so load can vary within a round.

| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) | Top throughput | Lowest p99 |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | Axum | 45,638.5 | 36,304.5–58,729.0 | 19.4 | 56.5 | 2 | 1 |
| 1 | Akashi | 44,681.5 | 37,124.0–52,074.5 | 18.3 | 59.0 | 1 | 0 |
| 1 | Actix Web | 43,727.5 | 29,623.0–50,935.0 | 20.4 | 51.0 | 1 | 2 |
| 1 | Ohkami | 40,829.5 | 37,623.5–59,545.5 | 19.0 | 77.9 | 2 | 3 |
| 1 | Hono-Bun | 33,854.2 | 28,179.5–48,918.0 | 22.8 | 132.0 | 0 | 0 |
| 1 | Hono-Node | 30,615.2 | 16,563.5–41,757.5 | 27.0 | 180.4 | 0 | 0 |
| 16 | Ohkami | 110,977.0 | 96,795.5–172,048.0 | 106.4 | 1204.6 | 3 | 0 |
| 16 | Akashi | 110,601.0 | 92,302.5–145,822.0 | 100.4 | 1441.2 | 3 | 1 |
| 16 | Axum | 109,654.8 | 84,830.5–137,703.0 | 124.9 | 753.8 | 0 | 1 |
| 16 | Actix Web | 108,809.0 | 86,762.5–140,683.0 | 145.6 | 413.9 | 0 | 3 |
| 16 | Hono-Bun | 89,273.8 | 54,580.5–114,785.5 | 169.6 | 523.8 | 0 | 1 |
| 16 | Hono-Node | 65,464.5 | 39,186.5–73,025.5 | 220.1 | 651.1 | 0 | 0 |

Other processes shared the host. One-minute load averages at trial start ranged from 25.9 to 50.0.

[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials](posts.json)
