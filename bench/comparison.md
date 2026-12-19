# Akashi, Hono, and Axum benchmarks

The benchmark ran on a shared AMD RYZEN AI MAX+ 395 w/ Radeon 8060S host running Linux 7.2.15-1-omarchy. Each server ran on CPU 5 and the Go client ran on CPUs 8-13. Other workloads were active. Check the throughput ranges when comparing servers.

Akashi used Rattle with O3 and one worker. We tested Hono 5.0.3 on Node v26.13.1 with @hono/node-server 2.1.13 and on Bun 1.5.0 with its native server. Axum 0.8.9 used a single-threaded Tokio runtime. The build tools were cargo 1.99.1 (5f94df478 2026-08-27) and go version go1.27.3 linux/amd64.

## HTTP/1.1 keep-alive

Each configuration ran for 4 rounds with a 750 ms warmup and a 1250 ms measurement window. The client checked the status and body of all 4,145,455 measured GET requests. Each connection had one outstanding request. The table shows medians of the per-round metrics and the full throughput range.

Overlapping routes put `/users/me`, `/users/:id`, and `/users/*` under the same prefix. Disjoint routes use `/me`, `/users/:id`, and `/files/*`. Both workloads include 404 responses.

| Routes | Connections | Server | Req/s | Req/s range | p50 μs | p99 μs |
|---|---:|---|---:|---:|---:|---:|
| Disjoint | 1 | Akashi | 35,813 | 34,283–37,341 | 19.2 | 128.5 |
| Disjoint | 1 | Axum | 35,699 | 30,716–37,680 | 21.2 | 135.2 |
| Disjoint | 1 | Hono-Bun | 29,193 | 28,654–33,310 | 22.5 | 304.9 |
| Disjoint | 1 | Hono-Node | 24,911 | 23,070–26,609 | 25.6 | 374.8 |
| Disjoint | 16 | Akashi | 86,170 | 80,533–89,956 | 88.5 | 2095.5 |
| Disjoint | 16 | Axum | 79,312 | 76,014–112,357 | 104.2 | 2130.1 |
| Disjoint | 16 | Hono-Bun | 72,806 | 66,306–78,634 | 120.4 | 2428.8 |
| Disjoint | 16 | Hono-Node | 48,782 | 42,842–60,248 | 179.3 | 2471.3 |
| Overlapping | 1 | Akashi | 38,121 | 33,588–40,697 | 18.8 | 121.5 |
| Overlapping | 1 | Axum | 33,367 | 27,981–36,605 | 22.0 | 122.1 |
| Overlapping | 1 | Hono-Bun | 27,154 | 24,253–29,510 | 24.8 | 293.3 |
| Overlapping | 1 | Hono-Node | 22,620 | 21,163–31,810 | 27.6 | 498.2 |
| Overlapping | 16 | Akashi | 84,707 | 74,654–116,934 | 80.6 | 2417.3 |
| Overlapping | 16 | Axum | 82,244 | 77,041–89,560 | 107.7 | 2260.1 |
| Overlapping | 16 | Hono-Bun | 61,872 | 48,210–67,097 | 150.4 | 2391.9 |
| Overlapping | 16 | Hono-Node | 54,541 | 47,153–56,933 | 203.6 | 2103.2 |

## Router lookup time

Each round measured 4,000,000 lookups. Values are median nanoseconds per lookup. Akashi returns the first match. Hono can collect several matches for middleware. Axum participates only in the HTTP comparison.

| Routes | Akashi | Hono-Node | Hono-Bun |
|---|---:|---:|---:|
| Overlapping | 11.67 | 569.25 | 423.70 |
| Disjoint | 12.56 | 57.32 | 53.81 |

## Akashi lookup time by exact route count

| Routes | Build μs | Linear ns/lookup | Radix ns/lookup |
|---:|---:|---:|---:|
| 10 | 3.61 | 14.11 | 9.22 |
| 100 | 17.09 | 131.98 | 12.14 |
| 1,000 | 162.84 | 1,266.58 | 16.51 |
| 10,000 | 2,734.63 | 11,775.45 | 27.82 |

[Method and limitations](../README.md#benchmarks) · [HTTP and router trials](comparison.json) · [Scaling trials](scale.json)
