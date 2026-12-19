# Validated JSON POST benchmark

[Akashi f2e679a](https://github.com/relationalproof/akashi/commit/f2e679a2f61e2375eeecdcd758c562f0ddbbdfa2) ran with one worker. Hono 5.0.3 used @hono/node-server 2.1.13 on Node.js v26.13.1 and the native server on Bun 1.5.0. Actix Web 4.24.2 used one HTTP worker. Axum 0.8.9 and Ohkami 0.24.10 ran in release mode with single-threaded Tokio 1.54.1 and serde_json 1.0.157.

The client verified the status and body of 5,856,872 measured requests over 72 trials. Each server ran on CPU 5 and the client ran on CPUs 8-13. Each trial used 1000 ms of warmup and 2000 ms of measurement. Server order rotated across 6 rounds.

The table shows medians and the observed ranges of throughput and p99 across rounds. Each connection had one outstanding request. The last two columns count rounds where the server had the highest throughput or lowest p99 at that connection count. Ties count for every leader. Servers ran sequentially, so load can vary within a round.

| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) | p99 range (µs) | Top throughput | Lowest p99 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | Akashi | 36,373.5 | 24,192.0–45,831.5 | 19.9 | 120.1 | 73.8–810.5 | 4 | 4 |
| 1 | Axum | 30,890.5 | 24,397.5–38,679.5 | 21.3 | 299.7 | 109.0–682.8 | 1 | 1 |
| 1 | Ohkami | 28,820.2 | 20,573.0–37,912.0 | 21.0 | 510.0 | 207.8–1,045.6 | 0 | 0 |
| 1 | Actix Web | 27,677.8 | 22,676.0–31,833.5 | 23.7 | 337.2 | 188.4–1,050.9 | 0 | 0 |
| 1 | Hono-Bun | 23,604.8 | 18,181.5–31,027.0 | 28.3 | 472.9 | 169.3–1,056.1 | 1 | 1 |
| 1 | Hono-Node | 16,537.8 | 9,478.0–23,069.0 | 37.1 | 890.2 | 385.1–1,526.0 | 0 | 0 |
| 16 | Akashi | 66,231.8 | 36,724.5–127,198.0 | 102.6 | 2,613.4 | 733.9–3,283.3 | 4 | 4 |
| 16 | Axum | 61,573.8 | 32,399.0–68,329.5 | 136.4 | 2,671.6 | 2,344.3–3,866.9 | 2 | 2 |
| 16 | Actix Web | 59,821.8 | 25,233.5–78,601.0 | 143.1 | 2,643.9 | 1,423.8–4,683.4 | 0 | 0 |
| 16 | Ohkami | 58,784.2 | 37,789.5–99,499.0 | 110.9 | 2,728.9 | 1,551.6–3,575.1 | 0 | 0 |
| 16 | Hono-Bun | 43,301.0 | 23,333.5–46,222.5 | 194.3 | 2,816.4 | 2,699.9–4,872.5 | 0 | 0 |
| 16 | Hono-Node | 30,068.5 | 13,202.0–57,525.5 | 297.1 | 3,296.9 | 1,052.1–10,140.3 | 0 | 0 |

Other processes shared the host. One-minute load averages at trial start ranged from 47.1 to 82.3.

[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials](posts.json)
