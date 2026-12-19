# Adaptive scheduling for HTTP pipelines

**Keep the kernel's event order.** Limiting priority scheduling to at most 32 ready events did not consistently reduce tail latency. The adaptive worker beat both runs of stock on single-request p99.9 in only 4 of 16 rounds at 24 single-request and eight burst connections. At 96 singles plus 32 bursts it won 6 of 16. The [threshold](threshold.patch) remains experimental.

At 24 singles and eight bursts, single-request throughput rose 6.3% against stock. Burst throughput fell 8.4% and total throughput fell 6.3%. Both stock controls showed this tradeoff. At 96 singles and 32 bursts, single-request p99.9 fell 8.6% against one control and rose 5.6% against the other. Single-request p99 and burst p99.9 increased against both.

At 48 singles and 16 bursts, adaptive reduced burst p99.9 by 18.1% against the always-on priority policy, winning 13 of 16 comparisons. Against both stock controls it won only 3 of 16. The control runs varied on this shared host, so these results provide little support for adopting either policy by default.

## Scheduling rule

The [stock worker](../../src/runtime.rt) processes each returned event once, in kernel order, with at most 8 KiB per read. The [priority experiment](../fairness/priority.patch) defers a reader if its last successful read supplied at least 4,096 bytes and it has no pending write. The [adaptive patch](threshold.patch) enables that rule only when epoll returns **2 through 32 events**. The threshold is half the 64-event batch capacity. We picked it before the runs to test the transition between the two mixed workloads in [poc.30](../fairness/README.md).

The decision uses the current return count, including listener and write events. It does not use the number of connected clients. The worker preserves order within both groups and serves every deferred descriptor before polling again. It updates read history even when prioritization is disabled. One subsequent small read clears the classification. A single large request and a group of small requests can produce the same read size.

The [builder](../fairness_build.py) applies both policies in disposable source trees. The [priority](priority.json) and [adaptive](adaptive.json) servers each matched stock on status, ordered headers, and body for 14,922 inputs and passed 25 socket tests. The stock server and Rust client match the poc.30 executables by SHA-256. The two runs here use the same rebuilt priority server.

## Comparing the policies

Single-request connections wait for each response. Burst connections send 32 requests before reading the replies. The [client](../client/src/pipeline.rs) checks HTTP framing, status and the exact body of every reply in order. Both groups use the same [four JSON POSTs](../posts.py), including Unicode, a 1 KiB title, and an expected validation error. The single-request control has no read large enough to trigger deferral.

The [runner](../fairness.py) starts one fresh single-worker server per trial on CPU 14 or 6. Six client threads run on CPUs 8–13 or 0–5 in the same L3 group. After 400 ms of warmup on separate sockets, clients run for one second, then finish their outstanding batches and four-case cycles. Throughput includes this drain in the count and elapsed time. Server CPU time covers the measured client invocation. The latency of a batch starts before the write and ends after the final response passes validation. Single and burst percentiles use separate samples. In this closed-loop test, faster clients offer more work.

Stock and repeat run the same binary twice. Priority always applies the deferral rule. Adaptive uses the event threshold. All four occupy each position once across four rounds per workload and CPU. The second run reverses CPU group order. The comparison below pairs trials within each run, round, core, and workload. Each percentage is the median of 16 paired changes for adaptive relative to the indicated comparison. Lower latency and higher throughput count as wins. The two stock controls show the variation on a shared host.

113,651,496 checked responses in 256 timed trials.

| Singles + bursts | Metric | vs. stock | vs. repeat | Beats both | vs. priority | Beats priority |
|---:|---|---:|---:|---:|---:|---:|
| 32 + 0 | Single p99 | -2.1% | +6.3% | 5/16 | -10.3% | 11/16 |
| 32 + 0 | Single p99.9 | +3.4% | +7.0% | 4/16 | -5.0% | 10/16 |
| 32 + 0 | Total req/s | -1.6% | -4.7% | 4/16 | +0.5% | 9/16 |
| 24 + 8 | Single p99 | -1.2% | +2.5% | 7/16 | -1.2% | 9/16 |
| 24 + 8 | Single p99.9 | -2.1% | +0.9% | 4/16 | +3.3% | 7/16 |
| 24 + 8 | Single req/s | +6.3% | +10.4% | 9/16 | -4.3% | 7/16 |
| 24 + 8 | Burst req/s | -8.4% | -8.5% | 1/16 | -3.4% | 7/16 |
| 24 + 8 | Total req/s | -6.3% | -5.7% | 2/16 | -3.5% | 7/16 |
| 24 + 8 | Burst p99.9 | -5.4% | +6.3% | 4/16 | +3.7% | 8/16 |
| 48 + 16 | Single p99 | +9.7% | +4.1% | 3/16 | +2.4% | 7/16 |
| 48 + 16 | Single p99.9 | +7.7% | +1.9% | 3/16 | -12.8% | 10/16 |
| 48 + 16 | Single req/s | -2.2% | +1.6% | 6/16 | -6.0% | 6/16 |
| 48 + 16 | Burst req/s | -4.3% | +0.9% | 4/16 | +1.3% | 8/16 |
| 48 + 16 | Total req/s | -4.0% | +1.2% | 5/16 | +0.1% | 8/16 |
| 48 + 16 | Burst p99.9 | +10.7% | -1.7% | 3/16 | -18.1% | 13/16 |
| 96 + 32 | Single p99 | +18.2% | +8.2% | 3/16 | -1.6% | 8/16 |
| 96 + 32 | Single p99.9 | -8.6% | +5.6% | 6/16 | -1.3% | 9/16 |
| 96 + 32 | Single req/s | -6.1% | -3.5% | 3/16 | +0.7% | 8/16 |
| 96 + 32 | Burst req/s | -3.3% | -2.9% | 3/16 | +4.7% | 10/16 |
| 96 + 32 | Total req/s | -3.8% | -3.1% | 3/16 | +4.3% | 9/16 |
| 96 + 32 | Burst p99.9 | +10.8% | +10.8% | 4/16 | -0.0% | 8/16 |

## When the worker changed order

With 24 singles and eight bursts, the worker reordered 82.5–86.0% of nonempty polls across the two cores. At 96 singles and 32 bursts, 75.9–89.6% of polls exceeded the threshold and only 4.7–8.7% changed order. The threshold did limit reordering under heavier load, but the timing runs showed no consistent benefit.

The [counter probe](../scheduling_probe.py) runs separately from the timed comparisons. It builds an instrumented copy of the adaptive worker, then runs each workload once per core for one second with the same client and no warmup. The [histograms](probe.json) include connection setup, the final drain, and disconnects. Each row holds an event count, the number of polls returning that count, the number of deferred descriptors, and the number of polls whose service order changed.

The percentages below use all nonempty polls as the denominator. A one-event poll appears only in that denominator. A deferred reader can already be last in the list. The probe records a change only if at least one deferred event preceded an event that the worker served immediately. These observations describe separate executions and cannot identify the cause of a particular latency outlier.

| CPU | Singles + bursts | Nonempty polls | 2–32 events | 33–64 events | Deferred events | Polls reordered |
|---:|---:|---:|---:|---:|---:|---:|
| 14 | 32 + 0 | 21,995 | 54.8% | 0.0% | 0 | 0.0% |
| 6 | 32 + 0 | 12,079 | 89.3% | 0.0% | 0 | 0.0% |
| 14 | 24 + 8 | 4,915 | 92.3% | 0.0% | 30,506 | 86.0% |
| 6 | 24 + 8 | 3,840 | 92.0% | 0.0% | 22,919 | 82.5% |
| 14 | 48 + 16 | 3,003 | 19.4% | 72.9% | 2,659 | 13.4% |
| 6 | 48 + 16 | 2,242 | 24.5% | 65.3% | 2,508 | 16.2% |
| 14 | 96 + 32 | 1,878 | 7.9% | 89.6% | 839 | 4.7% |
| 6 | 96 + 32 | 2,035 | 16.5% | 75.9% | 1,501 | 8.7% |

## Verifying the boundaries

The [ordering test](../scheduling_io.py) traces all three server builds with strace, delaying entry to epoll_wait by 10 ms so requests can arrive together. It opens 64 sockets, finishes setup, and uses only the indicated subset for each check. It pads a valid JSON request with trailing whitespace to control the byte length of the complete HTTP request. A and C supply exactly 4,096 bytes, B supplies 4,095 bytes, and the two-socket test uses only A and B.

The [recorded events](io.json) show whether the next batch of small requests kept the returned order or moved the large readers to the end, preserving ties. The test then sends another small request on each participating socket to check that the old classification has cleared. The repeated 32-event check tests reactivation after a full batch. The timed servers ran without tracing.

| Policy | 2 | 32 | 33 | 64 | 32 | After a small read |
|---|---:|---:|---:|---:|---:|---:|
| stock | keep | keep | keep | keep | keep | keep |
| priority | defer | defer | defer | defer | defer | keep |
| adaptive | defer | defer | keep | keep | defer | keep |

## First run

The [first rotation](timing.json) starts on CPU 14. Tables report medians of four trials per policy, workload, and CPU. Latencies are in microseconds per batch. The paired tables pool both CPU groups within each run, giving eight pairs. The A/A gap is the median absolute percentage difference between repeat and stock. It measures observed variation without providing a confidence bound.

54,222,024 checked responses in 128 trials. Host load ranged from 83.7 to 135.8.

The least active single socket completed 188 batches. The smallest single sample had 18,616 batches. The least active burst socket completed 99 batches. The smallest burst sample had 3,211 batches.

| CPU | Singles + bursts | Build | Total req/s | Single req/s | Single p99 | Single p99.9 | Burst p99 | Burst p99.9 | CPU ns/req |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 14 | 32 + 0 | stock | 189,083 | 189,083 | 1,949.9 | 3,180.8 | — | — | 2,477 |
| 14 | 32 + 0 | repeat | 188,148 | 188,148 | 2,054.8 | 3,515.8 | — | — | 2,447 |
| 14 | 32 + 0 | adaptive | 191,182 | 191,182 | 2,054.2 | 3,837.6 | — | — | 2,493 |
| 14 | 32 + 0 | priority | 181,519 | 181,519 | 2,320.5 | 4,245.3 | — | — | 2,479 |
| 6 | 32 + 0 | stock | 173,391 | 173,391 | 2,062.5 | 4,324.3 | — | — | 2,424 |
| 6 | 32 + 0 | repeat | 170,676 | 170,676 | 2,055.6 | 4,103.9 | — | — | 2,387 |
| 6 | 32 + 0 | adaptive | 171,368 | 171,368 | 1,868.2 | 4,178.7 | — | — | 2,389 |
| 6 | 32 + 0 | priority | 188,968 | 188,968 | 1,904.0 | 3,739.0 | — | — | 2,379 |
| 14 | 24 + 8 | stock | 582,953 | 83,051 | 1,884.7 | 3,196.4 | 2,449.2 | 5,457.3 | 1,059 |
| 14 | 24 + 8 | repeat | 585,671 | 83,982 | 1,944.8 | 2,970.5 | 2,475.0 | 3,521.3 | 1,040 |
| 14 | 24 + 8 | adaptive | 578,049 | 95,067 | 1,775.9 | 2,943.9 | 2,470.3 | 3,605.4 | 1,077 |
| 14 | 24 + 8 | priority | 544,634 | 89,371 | 2,006.9 | 3,052.0 | 2,745.0 | 3,779.7 | 1,082 |
| 6 | 24 + 8 | stock | 529,936 | 75,599 | 2,383.4 | 3,559.1 | 2,902.5 | 4,883.0 | 1,016 |
| 6 | 24 + 8 | repeat | 547,357 | 77,477 | 2,351.6 | 3,999.9 | 2,974.8 | 4,376.0 | 1,018 |
| 6 | 24 + 8 | adaptive | 437,457 | 70,636 | 2,574.3 | 4,350.4 | 3,425.5 | 4,893.2 | 1,085 |
| 6 | 24 + 8 | priority | 471,355 | 77,211 | 2,371.5 | 3,795.7 | 3,073.4 | 4,403.7 | 1,065 |
| 14 | 48 + 16 | stock | 545,743 | 79,008 | 2,625.3 | 3,772.3 | 3,324.4 | 5,972.6 | 1,115 |
| 14 | 48 + 16 | repeat | 536,230 | 77,287 | 2,612.6 | 4,259.0 | 3,445.2 | 8,242.4 | 1,107 |
| 14 | 48 + 16 | adaptive | 539,995 | 79,994 | 2,774.7 | 4,092.7 | 3,628.9 | 4,756.7 | 1,120 |
| 14 | 48 + 16 | priority | 515,918 | 80,272 | 2,856.7 | 4,433.0 | 3,982.9 | 5,323.5 | 1,103 |
| 6 | 48 + 16 | stock | 605,188 | 89,399 | 2,605.8 | 3,742.0 | 3,390.1 | 5,150.8 | 1,064 |
| 6 | 48 + 16 | repeat | 547,128 | 79,280 | 3,135.2 | 4,150.2 | 3,802.2 | 5,310.1 | 1,111 |
| 6 | 48 + 16 | adaptive | 536,942 | 79,186 | 2,989.1 | 4,230.2 | 3,881.0 | 6,562.3 | 1,092 |
| 6 | 48 + 16 | priority | 524,705 | 82,433 | 2,920.3 | 4,306.1 | 3,921.0 | 5,765.6 | 1,095 |
| 14 | 96 + 32 | stock | 470,102 | 70,876 | 4,320.7 | 8,793.7 | 7,503.9 | 12,130.2 | 1,276 |
| 14 | 96 + 32 | repeat | 494,713 | 75,077 | 3,933.3 | 6,176.7 | 5,941.3 | 8,378.7 | 1,229 |
| 14 | 96 + 32 | adaptive | 439,538 | 66,235 | 5,151.1 | 7,949.8 | 7,972.7 | 10,179.0 | 1,280 |
| 14 | 96 + 32 | priority | 426,183 | 66,578 | 4,710.9 | 7,386.4 | 7,867.0 | 10,508.8 | 1,329 |
| 6 | 96 + 32 | stock | 479,605 | 71,700 | 4,443.1 | 8,850.9 | 6,817.8 | 11,387.7 | 1,239 |
| 6 | 96 + 32 | repeat | 421,776 | 61,849 | 5,508.2 | 9,161.7 | 8,097.8 | 13,372.6 | 1,278 |
| 6 | 96 + 32 | adaptive | 509,207 | 75,707 | 4,078.2 | 9,415.6 | 5,850.8 | 12,999.7 | 1,257 |
| 6 | 96 + 32 | priority | 462,825 | 70,711 | 4,961.4 | 8,232.9 | 7,639.8 | 13,074.8 | 1,265 |

### Within-round changes

| Singles + bursts | Build | Metric | A/A gap | vs. stock | vs. repeat | Beats both |
|---:|---|---|---:|---:|---:|---:|
| 32 + 0 | adaptive | Single p99 | 5.6% | -3.9% | -2.7% | 3/8 |
| 32 + 0 | adaptive | Single p99.9 | 10.4% | +4.4% | +2.9% | 2/8 |
| 32 + 0 | adaptive | Total req/s | 6.4% | +2.2% | -2.3% | 2/8 |
| 32 + 0 | priority | Single p99 | 5.6% | +7.8% | +8.3% | 2/8 |
| 32 + 0 | priority | Single p99.9 | 10.4% | +9.3% | -0.6% | 2/8 |
| 32 + 0 | priority | Total req/s | 6.4% | -3.5% | -6.1% | 1/8 |
| 24 + 8 | adaptive | Single p99 | 9.6% | -1.2% | -1.7% | 4/8 |
| 24 + 8 | adaptive | Single p99.9 | 14.5% | -4.6% | +0.9% | 1/8 |
| 24 + 8 | adaptive | Single req/s | 5.4% | +6.3% | +10.4% | 5/8 |
| 24 + 8 | adaptive | Burst req/s | 6.4% | -8.4% | -8.5% | 1/8 |
| 24 + 8 | adaptive | Total req/s | 6.5% | -6.3% | -5.7% | 2/8 |
| 24 + 8 | adaptive | Burst p99.9 | 22.7% | -15.1% | +6.3% | 2/8 |
| 24 + 8 | priority | Single p99 | 9.6% | +9.6% | +11.9% | 2/8 |
| 24 + 8 | priority | Single p99.9 | 14.5% | +1.7% | +4.2% | 3/8 |
| 24 + 8 | priority | Single req/s | 5.4% | +2.1% | +2.5% | 5/8 |
| 24 + 8 | priority | Burst req/s | 6.4% | -12.8% | -12.0% | 0/8 |
| 24 + 8 | priority | Total req/s | 6.5% | -10.7% | -9.9% | 0/8 |
| 24 + 8 | priority | Burst p99.9 | 22.7% | -16.2% | +12.8% | 2/8 |
| 48 + 16 | adaptive | Single p99 | 8.4% | +8.1% | +0.9% | 1/8 |
| 48 + 16 | adaptive | Single p99.9 | 10.9% | +6.5% | +3.2% | 1/8 |
| 48 + 16 | adaptive | Single req/s | 5.4% | -2.2% | +3.7% | 3/8 |
| 48 + 16 | adaptive | Burst req/s | 5.4% | -4.3% | +1.5% | 2/8 |
| 48 + 16 | adaptive | Total req/s | 5.4% | -4.0% | +1.8% | 2/8 |
| 48 + 16 | adaptive | Burst p99.9 | 16.0% | +11.1% | +3.7% | 2/8 |
| 48 + 16 | priority | Single p99 | 8.4% | +4.3% | -5.8% | 4/8 |
| 48 + 16 | priority | Single p99.9 | 10.9% | +27.0% | +1.6% | 3/8 |
| 48 + 16 | priority | Single req/s | 5.4% | +5.2% | +11.6% | 4/8 |
| 48 + 16 | priority | Burst req/s | 5.4% | -2.9% | +1.0% | 4/8 |
| 48 + 16 | priority | Total req/s | 5.4% | -1.7% | +2.4% | 4/8 |
| 48 + 16 | priority | Burst p99.9 | 16.0% | +17.5% | +0.6% | 2/8 |
| 96 + 32 | adaptive | Single p99 | 11.9% | +7.5% | +7.9% | 2/8 |
| 96 + 32 | adaptive | Single p99.9 | 30.4% | -12.7% | +13.2% | 2/8 |
| 96 + 32 | adaptive | Single req/s | 8.9% | -4.0% | -3.2% | 2/8 |
| 96 + 32 | adaptive | Burst req/s | 7.8% | -0.6% | -2.5% | 2/8 |
| 96 + 32 | adaptive | Total req/s | 7.6% | -1.1% | -2.6% | 2/8 |
| 96 + 32 | adaptive | Burst p99.9 | 16.5% | +9.0% | +0.9% | 2/8 |
| 96 + 32 | priority | Single p99 | 11.9% | +6.2% | +3.4% | 1/8 |
| 96 + 32 | priority | Single p99.9 | 30.4% | -16.1% | +7.0% | 2/8 |
| 96 + 32 | priority | Single req/s | 8.9% | -2.1% | -3.3% | 3/8 |
| 96 + 32 | priority | Burst req/s | 7.8% | -5.1% | -5.7% | 3/8 |
| 96 + 32 | priority | Total req/s | 7.6% | -4.6% | -5.3% | 3/8 |
| 96 + 32 | priority | Burst p99.9 | 16.5% | -5.8% | -13.5% | 3/8 |

## Reversed CPU order

The [second rotation](replay.json) starts on CPU 6 and uses the same servers, client, and socket mixes.

59,429,472 checked responses in 128 trials. Host load ranged from 62.0 to 85.5.

The least active single socket completed 212 batches. The smallest single sample had 20,496 batches. The least active burst socket completed 105 batches. The smallest burst sample had 3,417 batches.

| CPU | Singles + bursts | Build | Total req/s | Single req/s | Single p99 | Single p99.9 | Burst p99 | Burst p99.9 | CPU ns/req |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 6 | 32 + 0 | stock | 215,700 | 215,700 | 1,657.8 | 3,326.9 | — | — | 2,361 |
| 6 | 32 + 0 | repeat | 205,398 | 205,398 | 1,945.5 | 3,598.7 | — | — | 2,365 |
| 6 | 32 + 0 | adaptive | 207,888 | 207,888 | 1,705.2 | 3,487.3 | — | — | 2,345 |
| 6 | 32 + 0 | priority | 192,937 | 192,937 | 1,984.7 | 5,924.9 | — | — | 2,359 |
| 14 | 32 + 0 | stock | 207,104 | 207,104 | 1,842.1 | 3,351.6 | — | — | 2,445 |
| 14 | 32 + 0 | repeat | 201,293 | 201,293 | 1,820.0 | 3,325.6 | — | — | 2,460 |
| 14 | 32 + 0 | adaptive | 207,105 | 207,105 | 1,736.7 | 3,013.4 | — | — | 2,436 |
| 14 | 32 + 0 | priority | 198,047 | 198,047 | 1,831.8 | 3,495.6 | — | — | 2,435 |
| 6 | 24 + 8 | stock | 522,854 | 73,174 | 2,384.6 | 3,727.3 | 2,836.9 | 4,289.6 | 1,046 |
| 6 | 24 + 8 | repeat | 639,884 | 91,710 | 1,847.5 | 2,852.4 | 2,352.4 | 3,305.7 | 999 |
| 6 | 24 + 8 | adaptive | 586,998 | 96,358 | 1,793.6 | 2,851.6 | 2,520.7 | 3,696.0 | 1,041 |
| 6 | 24 + 8 | priority | 601,245 | 99,187 | 1,804.6 | 3,567.2 | 2,461.4 | 4,161.2 | 1,045 |
| 14 | 24 + 8 | stock | 525,497 | 74,137 | 2,242.3 | 3,267.5 | 2,695.0 | 3,909.7 | 1,090 |
| 14 | 24 + 8 | repeat | 574,218 | 81,215 | 2,095.4 | 3,276.4 | 2,652.0 | 3,765.4 | 1,064 |
| 14 | 24 + 8 | adaptive | 456,668 | 73,719 | 2,357.4 | 4,087.8 | 3,114.7 | 4,641.7 | 1,118 |
| 14 | 24 + 8 | priority | 566,819 | 92,388 | 1,859.4 | 3,076.8 | 2,602.9 | 3,971.5 | 1,069 |
| 6 | 48 + 16 | stock | 656,370 | 94,813 | 2,124.4 | 3,433.3 | 2,770.6 | 4,203.8 | 1,025 |
| 6 | 48 + 16 | repeat | 644,301 | 94,096 | 2,269.9 | 3,887.4 | 3,093.5 | 4,863.7 | 1,033 |
| 6 | 48 + 16 | adaptive | 596,886 | 88,409 | 2,659.7 | 3,777.6 | 3,607.8 | 4,721.1 | 1,043 |
| 6 | 48 + 16 | priority | 624,543 | 98,138 | 2,206.7 | 4,271.5 | 3,185.2 | 5,928.1 | 1,038 |
| 14 | 48 + 16 | stock | 555,243 | 79,092 | 2,689.2 | 3,710.4 | 3,365.4 | 4,692.7 | 1,105 |
| 14 | 48 + 16 | repeat | 566,379 | 83,571 | 2,575.0 | 3,755.3 | 3,406.8 | 4,978.2 | 1,071 |
| 14 | 48 + 16 | adaptive | 606,318 | 90,085 | 2,408.8 | 3,907.4 | 3,114.9 | 5,231.2 | 1,098 |
| 14 | 48 + 16 | priority | 583,844 | 91,068 | 2,494.1 | 3,702.0 | 3,425.1 | 5,827.1 | 1,101 |
| 6 | 96 + 32 | stock | 605,753 | 88,627 | 3,643.3 | 5,337.9 | 5,311.3 | 7,678.8 | 1,136 |
| 6 | 96 + 32 | repeat | 635,482 | 94,535 | 3,190.3 | 5,119.1 | 4,668.1 | 6,920.9 | 1,128 |
| 6 | 96 + 32 | adaptive | 572,246 | 87,267 | 3,865.5 | 5,275.8 | 5,505.7 | 7,654.6 | 1,172 |
| 6 | 96 + 32 | priority | 500,021 | 76,880 | 4,369.0 | 7,822.6 | 6,628.9 | 10,265.9 | 1,232 |
| 14 | 96 + 32 | stock | 627,162 | 93,095 | 3,207.7 | 4,790.3 | 4,553.2 | 6,486.9 | 1,131 |
| 14 | 96 + 32 | repeat | 644,774 | 96,242 | 2,864.5 | 4,118.3 | 4,203.6 | 5,566.7 | 1,134 |
| 14 | 96 + 32 | adaptive | 625,975 | 93,280 | 3,352.3 | 4,268.8 | 4,717.0 | 6,285.8 | 1,135 |
| 14 | 96 + 32 | priority | 648,806 | 99,962 | 2,975.9 | 4,923.8 | 4,385.2 | 7,542.5 | 1,129 |

### Within-round changes

| Singles + bursts | Build | Metric | A/A gap | vs. stock | vs. repeat | Beats both |
|---:|---|---|---:|---:|---:|---:|
| 32 + 0 | adaptive | Single p99 | 15.7% | -1.7% | +11.4% | 2/8 |
| 32 + 0 | adaptive | Single p99.9 | 13.9% | -1.3% | +7.0% | 2/8 |
| 32 + 0 | adaptive | Total req/s | 5.6% | -7.2% | -4.9% | 2/8 |
| 32 + 0 | priority | Single p99 | 15.7% | +0.2% | +7.4% | 2/8 |
| 32 + 0 | priority | Single p99.9 | 13.9% | +4.5% | +9.1% | 1/8 |
| 32 + 0 | priority | Total req/s | 5.6% | -4.1% | -2.5% | 2/8 |
| 24 + 8 | adaptive | Single p99 | 12.1% | -7.8% | +6.6% | 3/8 |
| 24 + 8 | adaptive | Single p99.9 | 15.9% | +1.1% | +1.1% | 3/8 |
| 24 + 8 | adaptive | Single req/s | 22.1% | +8.1% | +7.8% | 4/8 |
| 24 + 8 | adaptive | Burst req/s | 22.5% | -8.8% | -8.3% | 0/8 |
| 24 + 8 | adaptive | Total req/s | 22.5% | -6.5% | -5.9% | 0/8 |
| 24 + 8 | adaptive | Burst p99.9 | 21.1% | +8.2% | +12.6% | 2/8 |
| 24 + 8 | priority | Single p99 | 12.1% | -13.3% | -0.4% | 5/8 |
| 24 + 8 | priority | Single p99.9 | 15.9% | -7.1% | +3.9% | 3/8 |
| 24 + 8 | priority | Single req/s | 22.1% | +25.3% | +8.1% | 6/8 |
| 24 + 8 | priority | Burst req/s | 22.5% | +5.4% | -8.5% | 1/8 |
| 24 + 8 | priority | Total req/s | 22.5% | +8.2% | -6.1% | 1/8 |
| 24 + 8 | priority | Burst p99.9 | 21.1% | +1.5% | +14.7% | 2/8 |
| 48 + 16 | adaptive | Single p99 | 6.8% | +14.0% | +6.8% | 2/8 |
| 48 + 16 | adaptive | Single p99.9 | 9.0% | +10.9% | -4.3% | 2/8 |
| 48 + 16 | adaptive | Single req/s | 7.4% | -1.5% | -1.5% | 3/8 |
| 48 + 16 | adaptive | Burst req/s | 5.1% | -4.7% | -3.4% | 2/8 |
| 48 + 16 | adaptive | Total req/s | 5.3% | -4.3% | -3.4% | 3/8 |
| 48 + 16 | adaptive | Burst p99.9 | 11.8% | +10.4% | -10.9% | 1/8 |
| 48 + 16 | priority | Single p99 | 6.8% | +0.9% | +2.6% | 2/8 |
| 48 + 16 | priority | Single p99.9 | 9.0% | +19.8% | +19.6% | 1/8 |
| 48 + 16 | priority | Single req/s | 7.4% | +6.5% | +3.3% | 4/8 |
| 48 + 16 | priority | Burst req/s | 5.1% | -4.0% | -5.0% | 2/8 |
| 48 + 16 | priority | Total req/s | 5.3% | -2.5% | -3.8% | 2/8 |
| 48 + 16 | priority | Burst p99.9 | 11.8% | +39.6% | +16.9% | 1/8 |
| 96 + 32 | adaptive | Single p99 | 14.7% | +23.0% | +11.0% | 1/8 |
| 96 + 32 | adaptive | Single p99.9 | 9.3% | +10.8% | -2.1% | 4/8 |
| 96 + 32 | adaptive | Single req/s | 5.6% | -6.1% | -4.2% | 1/8 |
| 96 + 32 | adaptive | Burst req/s | 6.3% | -5.8% | -3.8% | 1/8 |
| 96 + 32 | adaptive | Total req/s | 6.2% | -6.0% | -4.2% | 1/8 |
| 96 + 32 | adaptive | Burst p99.9 | 7.8% | +13.6% | +20.2% | 2/8 |
| 96 + 32 | priority | Single p99 | 14.7% | +19.7% | +12.0% | 0/8 |
| 96 + 32 | priority | Single p99.9 | 9.3% | +18.2% | +24.0% | 1/8 |
| 96 + 32 | priority | Single req/s | 5.6% | -5.9% | -7.6% | 1/8 |
| 96 + 32 | priority | Burst req/s | 6.3% | -8.0% | -9.6% | 0/8 |
| 96 + 32 | priority | Total req/s | 6.2% | -7.7% | -9.3% | 0/8 |
| 96 + 32 | priority | Burst p99.9 | 7.8% | +32.9% | +26.6% | 1/8 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux x86-64, taskset, and strace with delay injection, TCP endpoint decoding, and --kill-on-exit support. Start in the repository root. For a different host, supply two disjoint CPU groups to each timed run in opposite orders. The counter probe uses the first run's CPU groups. The ordering check requires complete batches with a chance to reorder readers. It rejects captures in which the intended boundaries were missed.

```sh
set -eu
out=$(mktemp -d)
make rust-client
python3 -B bench/fairness_build.py --adaptive --out "$out/bin"
for name in adaptive priority; do
    AKASHI_TEST_BINARY="$out/bin/$name/akashi_cli" python3 -B tests/runtime.py Runtime
    python3 -B bench/depth.py "$out/bin/$name/rason_server" \
        --baseline "$out/bin/stock/rason_server" --out "$out/$name.json"
done
python3 -B bench/scheduling_io.py --bin "$out/bin" --out "$out/io.json"
make fairness ARGS="--adaptive --bin $out/bin --out $out/timing.json"
make fairness ARGS="--adaptive --bin $out/bin --group 6 0-5 --group 14 8-13 --out $out/replay.json"
python3 -B bench/scheduling_probe.py --bin "$out/bin" --timing "$out/timing.json" --out "$out/probe.json"
python3 -B bench/scheduling_report.py "$out"
```
