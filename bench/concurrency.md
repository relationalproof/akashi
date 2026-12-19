# JSON POST at 64, 128 and 256 connections

[Akashi 1102397](https://github.com/relationalproof/akashi/commit/1102397d2858af866e8ce9ece2513daed4c92f1e) ran with one worker. Hono 5.0.3 used @hono/node-server 2.1.13 on Node.js v26.13.1 and the native server on Bun 1.5.0. Actix Web 4.24.2 used one HTTP worker. Axum 0.8.9 and Ohkami 0.24.10 ran in release mode with single-threaded Tokio 1.54.1 and serde_json 1.0.157.

The client verified the status and body of 19,897,690 measured requests over 108 trials. Each server ran on CPU 5 and the client ran on CPUs 8-13. Each trial used 1000 ms of warmup and 2000 ms of measurement. Server order rotated across 6 rounds.

The table shows medians and the observed ranges of throughput and p99 across rounds. Each connection had one outstanding request. The last two columns count rounds where the server had the highest throughput or lowest p99 at that connection count. Ties count for every leader. Servers ran sequentially, so load can vary within a round.

| Connections | Server | Requests/s | Requests/s range | p50 (µs) | p99 (µs) | p99 range (µs) | Top throughput | Lowest p99 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 64 | Akashi | 147,062.0 | 113,805.0–174,500.0 | 420.4 | 1,707.6 | 641.0–2,959.2 | 3 | 2 |
| 64 | Ohkami | 137,840.0 | 81,793.5–186,321.0 | 454.9 | 1,952.4 | 478.0–6,237.5 | 2 | 1 |
| 64 | Axum | 127,299.2 | 116,646.5–136,260.0 | 469.7 | 1,199.2 | 921.2–1,337.4 | 1 | 3 |
| 64 | Actix Web | 107,316.2 | 68,531.0–140,458.5 | 607.4 | 1,347.7 | 693.3–5,128.6 | 0 | 0 |
| 64 | Hono-Bun | 66,977.8 | 53,347.5–117,745.0 | 851.8 | 3,170.1 | 1,078.8–4,298.3 | 0 | 0 |
| 64 | Hono-Node | 64,037.5 | 33,065.0–82,137.5 | 884.1 | 2,211.8 | 1,297.8–5,869.1 | 0 | 0 |
| 128 | Akashi | 93,515.0 | 80,814.5–145,308.0 | 994.5 | 8,857.7 | 1,740.7–13,709.5 | 4 | 2 |
| 128 | Ohkami | 84,241.2 | 76,398.5–182,945.5 | 1129.2 | 7,848.4 | 911.1–13,280.9 | 2 | 1 |
| 128 | Axum | 84,124.8 | 58,588.0–142,484.0 | 1413.1 | 4,636.4 | 1,191.7–8,419.8 | 0 | 2 |
| 128 | Actix Web | 80,679.8 | 51,552.5–92,249.0 | 1390.3 | 7,311.4 | 5,319.8–12,441.5 | 0 | 0 |
| 128 | Hono-Bun | 55,399.2 | 30,065.5–88,203.5 | 2041.8 | 6,972.8 | 2,529.5–10,470.8 | 0 | 1 |
| 128 | Hono-Node | 29,465.2 | 26,911.0–46,633.0 | 3752.5 | 12,075.8 | 6,480.0–18,175.2 | 0 | 0 |
| 256 | Akashi | 131,543.2 | 108,062.5–153,686.0 | 1934.5 | 4,416.3 | 2,608.1–8,464.3 | 4 | 2 |
| 256 | Ohkami | 118,679.2 | 87,982.5–169,437.0 | 2040.3 | 6,930.0 | 2,438.6–13,358.4 | 2 | 2 |
| 256 | Actix Web | 90,602.8 | 63,326.0–138,491.5 | 2832.0 | 5,113.1 | 2,489.1–13,085.9 | 0 | 1 |
| 256 | Hono-Bun | 73,368.2 | 27,162.5–93,769.5 | 3369.9 | 7,476.6 | 4,589.2–29,792.1 | 0 | 0 |
| 256 | Axum | 69,681.2 | 57,645.0–111,381.0 | 3494.5 | 9,452.3 | 3,349.8–11,861.2 | 0 | 1 |
| 256 | Hono-Node | 38,864.5 | 33,812.0–62,205.5 | 6504.3 | 12,242.8 | 6,841.2–16,906.3 | 0 | 0 |

Other processes shared the host. One-minute load averages at trial start ranged from 21.2 to 66.8.

## Tail latency and connection activity

Each server ran once in every position at each connection count per six rounds. The three connection counts ran in all six orders. Each request used one persistent connection. The p99.9 column is the median of the trial percentiles. The final columns show the smallest and largest request counts completed by any one connection during a measured interval across all trials for that row.

| Connections | Server | p99.9 (µs) | Fewest requests | Most requests |
|---:|---|---:|---:|---:|
| 64 | Akashi | 3,990.0 | 3,385 | 5,503 |
| 64 | Ohkami | 4,434.7 | 2,324 | 5,834 |
| 64 | Axum | 2,569.8 | 3,620 | 4,276 |
| 64 | Actix Web | 2,437.7 | 1,986 | 4,405 |
| 64 | Hono-Bun | 6,103.4 | 1,616 | 3,688 |
| 64 | Hono-Node | 5,074.5 | 1,003 | 2,577 |
| 128 | Akashi | 18,091.0 | 1,032 | 2,314 |
| 128 | Ohkami | 14,755.8 | 1,051 | 2,861 |
| 128 | Axum | 9,220.5 | 865 | 2,230 |
| 128 | Actix Web | 12,847.9 | 754 | 1,560 |
| 128 | Hono-Bun | 10,678.2 | 447 | 1,391 |
| 128 | Hono-Node | 27,441.4 | 404 | 745 |
| 256 | Akashi | 10,650.9 | 789 | 1,215 |
| 256 | Ohkami | 11,341.3 | 620 | 1,358 |
| 256 | Actix Web | 9,280.8 | 459 | 1,083 |
| 256 | Hono-Bun | 10,911.0 | 195 | 735 |
| 256 | Axum | 17,654.9 | 429 | 875 |
| 256 | Hono-Node | 23,619.4 | 241 | 487 |

[Workload and limitations](../README.md#validated-json-post-requests) · [Raw trials](concurrency.json)
