# Akashi, Hono, and Axum benchmarks

The benchmark ran on a shared AMD RYZEN AI MAX+ 395 w/ Radeon 8060S host running Linux 7.2.15-1-omarchy. Each server ran on CPU 5 and the Go client ran on CPUs 8-13. Other workloads were active. Check the throughput ranges when comparing servers.

Akashi used Rattle with O3 and one worker. We tested Hono 5.0.3 on Node v26.13.1 with @hono/node-server 2.1.13 and on Bun 1.5.0 with its native server. Axum 0.8.9 used a single-threaded Tokio runtime. The build tools were cargo 1.99.1 (5f94df478 2026-08-27) and go version go1.27.3 linux/amd64.

## HTTP/1.1 keep-alive

Each configuration ran for 4 rounds with a 750 ms warmup and a 1250 ms measurement window. The client checked the status and body of all 7,706,039 measured GET requests. Each connection had one outstanding request. The table shows medians of the per-round metrics and the full throughput range.

Overlapping routes put `/users/me`, `/users/:id`, and `/users/*` under the same prefix. Disjoint routes use `/me`, `/users/:id`, and `/files/*`. Both workloads include 404 responses.

| Routes | Connections | Server | Req/s | Req/s range | p50 μs | p99 μs |
|---|---:|---|---:|---:|---:|---:|
| Disjoint | 1 | Akashi | 59,721 | 45,562–77,926 | 13.7 | 26.3 |
| Disjoint | 1 | Hono-Node | 58,464 | 37,416–61,782 | 15.4 | 26.6 |
| Disjoint | 1 | Axum | 51,921 | 40,872–65,094 | 15.1 | 40.6 |
| Disjoint | 1 | Hono-Bun | 49,212 | 38,378–68,190 | 15.7 | 40.2 |
| Disjoint | 16 | Akashi | 156,902 | 116,974–228,184 | 73.9 | 676.6 |
| Disjoint | 16 | Axum | 123,172 | 97,876–196,878 | 91.3 | 1110.9 |
| Disjoint | 16 | Hono-Node | 119,927 | 66,310–136,794 | 119.8 | 289.4 |
| Disjoint | 16 | Hono-Bun | 108,446 | 84,214–157,952 | 100.5 | 1120.1 |
| Overlapping | 1 | Akashi | 71,721 | 46,707–77,756 | 13.0 | 22.2 |
| Overlapping | 1 | Axum | 66,260 | 48,200–74,069 | 14.4 | 21.9 |
| Overlapping | 1 | Hono-Bun | 64,524 | 39,823–69,311 | 14.6 | 24.3 |
| Overlapping | 1 | Hono-Node | 42,358 | 22,864–59,875 | 17.8 | 149.5 |
| Overlapping | 16 | Akashi | 187,444 | 98,403–226,414 | 69.5 | 287.3 |
| Overlapping | 16 | Axum | 182,365 | 80,338–194,054 | 83.7 | 149.8 |
| Overlapping | 16 | Hono-Bun | 168,240 | 69,100–173,104 | 89.1 | 194.1 |
| Overlapping | 16 | Hono-Node | 83,400 | 49,231–127,028 | 136.5 | 1152.1 |

## Router lookup time

Each round measured 4,000,000 lookups. Values are median nanoseconds per lookup. Akashi returns the first match. Hono can collect several matches for middleware. Axum participates only in the HTTP comparison.

| Routes | Akashi | Hono-Node | Hono-Bun |
|---|---:|---:|---:|
| Overlapping | 4.84 | 493.73 | 169.97 |
| Disjoint | 8.99 | 40.77 | 39.16 |

## Akashi lookup time by exact route count

| Routes | Build μs | Linear ns/lookup | Radix ns/lookup |
|---:|---:|---:|---:|
| 10 | 3.11 | 13.87 | 10.71 |
| 100 | 11.24 | 137.16 | 13.81 |
| 1,000 | 93.77 | 1,031.45 | 17.22 |
| 10,000 | 1,030.63 | 8,042.68 | 20.65 |

[Method and limitations](../README.md#benchmarks) · [HTTP and router trials](comparison.json) · [Scaling trials](scale.json)
