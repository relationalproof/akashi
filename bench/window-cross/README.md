# Scheduled HTTP/1.1 windows across six servers

**Akashi had the highest median full-run throughput and the lowest median scheduled p99.9 in all 12 combinations of rate, depth and CPU among the servers eligible for each depth.** Across 64 matched rounds, it led on throughput in 58, on p99.9 in 59 and on server CPU time per request in 63. Ohkami qualified only at depth 1.

At **200,000 requests/s and depth 4**, Akashi recorded 5.51 and 6.31 ms p99.9 on CPUs 14 and 6. Actix Web followed at 36.56 and 66.56 ms. Hono on Bun recorded 553.35 and 595.75 ms. Hono on Node.js recorded 1,775.36 and 1,343.78 ms. Many servers built up a queue during warmup, so these scheduled latencies include the time requests spent waiting to be sent.

At **400,000 requests/s and depth 8**, Akashi delivered 397,781 and 397,121 validated responses/s. Actix Web delivered 189,094 and 135,797. Akashi still met the overload criteria in two of ten trials. At the same offered rate with just one request outstanding per socket, Akashi overloaded in 11 of 12 trials. Only clients that support HTTP/1.1 pipelining can use the deeper windows.

Window length matters. At the higher rate and depth 8, Akashi's median p99.9 reached 21.66 and 25.01 ms in these 250 ms trials. The [prior one-second measurements](../windows/README.md) were 238.23 and 240.05 ms on the same binaries. Background load also changed. The shorter measurements alone cannot predict performance under continuous traffic.

![Median throughput and scheduled p99.9 for both CPU placements](comparison.svg)

## What we compared

The [runner](../window_cross.py) schedules the same four [JSON POSTs](../posts.py) on 64 persistent loopback connections. A fresh server process runs on one logical CPU per trial, including any helper threads. Each server handles routing, title validation, and JSON output. Cases cover a short title, escaped Unicode, a 1 KiB title and an expected 400 response. Each trial begins with a separate API check. The Rust client then validates HTTP framing, status and body for every reply, including warmup and drain.

- Akashi uses the [single-worker Rason example](../../examples/rason/src/main.rt).
- [Hono](../hono.mjs) runs on Node.js and Bun. These are two runtime configurations of one framework.
- [Axum-ND](../rust/src/bin/akashi-axum.rs) uses Axum with TCP_NODELAY enabled, as in Akashi. The [earlier batch test](../pipeline/README.md#framework-comparison) showed that this setting affects pipeline performance.
- [Actix Web](../rust/src/bin/akashi-actix.rs) runs one HTTP worker. [Ohkami](../rust/src/bin/akashi-ohkami.rs) uses the current-thread Tokio runtime. The [raw trials](trials.json) include dependency versions, executable hashes and the Hono script hash.

The [sliding window client](../client/src/paced/window.rs) releases one request per scheduled slot at 200,000 or 400,000 slots/s. It assigns them to sockets round-robin. The four-case cycle repeats one payload per socket. Each connection can send up to 1, 4 or 8 requests before receiving a reply. A full response frees one slot immediately. The client writes each request individually, waits for a free slot if necessary and drains all scheduled work.

Each run schedules 75 ms of warmup and 250 ms of measured arrivals on the same connections. Short windows keep the drain manageable for slower servers. The [Akashi-only experiment](../windows/README.md) used the same server and client builds with longer windows. The comparisons below use only the new matched trials. JIT startup, late pacing and host scheduling can affect these short runs. These are stress tests on a shared host. They cannot establish sustained capacity or a general ranking.

## Pipeline compatibility

The [preflight](../pipeline.py) sends a whole window in one write before reading any replies. Four independent connections start at different points in the payload cycle. Each cell counts probes that returned every reply with the expected status and body in order. A server needs four successes to enter the timed rotation at that depth. Failures at one depth leave its results at other depths intact.

| Server | Depth 1 | Depth 4 | Depth 8 |
|---|---:|---:|---:|
| Akashi | 4/4 | 4/4 | 4/4 |
| Hono-Node | 4/4 | 4/4 | 4/4 |
| Hono-Bun | 4/4 | 4/4 | 4/4 |
| Axum-ND | 4/4 | 4/4 | 4/4 |
| Ohkami | 4/4 | 0/4 | 0/4 |
| Actix Web | 4/4 | 4/4 | 4/4 |

Ohkami returned the first reply on all four depth-4 probes and timed out waiting for the second. At depth 8 the second status line did not pass validation. The [separate recheck](../window_recheck.py) uses the same sliding client and timings as the ranked trials, including individually scheduled writes. It runs once per excluded rate, depth and CPU with a client timeout of 10 seconds plus the scheduled duration. These [diagnostic attempts](recheck.json) do not enter the rankings.

All eight Ohkami rechecks reached the 10.325-second client timeout. We could not verify a complete drain at either depth with this build, runtime and workload.

| Server | CPU | Scheduled/s | Depth | Paced client result |
|---|---:|---:|---:|---|
| Ohkami | 14 | 200,000 | 4 | timeout |
| Ohkami | 6 | 200,000 | 4 | timeout |
| Ohkami | 14 | 200,000 | 8 | timeout |
| Ohkami | 6 | 200,000 | 8 | timeout |
| Ohkami | 14 | 400,000 | 4 | timeout |
| Ohkami | 6 | 400,000 | 4 | timeout |
| Ohkami | 14 | 400,000 | 8 | timeout |
| Ohkami | 6 | 400,000 | 8 | timeout |

## Matched comparisons

25,800,000 measured responses in 344 trials. Host load ranged from 33.5 to 141.7.

Each comparison matches one CPU, rate, depth and round. At each rate and depth every eligible server occupies each position once per CPU. The second CPU uses the reverse server order. The groups use separate L3 caches. One thread releases arrivals and five threads handle I/O on separate physical cores from the server. CPU affinity does not exclude other processes.

For each metric, the [report](../window_cross_report.py) compares Akashi to the strongest other server in the same round. That server can change between rounds and metrics. Percentages give the median of the paired ratios minus one across both CPU groups. Lower latency, lower CPU time and higher throughput count as wins. Ties do not count.

| Offered/s | Depth | Servers | p99.9 change | Wins | Full/s change | Wins | CPU change | Wins |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 200,000 | 1 | 6 | -54.5% | 10/12 | +9.5% | 9/12 | -17.1% | 11/12 |
| 200,000 | 4 | 5 | -80.5% | 9/10 | +13.5% | 10/10 | -46.4% | 10/10 |
| 200,000 | 8 | 5 | -73.0% | 9/10 | +8.2% | 8/10 | -48.2% | 10/10 |
| 400,000 | 1 | 6 | -24.4% | 11/12 | +14.6% | 11/12 | -21.5% | 12/12 |
| 400,000 | 4 | 5 | -81.8% | 10/10 | +76.0% | 10/10 | -57.0% | 10/10 |
| 400,000 | 8 | 5 | -93.1% | 10/10 | +125.2% | 10/10 | -63.7% | 10/10 |

## Reading the per-CPU tables

- **p99 and p99.9** run from the scheduled arrival to reading the full response. They include waiting to send. **Release p99.9** measures the pacing thread's delay in releasing scheduled slots. A late thread can release multiple requests in quick succession. These percentiles can describe different requests.
- **Full/s** divides all validated replies, including warmup, by the scheduled duration plus any time to drain unfinished work. The offered rate alone does not measure throughput.
- **CPU ns/req** divides Linux process CPU time around the load client invocation by all validated requests. The clock covers all server threads and includes setup and teardown in that interval.
- **Pending** is the share of measured slots unfinished at the end of the measurement window. A value of 100% is possible if warmup is still running. **Overload** counts trials that met both [backlog criteria](../saturation/README.md#where-the-backlog-grew). More than 5% of measured work remained pending, and measured completions during the second half fell below 95% of that half's scheduled count.
- The client sorts per-trial latency samples and uses zero-based index `floor(p × count)`. Each table reports medians of per-trial metrics except for overload counts.

### CPU 14

The pacer ran on CPU 8 and the I/O workers used CPUs 9–13.

| Offered/s | Depth | Server | p99 ms | p99.9 ms | Release p99.9 ms | Full/s | CPU ns/req | Pending | Overload |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 200,000 | 1 | Akashi | 7.26 | 8.65 | 2.84 | 199,307 | 2,588 | 0.2% | 1/6 |
| 200,000 | 1 | Hono-Node | 1,432.81 | 1,441.38 | 2.91 | 37,184 | 24,258 | 100.0% | 6/6 |
| 200,000 | 1 | Hono-Bun | 351.14 | 356.53 | 1.72 | 95,757 | 8,618 | 69.4% | 6/6 |
| 200,000 | 1 | Axum-ND | 86.51 | 88.61 | 2.54 | 159,041 | 4,448 | 28.2% | 4/6 |
| 200,000 | 1 | Ohkami | 20.18 | 23.72 | 2.85 | 188,446 | 3,111 | 4.7% | 3/6 |
| 200,000 | 1 | Actix Web | 170.35 | 172.55 | 2.92 | 131,284 | 5,358 | 45.6% | 6/6 |
| 200,000 | 4 | Akashi | 4.06 | 5.51 | 4.60 | 199,433 | 2,157 | 0.1% | 0/5 |
| 200,000 | 4 | Hono-Node | 1,763.80 | 1,775.36 | 5.01 | 31,017 | 27,195 | 100.0% | 5/5 |
| 200,000 | 4 | Hono-Bun | 543.46 | 553.35 | 3.36 | 74,970 | 10,270 | 89.4% | 5/5 |
| 200,000 | 4 | Axum-ND | 101.63 | 107.34 | 3.23 | 152,842 | 4,673 | 31.0% | 3/5 |
| 200,000 | 4 | Actix Web | 33.84 | 36.56 | 3.82 | 185,767 | 4,118 | 11.2% | 3/5 |
| 200,000 | 8 | Akashi | 5.89 | 8.35 | 3.57 | 198,481 | 2,312 | 0.6% | 1/5 |
| 200,000 | 8 | Hono-Node | 1,497.36 | 1,514.86 | 1.97 | 35,819 | 25,204 | 100.0% | 5/5 |
| 200,000 | 8 | Hono-Bun | 567.29 | 578.95 | 2.87 | 73,331 | 11,414 | 89.2% | 5/5 |
| 200,000 | 8 | Axum-ND | 71.72 | 76.72 | 2.02 | 163,427 | 4,660 | 21.6% | 5/5 |
| 200,000 | 8 | Actix Web | 39.18 | 42.44 | 2.73 | 186,929 | 4,256 | 10.2% | 2/5 |
| 400,000 | 1 | Akashi | 230.02 | 234.54 | 4.98 | 233,868 | 2,385 | 54.1% | 5/6 |
| 400,000 | 1 | Hono-Node | 2,786.53 | 2,805.25 | 2.36 | 41,533 | 21,137 | 100.0% | 6/6 |
| 400,000 | 1 | Hono-Bun | 1,427.90 | 1,440.05 | 3.40 | 73,643 | 10,416 | 100.0% | 6/6 |
| 400,000 | 1 | Axum-ND | 600.82 | 606.84 | 2.97 | 139,695 | 4,767 | 88.7% | 6/6 |
| 400,000 | 1 | Ohkami | 326.71 | 329.88 | 1.90 | 198,983 | 3,085 | 67.2% | 6/6 |
| 400,000 | 1 | Actix Web | 712.95 | 719.27 | 3.73 | 125,073 | 5,380 | 89.3% | 6/6 |
| 400,000 | 4 | Akashi | 42.69 | 45.14 | 2.40 | 369,417 | 1,644 | 10.1% | 2/5 |
| 400,000 | 4 | Hono-Node | 2,938.58 | 2,950.29 | 1.79 | 39,701 | 19,811 | 100.0% | 5/5 |
| 400,000 | 4 | Hono-Bun | 1,209.07 | 1,216.72 | 1.00 | 84,500 | 9,848 | 100.0% | 5/5 |
| 400,000 | 4 | Axum-ND | 498.53 | 502.42 | 0.79 | 157,240 | 4,698 | 81.7% | 5/5 |
| 400,000 | 4 | Actix Web | 240.75 | 245.01 | 0.87 | 228,610 | 3,574 | 58.1% | 5/5 |
| 400,000 | 8 | Akashi | 14.35 | 21.66 | 4.96 | 397,781 | 1,494 | 0.4% | 0/5 |
| 400,000 | 8 | Hono-Node | 2,965.49 | 2,977.42 | 5.41 | 39,431 | 21,111 | 100.0% | 5/5 |
| 400,000 | 8 | Hono-Bun | 1,686.40 | 1,697.96 | 3.97 | 64,480 | 10,640 | 100.0% | 5/5 |
| 400,000 | 8 | Axum-ND | 629.88 | 633.51 | 2.63 | 135,884 | 5,243 | 88.6% | 5/5 |
| 400,000 | 8 | Actix Web | 357.01 | 365.80 | 4.24 | 189,094 | 4,035 | 67.6% | 5/5 |

### CPU 6

The pacer ran on CPU 0 and the I/O workers used CPUs 1–5.

| Offered/s | Depth | Server | p99 ms | p99.9 ms | Release p99.9 ms | Full/s | CPU ns/req | Pending | Overload |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 200,000 | 1 | Akashi | 19.28 | 24.43 | 6.86 | 196,673 | 2,473 | 1.4% | 2/6 |
| 200,000 | 1 | Hono-Node | 1,707.19 | 1,716.75 | 3.95 | 31,870 | 26,440 | 100.0% | 6/6 |
| 200,000 | 1 | Hono-Bun | 609.07 | 613.98 | 6.63 | 69,318 | 10,726 | 92.5% | 6/6 |
| 200,000 | 1 | Axum-ND | 190.33 | 192.17 | 4.85 | 126,306 | 4,797 | 52.0% | 6/6 |
| 200,000 | 1 | Ohkami | 49.92 | 53.42 | 5.87 | 174,820 | 3,021 | 16.8% | 4/6 |
| 200,000 | 1 | Actix Web | 242.86 | 244.87 | 2.52 | 114,608 | 5,318 | 62.7% | 5/6 |
| 200,000 | 4 | Akashi | 4.36 | 6.31 | 0.98 | 197,716 | 2,243 | 0.3% | 0/5 |
| 200,000 | 4 | Hono-Node | 1,332.10 | 1,343.78 | 10.66 | 39,136 | 21,008 | 100.0% | 5/5 |
| 200,000 | 4 | Hono-Bun | 586.88 | 595.75 | 3.87 | 71,805 | 10,275 | 90.6% | 5/5 |
| 200,000 | 4 | Axum-ND | 145.72 | 148.39 | 2.84 | 138,962 | 5,020 | 49.3% | 4/5 |
| 200,000 | 4 | Actix Web | 63.16 | 66.56 | 2.29 | 172,941 | 3,996 | 21.6% | 2/5 |
| 200,000 | 8 | Akashi | 9.14 | 11.79 | 6.04 | 198,987 | 2,105 | 0.7% | 0/5 |
| 200,000 | 8 | Hono-Node | 1,528.98 | 1,560.73 | 5.57 | 34,525 | 24,142 | 100.0% | 5/5 |
| 200,000 | 8 | Hono-Bun | 623.01 | 631.36 | 3.78 | 68,765 | 10,636 | 93.9% | 5/5 |
| 200,000 | 8 | Axum-ND | 182.29 | 190.57 | 5.76 | 128,461 | 5,202 | 45.4% | 5/5 |
| 200,000 | 8 | Actix Web | 53.10 | 57.53 | 6.99 | 174,600 | 4,101 | 16.9% | 3/5 |
| 400,000 | 1 | Akashi | 273.78 | 282.90 | 4.94 | 218,925 | 2,387 | 61.3% | 6/6 |
| 400,000 | 1 | Hono-Node | 3,317.43 | 3,332.58 | 3.28 | 35,560 | 22,119 | 100.0% | 6/6 |
| 400,000 | 1 | Hono-Bun | 1,607.78 | 1,616.99 | 1.88 | 69,139 | 9,588 | 100.0% | 6/6 |
| 400,000 | 1 | Axum-ND | 753.19 | 759.21 | 4.30 | 122,110 | 4,866 | 94.2% | 6/6 |
| 400,000 | 1 | Ohkami | 353.76 | 357.44 | 3.40 | 198,614 | 2,959 | 66.0% | 6/6 |
| 400,000 | 1 | Actix Web | 734.57 | 740.81 | 2.40 | 122,521 | 5,065 | 94.2% | 6/6 |
| 400,000 | 4 | Akashi | 106.30 | 112.22 | 8.31 | 310,234 | 1,765 | 34.5% | 3/5 |
| 400,000 | 4 | Hono-Node | 3,347.23 | 3,361.37 | 4.27 | 35,266 | 21,981 | 100.0% | 5/5 |
| 400,000 | 4 | Hono-Bun | 1,935.83 | 1,948.94 | 3.56 | 57,268 | 11,278 | 100.0% | 5/5 |
| 400,000 | 4 | Axum-ND | 615.59 | 619.75 | 2.83 | 137,962 | 4,689 | 90.2% | 5/5 |
| 400,000 | 4 | Actix Web | 512.77 | 517.61 | 2.94 | 154,538 | 4,286 | 79.9% | 5/5 |
| 400,000 | 8 | Akashi | 20.65 | 25.01 | 2.33 | 397,121 | 1,473 | 0.6% | 2/5 |
| 400,000 | 8 | Hono-Node | 2,990.00 | 3,019.28 | 2.38 | 38,932 | 19,551 | 100.0% | 5/5 |
| 400,000 | 8 | Hono-Bun | 1,654.99 | 1,666.88 | 1.29 | 65,447 | 9,655 | 100.0% | 5/5 |
| 400,000 | 8 | Axum-ND | 889.18 | 895.79 | 5.18 | 106,598 | 4,951 | 91.6% | 5/5 |
| 400,000 | 8 | Actix Web | 628.04 | 634.30 | 2.00 | 135,797 | 4,294 | 79.1% | 5/5 |

## Reproduce

Use the [test prerequisites](../../README.md#tests) and Linux taskset. Run from the repository root. Use two `--group SERVER CLIENTS` options to select different placements. The first CPU in each pool runs the pacer. A fresh checkpoint file starts a new comparison. Reusing a checkpoint resumes after the last completed trial with matching binaries and settings.

```sh
set -eu
out=$(mktemp -d)
make window-cross ARGS="--checkpoint $out/checkpoint.json --out $out/trials.json"
python3 -B bench/window_cross_report.py "$out/trials.json" --chart "$out/comparison.svg"
python3 -B bench/window_recheck.py "$out/trials.json" --out "$out/recheck.json"
```
