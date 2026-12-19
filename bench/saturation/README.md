# When scheduled JSON requests start to pile up

**Akashi had the lowest median p99 in 13 of 16 comparisons and the lowest median p99.9 in 12.** Each comparison covers one scheduled rate on one CPU and includes only the servers tested at that rate. Axum had the lowest median p99.9 at 30,000 requests/s on both CPUs. At 100,000 requests/s Akashi recorded 51.09 and 48.13 ms, followed by Ohkami at 106.73 and 114.58 ms.

Akashi reached the first majority of overloaded trials at a higher offered rate than any other server in both runs. Tail latency rose well before this point. At 150,000 requests/s the median p99.9 was already about 98 ms on each CPU. At 200,000 it reached 255.00 and 276.67 ms. The host's one-minute load average varied from 41.6 to 152.3 across the two runs. These short loopback comparisons are sensitive to scheduling delays.

![Second-half completions as a share of offered requests on two CPU groups](completions.svg)

## Where the backlog grew

We flagged a trial when **both** conditions held. More than 5% of measured requests remained unfinished at the end, and the client completed fewer than 95% of the second half's scheduled count during that half. This lets a server catch up after a slow start. A brief stall near the end can still trigger the flag.

The table gives the first tested rate in requests per second where a strict majority of trials met both conditions. A tie does not qualify. “None” means no tested rate qualified. Each cell describes this client, server, CPU placement, and time window on a shared host. The thresholds are a benchmark convention. They do not specify a latency budget or establish a sustainable production rate.

39,680,000 checked responses in 372 timed trials.

| First majority overload | CPU 14 | CPU 6 |
|---|---:|---:|
| Akashi | 250,000 | 200,000 |
| Hono-Node | 30,000 | 30,000 |
| Hono-Bun | 100,000 | 60,000 |
| Axum | 100,000 | 60,000 |
| Ohkami | 200,000 | 150,000 |
| Actix Web | 100,000 | 60,000 |

## Workload and timing

Each [trial](../saturation.py) starts a new server pinned to one logical CPU and checks the [JSON contract](../posts.py). Akashi uses the [single-worker Rason example](../../examples/rason/src/main.rt). The [Rust client](../client/src/paced.rs) opens 256 persistent HTTP/1.1 connections and cycles through four POSTs with equal frequency. They include an escaped Unicode string, a 1 KiB title, and an expected HTTP 400. All sockets have at most one request in flight. Each socket repeats one payload because 256 is divisible by four.

A dedicated thread schedules arrivals at equal intervals on a monotonic clock. It assigns each slot to a socket in round-robin order without waiting for a response. Five Tokio workers drain the per-socket queues. Every trial includes 300 ms of warmup and one second of measured arrivals on the same connections. Warmup can delay measured work. The client validates the status and full body of every response, including warmup and work completed after the deadline. The **Full/s** column includes warmup. All other metrics use measured slots only.

We chose these bands after short pilot trials to limit drain times. The [earlier comparison](../paced/README.md) used the first two rates. An omitted server has no result at that rate.

| Offered requests/s | Servers | Trials per server per rate on each CPU |
|---|---|---:|
| 10,000 and 30,000 | All six | 6 |
| 60,000 and 100,000 | Akashi, Axum, Ohkami, Actix Web and Hono-Bun | 5 |
| 150,000, 200,000, 250,000 and 300,000 | Akashi, Axum, Ohkami and Actix Web | 4 |

The runner interleaves rates. Each server occupies every position once per rate on each CPU. The second run reverses the full trial sequence. The binaries and Hono script match across runs. Server, pacing thread and client workers use distinct physical cores in a shared L3 group. The second run moves all of them to another L3 group. CPU affinity does not reserve the cores. Background activity and the time of each run changed along with placement.

## Reading the measurements

- **p99 and p99.9** measure scheduled arrival through reading the full response. They include late release, waiting for a socket, client scheduling, network I/O and server time. The client sorts each trial and takes zero-based index `floor(p × count)`.
- **Release p99.9** measures how late the pacing thread reached its scheduled slots. The thread releases overdue work in order. Actual writes can cluster. The two p99.9 columns can describe different requests.
- **Completed/s** counts measured responses that finished during the second half and divides by that half's duration. This count equals half the scheduled total plus the midpoint backlog minus the final backlog. A client catching up can exceed the offered rate. A zero is possible when warmup occupies the whole measurement window.
- **Full/s** divides all valid responses, including warmup, by the time from the first scheduled slot through the end of the drain. This still shows throughput if the second half contains only warmup responses.
- **Pending** gives the share of measured requests unfinished at the end. **Drain** measures the time from that boundary to the final measured response, or zero when all finished early.
- The per-CPU tables and chart use the median of individual trial metrics. **Overload** counts flagged trials over all trials in the cell. The chart groups completion ratios at 20%, 40%, 60%, 80% and 95%.

## Akashi queue snapshots

The client reconstructs the backlog after draining. Each snapshot counts measured slots due strictly before the boundary whose response finished at or after it. We pool counts across trials for each row and divide by the total scheduled over the **full** measurement windows.

The last three columns split the final backlog. **Unreleased** slots still await the pacing thread. **Queued** slots have been released but the client has yet to start the write. **In flight** spans the start of the write through reading the full response. These are client observations. A busy server can leave most of the backlog waiting on the client.

| CPU | Akashi offered/s | 25% | 50% | 75% | 100% | Unreleased | Queued | In flight |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 14 | 10,000 | 0.03% | 0.04% | 0.07% | 0.07% | 0.07% | 0.00% | 0.00% |
| 14 | 30,000 | 0.21% | 0.23% | 0.17% | 0.07% | 0.06% | 0.00% | 0.00% |
| 14 | 60,000 | 0.01% | 0.28% | 0.11% | 0.02% | 0.01% | 0.01% | 0.00% |
| 14 | 100,000 | 0.85% | 0.29% | 0.48% | 0.62% | 0.15% | 0.37% | 0.10% |
| 14 | 150,000 | 1.92% | 4.04% | 6.55% | 4.78% | 0.00% | 4.65% | 0.13% |
| 14 | 200,000 | 9.62% | 13.17% | 14.62% | 15.85% | 0.15% | 15.57% | 0.13% |
| 14 | 250,000 | 16.64% | 23.33% | 30.44% | 37.02% | 0.31% | 36.63% | 0.08% |
| 14 | 300,000 | 19.64% | 29.56% | 39.52% | 47.33% | 0.31% | 46.93% | 0.09% |
| 6 | 10,000 | 0.05% | 0.03% | 0.14% | 0.10% | 0.09% | 0.00% | 0.01% |
| 6 | 30,000 | 0.38% | 0.28% | 0.14% | 0.41% | 0.09% | 0.17% | 0.15% |
| 6 | 60,000 | 4.55% | 6.34% | 9.14% | 11.35% | 0.04% | 11.12% | 0.19% |
| 6 | 100,000 | 5.45% | 11.56% | 14.84% | 17.86% | 0.09% | 17.61% | 0.15% |
| 6 | 150,000 | 3.80% | 7.32% | 12.38% | 16.67% | 0.00% | 16.56% | 0.10% |
| 6 | 200,000 | 6.58% | 11.77% | 15.86% | 21.04% | 0.00% | 20.95% | 0.10% |
| 6 | 250,000 | 14.80% | 19.60% | 24.32% | 30.47% | 0.44% | 29.93% | 0.10% |
| 6 | 300,000 | 18.23% | 29.00% | 38.44% | 49.72% | 0.14% | 49.50% | 0.09% |

## Where Akashi tail requests spent time

At 10,000 requests/s late releases accounted for 74.7% and 54.9% of Akashi tail time on the two CPUs. At 200,000 requests/s waiting for the previous response on the same socket accounted for 99.4% and 99.3%. This locates the wait. The measurements cannot isolate the cause of a slow previous response.

For each trial the client selects requests at or above the scheduled p99.9, including ties. Each percentage divides time in one stage by total elapsed time for all selected requests at that rate and placement. Long stalls carry more weight.

**Release** ends when the pacing thread releases a slot. **Busy socket** measures any subsequent wait for the previous response on that connection. **Dispatch** covers the remaining delay before the write. **Response** spans the write through the full response read. This last interval includes client work, transport and server processing.

| CPU | Akashi offered/s | Tail requests | Release | Busy socket | Dispatch | Response |
|---:|---:|---:|---:|---:|---:|---:|
| 14 | 10,000 | 60 | 74.7% | 0.0% | 12.7% | 12.6% |
| 14 | 30,000 | 180 | 63.7% | 0.0% | 22.4% | 13.9% |
| 14 | 60,000 | 300 | 8.5% | 48.7% | 8.7% | 34.2% |
| 14 | 100,000 | 500 | 2.2% | 83.8% | 0.0% | 14.0% |
| 14 | 150,000 | 600 | 1.0% | 96.9% | 0.0% | 2.1% |
| 14 | 200,000 | 800 | 0.0% | 99.4% | 0.0% | 0.5% |
| 14 | 250,000 | 1,000 | 0.2% | 99.6% | 0.0% | 0.2% |
| 14 | 300,000 | 1,200 | 0.4% | 99.5% | 0.0% | 0.1% |
| 6 | 10,000 | 60 | 54.9% | 0.0% | 10.9% | 34.2% |
| 6 | 30,000 | 180 | 22.6% | 35.1% | 7.2% | 35.1% |
| 6 | 60,000 | 300 | 2.9% | 94.7% | 0.9% | 1.5% |
| 6 | 100,000 | 500 | 0.0% | 99.2% | 0.0% | 0.7% |
| 6 | 150,000 | 600 | 0.2% | 99.0% | 0.2% | 0.6% |
| 6 | 200,000 | 800 | 0.2% | 99.3% | 0.0% | 0.5% |
| 6 | 250,000 | 1,000 | 0.4% | 99.4% | 0.0% | 0.2% |
| 6 | 300,000 | 1,200 | 0.1% | 99.8% | 0.0% | 0.1% |

## CPU 14

[Forward trials](forward.json) used pacing CPU 8 and worker CPUs 9–13.

Host load ranged from 41.6 to 106.4.

| Offered/s | Server | p99 ms | p99.9 ms | Release p99.9 ms | Completed/s | Full/s | Pending | Drain ms | Overload |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10,000 | Akashi | 1.75 | 2.76 | 1.90 | 9,998 | 9,989 | 0.01% | 1.41 | 0/6 |
| 10,000 | Hono-Node | 8.60 | 12.23 | 2.62 | 9,998 | 9,991 | 0.01% | 1.21 | 0/6 |
| 10,000 | Hono-Bun | 4.32 | 8.76 | 4.51 | 10,015 | 9,986 | 0.01% | 1.84 | 0/6 |
| 10,000 | Axum | 2.96 | 4.64 | 2.50 | 9,999 | 9,990 | 0.01% | 1.26 | 0/6 |
| 10,000 | Ohkami | 2.77 | 7.65 | 4.97 | 10,002 | 9,990 | 0.03% | 1.34 | 0/6 |
| 10,000 | Actix Web | 3.81 | 6.45 | 5.51 | 9,998 | 9,989 | 0.01% | 1.47 | 0/6 |
| 30,000 | Akashi | 6.49 | 8.75 | 5.83 | 30,085 | 29,967 | 0.00% | 1.45 | 0/6 |
| 30,000 | Hono-Node | 662.68 | 682.34 | 14.51 | 16,175 | 20,903 | 52.90% | 568.16 | 6/6 |
| 30,000 | Hono-Bun | 7.65 | 13.84 | 5.94 | 30,081 | 29,979 | 0.00% | 0.90 | 0/6 |
| 30,000 | Axum | 3.86 | 5.07 | 3.05 | 29,999 | 29,965 | 0.01% | 1.51 | 0/6 |
| 30,000 | Ohkami | 3.42 | 5.10 | 3.67 | 30,004 | 29,970 | 0.04% | 1.29 | 0/6 |
| 30,000 | Actix Web | 7.04 | 9.74 | 5.29 | 30,136 | 29,972 | 0.02% | 1.20 | 0/6 |
| 60,000 | Akashi | 8.92 | 11.40 | 2.34 | 60,000 | 59,883 | 0.01% | 2.53 | 0/5 |
| 60,000 | Hono-Bun | 67.70 | 77.55 | 3.40 | 59,540 | 59,256 | 1.02% | 16.32 | 1/5 |
| 60,000 | Axum | 45.94 | 53.06 | 8.63 | 59,812 | 59,656 | 0.16% | 7.49 | 2/5 |
| 60,000 | Ohkami | 4.93 | 8.06 | 2.84 | 59,998 | 59,839 | 0.01% | 3.50 | 0/5 |
| 60,000 | Actix Web | 6.87 | 11.52 | 3.39 | 59,988 | 59,888 | 0.01% | 2.43 | 0/5 |
| 100,000 | Akashi | 38.72 | 51.09 | 10.07 | 100,002 | 99,762 | 0.21% | 3.11 | 0/5 |
| 100,000 | Hono-Bun | 1,202.36 | 1,225.48 | 7.83 | 49,144 | 52,262 | 62.62% | 1,187.46 | 5/5 |
| 100,000 | Axum | 701.59 | 719.54 | 5.23 | 50,778 | 64,516 | 41.43% | 715.02 | 3/5 |
| 100,000 | Ohkami | 100.93 | 106.73 | 7.72 | 100,222 | 99,752 | 0.17% | 3.23 | 1/5 |
| 100,000 | Actix Web | 425.18 | 436.09 | 8.94 | 80,506 | 75,532 | 33.86% | 421.13 | 3/5 |
| 150,000 | Akashi | 89.91 | 98.82 | 10.73 | 146,504 | 147,505 | 1.68% | 22.15 | 1/4 |
| 150,000 | Axum | 1,647.83 | 1,662.42 | 9.04 | 64,222 | 66,030 | 74.92% | 1,664.59 | 4/4 |
| 150,000 | Ohkami | 331.19 | 345.67 | 5.30 | 124,299 | 125,332 | 22.78% | 301.78 | 2/4 |
| 150,000 | Actix Web | 1,350.63 | 1,361.74 | 9.37 | 88,528 | 74,969 | 61.88% | 1,357.44 | 4/4 |
| 200,000 | Akashi | 238.65 | 255.00 | 23.09 | 185,906 | 174,574 | 15.79% | 194.63 | 2/4 |
| 200,000 | Axum | 2,813.32 | 2,836.68 | 4.29 | 51,750 | 63,063 | 87.06% | 2,838.50 | 4/4 |
| 200,000 | Ohkami | 531.91 | 548.38 | 16.40 | 122,210 | 144,158 | 41.29% | 526.01 | 4/4 |
| 200,000 | Actix Web | 2,141.00 | 2,154.92 | 14.12 | 40,579 | 76,074 | 89.86% | 2,154.12 | 4/4 |
| 250,000 | Akashi | 663.39 | 685.02 | 10.64 | 174,037 | 167,848 | 43.58% | 655.97 | 3/4 |
| 250,000 | Axum | 4,897.28 | 4,910.51 | 6.16 | 0 | 54,577 | 100.00% | 4,912.67 | 4/4 |
| 250,000 | Ohkami | 1,218.20 | 1,235.89 | 3.90 | 125,064 | 129,061 | 62.27% | 1,218.38 | 3/4 |
| 250,000 | Actix Web | 3,075.36 | 3,111.88 | 6.39 | 38,154 | 73,660 | 92.37% | 3,112.52 | 4/4 |
| 300,000 | Akashi | 956.65 | 976.52 | 19.59 | 204,494 | 180,746 | 49.41% | 948.85 | 3/4 |
| 300,000 | Axum | 3,987.93 | 4,018.73 | 6.29 | 6,321 | 73,922 | 98.95% | 4,021.52 | 4/4 |
| 300,000 | Ohkami | 1,879.09 | 1,894.50 | 18.25 | 127,523 | 122,389 | 76.25% | 1,886.57 | 4/4 |
| 300,000 | Actix Web | 4,357.44 | 4,381.49 | 7.57 | 33,853 | 68,631 | 94.36% | 4,382.58 | 4/4 |

## CPU 6

[Reverse trials](reverse.json) used pacing CPU 0 and worker CPUs 1–5.

Host load ranged from 45.7 to 152.3.

| Offered/s | Server | p99 ms | p99.9 ms | Release p99.9 ms | Completed/s | Full/s | Pending | Drain ms | Overload |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10,000 | Akashi | 3.82 | 6.18 | 3.99 | 9,991 | 9,979 | 0.05% | 2.79 | 0/6 |
| 10,000 | Hono-Node | 9.17 | 15.18 | 6.26 | 9,992 | 9,978 | 0.04% | 2.88 | 0/6 |
| 10,000 | Hono-Bun | 4.87 | 10.17 | 6.53 | 10,000 | 9,996 | 0.02% | 0.53 | 0/6 |
| 10,000 | Axum | 2.62 | 4.40 | 3.20 | 10,005 | 9,998 | 0.01% | 0.31 | 0/6 |
| 10,000 | Ohkami | 3.11 | 5.27 | 3.84 | 9,996 | 9,990 | 0.03% | 1.35 | 0/6 |
| 10,000 | Actix Web | 6.26 | 10.01 | 4.49 | 9,997 | 9,985 | 0.02% | 2.00 | 0/6 |
| 30,000 | Akashi | 9.82 | 14.96 | 6.56 | 29,970 | 29,848 | 0.17% | 6.61 | 0/6 |
| 30,000 | Hono-Node | 964.32 | 1,016.81 | 18.33 | 13,672 | 18,371 | 61.70% | 824.89 | 6/6 |
| 30,000 | Hono-Bun | 116.27 | 139.50 | 7.26 | 29,759 | 29,788 | 1.31% | 9.25 | 2/6 |
| 30,000 | Axum | 10.62 | 14.76 | 10.51 | 30,031 | 29,920 | 0.16% | 3.48 | 1/6 |
| 30,000 | Ohkami | 22.32 | 29.71 | 8.32 | 29,981 | 29,835 | 0.27% | 7.20 | 1/6 |
| 30,000 | Actix Web | 10.49 | 15.17 | 8.81 | 29,999 | 29,981 | 0.00% | 0.84 | 0/6 |
| 60,000 | Akashi | 13.68 | 16.60 | 10.44 | 59,740 | 59,805 | 0.22% | 4.23 | 1/5 |
| 60,000 | Hono-Bun | 848.07 | 870.54 | 4.93 | 39,214 | 37,282 | 49.99% | 792.15 | 4/5 |
| 60,000 | Axum | 448.18 | 460.47 | 6.53 | 45,234 | 44,712 | 29.45% | 444.50 | 4/5 |
| 60,000 | Ohkami | 17.66 | 21.89 | 12.04 | 59,998 | 59,774 | 0.11% | 4.92 | 1/5 |
| 60,000 | Actix Web | 185.35 | 190.95 | 6.24 | 53,032 | 55,068 | 14.02% | 116.43 | 3/5 |
| 100,000 | Akashi | 41.24 | 48.13 | 5.48 | 99,706 | 99,578 | 0.29% | 5.51 | 1/5 |
| 100,000 | Hono-Bun | 1,344.22 | 1,367.24 | 6.37 | 48,902 | 49,116 | 69.03% | 1,346.81 | 5/5 |
| 100,000 | Axum | 1,192.00 | 1,223.37 | 4.84 | 61,810 | 51,518 | 53.84% | 1,223.40 | 3/5 |
| 100,000 | Ohkami | 107.79 | 114.58 | 12.04 | 99,194 | 98,990 | 1.06% | 13.27 | 1/5 |
| 100,000 | Actix Web | 570.84 | 575.07 | 4.80 | 68,538 | 69,656 | 43.61% | 566.30 | 4/5 |
| 150,000 | Akashi | 85.85 | 98.13 | 5.14 | 147,530 | 141,922 | 6.25% | 78.03 | 1/4 |
| 150,000 | Axum | 2,529.54 | 2,549.95 | 6.61 | 37,484 | 50,659 | 87.51% | 2,549.34 | 4/4 |
| 150,000 | Ohkami | 385.72 | 404.25 | 15.95 | 118,321 | 117,900 | 27.70% | 368.36 | 4/4 |
| 150,000 | Actix Web | 1,734.03 | 1,747.48 | 9.79 | 66,595 | 64,907 | 70.65% | 1,746.10 | 4/4 |
| 200,000 | Akashi | 264.26 | 276.67 | 14.20 | 164,514 | 168,880 | 19.61% | 261.28 | 3/4 |
| 200,000 | Axum | 3,220.59 | 3,244.60 | 6.43 | 45,321 | 57,930 | 88.67% | 3,248.14 | 4/4 |
| 200,000 | Ohkami | 487.62 | 499.57 | 12.35 | 153,646 | 149,664 | 38.01% | 475.82 | 3/4 |
| 200,000 | Actix Web | 2,810.53 | 2,837.19 | 4.56 | 30,103 | 63,571 | 92.47% | 2,837.44 | 4/4 |
| 250,000 | Akashi | 543.26 | 566.30 | 23.95 | 185,370 | 179,750 | 37.30% | 528.31 | 3/4 |
| 250,000 | Axum | 4,156.61 | 4,189.21 | 5.19 | 26,351 | 60,867 | 94.73% | 4,199.53 | 4/4 |
| 250,000 | Ohkami | 1,307.53 | 1,324.57 | 15.52 | 116,801 | 124,482 | 65.28% | 1,310.88 | 4/4 |
| 250,000 | Actix Web | 3,102.10 | 3,132.47 | 7.90 | 16,625 | 74,186 | 96.67% | 3,133.55 | 4/4 |
| 300,000 | Akashi | 853.20 | 874.20 | 17.62 | 173,291 | 189,606 | 50.71% | 840.40 | 4/4 |
| 300,000 | Axum | 4,923.91 | 4,947.88 | 5.89 | 9,730 | 67,678 | 98.38% | 4,952.90 | 4/4 |
| 300,000 | Ohkami | 1,342.25 | 1,354.69 | 11.14 | 163,107 | 156,958 | 62.97% | 1,349.10 | 4/4 |
| 300,000 | Actix Web | 3,580.91 | 3,612.73 | 4.13 | 56,008 | 81,522 | 88.30% | 3,615.51 | 4/4 |

## Reproduce

Start at the repository root with the [test prerequisites](../../README.md#tests) and Linux taskset. Adjust the two CPU groups for the host. Keep the pacing CPU inside each client pool and use separate L3 groups of equal pool size. The [report](../saturation_report.py) checks the two rotations, executable identities, client affinity, arrival counts, latency bounds, queue history and final drain.

```sh
set -eu
out=$(mktemp -d)
make saturation ARGS="--cpu 14 --clients-cpu 8-13 --pacer-cpu 8 --out $out/forward.json"
make saturation ARGS="--reverse --cpu 6 --clients-cpu 0-5 --pacer-cpu 0 --out $out/reverse.json"
python3 -B bench/saturation_report.py "$out" --chart "$out/completions.svg"
```
