# Socket batching at 400,000 scheduled POSTs/s

**Keep the 8 KiB default.** Increasing the socket read budget to 9 KiB reduced read calls per request in 13 of 18 matched comparisons. It lowered CPU per request in only 8 and improved scheduled p99.9 in 4. The larger buffer made a clear difference when the client sent precisely eight large POSTs together. That result did not carry over consistently to individually scheduled traffic.

With the stock build, increasing the pipeline limit from 8 to 32 reduced CPU per request in five of six comparisons. Scheduled p99.9 improved in only one. Depth 16 beat depth 8 on scheduled p99.9 in three of six comparisons, compared with four of four in the [earlier serial test](../sustained/README.md#does-a-deeper-pipeline-help). Both studies ran on a shared host.

![Server runnable wait against scheduled p99.9 and read calls for all 36 trials](scheduling.svg)

## Why test 9 KiB?

[RattleWire's receive capacity study](https://github.com/relationalproof/RattleWire/blob/3f8a07e7967ee629cbddd9cb86b6b067c4dd78a2/benchmarks/CAPACITY.md) sized a buffer to fit a complete batch of framed WebSocket messages. We tested the same idea with Akashi's HTTP wire format. The [large title case](../posts.py) is 1,152 bytes including the request line, headers and JSON body with a five-digit loopback port. Seven fit in 8,192 bytes with 128 bytes left over. Eight fit exactly in 9,216 bytes.

The [experimental build](../socket_batch_build.py) changes the initial per-connection input buffer, growth increment and maximum bytes requested per read in a temporary copy of the [epoll loop](../../src/runtime.rt). It adds 1 KiB per initial input buffer. The HTTP header limit remains 8 KiB and the total request limit remains 72 KiB. Both builds decode all complete requests in the input buffer and flush their responses together. Both preserve partial writes. The study uses Akashi's native event loop throughout.

## Scheduled arrivals

The [runner](../socket_batch.py) uses the same stock Rason server and Rust client binaries as the [sustained study](../sustained/trials.json). The [36 timed trials](trials.json) cover 72,000,000 measured replies and 14,400,000 warmup replies. The one-minute host load average at trial start ranged from 30.1 to 56.8.

Each trial starts a fresh single-worker server, checks its JSON API and opens 64 persistent HTTP/1.1 connections. The client releases 400,000 requests/s for one second of warmup and five seconds of measurement. It assigns the four POST cases round-robin to sockets. Each socket repeats one case. Each request gets its own write. A reply immediately frees one slot in the sliding window. The client validates every status and response body, including late replies.

One CPU group runs at a time. CPU 14 uses pacer 8 and workers 9–13. CPU 6 uses pacer 0 and workers 1–5. Each group shares an L3 cache. The groups rotate depth order across three rounds and use opposite orders within a round. The builds run back to back at each depth and swap order between groups. Each build goes first three times at each depth.

### Paired changes

Each change is the median of per-pair ratios minus one. The first configuration in the label is the numerator. Pairs match CPU and round, plus depth for build comparisons or build for depth comparisons. Parentheses count strict improvements. Higher throughput and lower latency, CPU time and call frequency count as improvements. Approximate zero means a change smaller than 0.05% in magnitude.

| Comparison | Throughput | Scheduled p99.9 | CPU/req | Read calls/req |
|---|---:|---:|---:|---:|
| Depth 8, 9 vs. 8 KiB | ≈0% (3/6) | +260.3% (1/6) | -3.9% (4/6) | -31.2% (5/6) |
| Depth 16, 9 vs. 8 KiB | ≈0% (3/6) | +347.8% (1/6) | +1.2% (2/6) | -21.6% (4/6) |
| Depth 32, 9 vs. 8 KiB | ≈0% (4/6) | +40.5% (2/6) | +4.1% (2/6) | -12.8% (4/6) |
| 8 KiB, depth 16 vs. 8 | ≈0% (3/6) | +636.2% (3/6) | +0.3% (3/6) | -20.7% (5/6) |
| 8 KiB, depth 32 vs. 8 | ≈0% (2/6) | +1547.3% (1/6) | -4.9% (5/6) | -21.5% (4/6) |
| 9 KiB, depth 16 vs. 8 | ≈0% (3/6) | +24.9% (2/6) | +0.3% (3/6) | -5.2% (3/6) |
| 9 KiB, depth 32 vs. 8 | ≈0% (2/6) | +46.2% (3/6) | -4.0% (4/6) | +4.0% (2/6) |

### Time on CPU and time waiting

Linux schedstat measures time the single worker ran and time it was runnable but waiting to be scheduled. Neither includes time asleep waiting for socket I/O. Both counters bracket the client invocation and include warmup and drain. The Linux process I/O counters record read calls, including calls that return no payload. We check the total bytes read against the exact wire lengths at the assigned port.

**Scheduled p99.9** covers the interval from the scheduled arrival to the complete reply, including late client releases and queuing. **Responses/s** divides all validated replies by the scheduled period plus drain. Throughput can remain near the offered rate even when the queue grows and later recovers. The table gives separate medians across three trials per cell.

| CPU | Depth | Buffer | Responses/s | Scheduled p99.9 ms | CPU ns/req | Runnable wait ns/req | Read calls/1k |
|---:|---:|---|---:|---:|---:|---:|---:|
| 14 | 8 | 8 KiB | 399,745 | 8.269 | 1,572 | 55 | 504.5 |
| 14 | 8 | 9 KiB | 399,947 | 74.242 | 1,495 | 75 | 367.5 |
| 14 | 16 | 8 KiB | 399,092 | 57.982 | 1,539 | 269 | 341.4 |
| 14 | 16 | 9 KiB | 399,879 | 869.722 | 1,260 | 893 | 140.1 |
| 14 | 32 | 8 KiB | 399,870 | 109.764 | 1,508 | 285 | 263.9 |
| 14 | 32 | 9 KiB | 399,948 | 33.501 | 1,556 | 167 | 369.0 |
| 6 | 8 | 8 KiB | 399,897 | 10.299 | 1,558 | 138 | 482.8 |
| 6 | 8 | 9 KiB | 399,932 | 537.785 | 1,451 | 432 | 245.7 |
| 6 | 16 | 8 KiB | 399,939 | 21.740 | 1,541 | 234 | 377.9 |
| 6 | 16 | 9 KiB | 399,947 | 106.492 | 1,537 | 146 | 401.9 |
| 6 | 32 | 8 KiB | 399,757 | 76.660 | 1,524 | 211 | 426.0 |
| 6 | 32 | 9 KiB | 399,753 | 429.672 | 1,456 | 394 | 264.4 |

In 15 of 18 build comparisons, runnable wait per request and scheduled p99.9 moved in the same direction. A delayed worker can find more queued data on its next read. These observations cannot isolate the effect of the read budget from scheduling. No outliers were removed.

## Independent read and write counters

The [counter runs](probes.json) use two separately compiled servers with [read histograms and write counters](../windows/count.patch) extended through depth 32. We record positive socket reads, including reads that complete no requests, and successful writes. Each histogram bin counts how many reads completed that many requests. The [audit](../socket_batch_probe.py) checks the histogram, connections, total requests, bytes received and bytes sent against the four wire cases and the measured response sizes. The timed server's Linux write counter stayed at zero in a pilot, so write counts come from these separate runs.

### Individually scheduled POSTs

The counter runs repeat the timing order with 300 ms of warmup and one second of measured arrivals. Each row pools the counts from three runs including warmup. The 36 runs validated 18,720,000 responses. The positive read and write counts matched in these runs. Partial requests or writes can make the two counts differ in other workloads.

| CPU | Depth | Buffer | POSTs/read | Replies/write | POSTs in multi-request reads | POSTs in reads completing ≥ 8 |
|---:|---:|---|---:|---:|---:|---:|
| 14 | 8 | 8 KiB | 1.73 | 1.73 | 64.1% | 8.8% |
| 14 | 8 | 9 KiB | 1.95 | 1.95 | 71.9% | 17.2% |
| 14 | 16 | 8 KiB | 2.06 | 2.06 | 67.6% | 24.9% |
| 14 | 16 | 9 KiB | 1.72 | 1.72 | 57.2% | 21.7% |
| 14 | 32 | 8 KiB | 3.24 | 3.24 | 89.5% | 29.5% |
| 14 | 32 | 9 KiB | 2.60 | 2.60 | 80.7% | 33.5% |
| 6 | 8 | 8 KiB | 2.07 | 2.07 | 68.8% | 28.7% |
| 6 | 8 | 9 KiB | 1.72 | 1.72 | 60.4% | 20.4% |
| 6 | 16 | 8 KiB | 2.06 | 2.06 | 71.7% | 18.2% |
| 6 | 16 | 9 KiB | 1.80 | 1.80 | 61.9% | 20.2% |
| 6 | 32 | 8 KiB | 1.96 | 1.96 | 71.5% | 12.4% |
| 6 | 32 | 9 KiB | 1.58 | 1.58 | 53.6% | 13.0% |

### Complete batches of large POSTs

The client writes one complete batch to a single connection, reads and validates every reply, then repeats for 128 batches. Across both CPUs the two builds used one read and one write for seven requests. For eight requests the larger buffer halved both counts. For 16 and 32 requests it saved one read and one write per batch. TCP segmentation can change these counts.

| CPU | Batch | Buffer | POSTs | Reads | Writes | POSTs/read | Replies/write |
|---:|---:|---|---:|---:|---:|---:|---:|
| 14 | 7 | 8 KiB | 896 | 128 | 128 | 7.00 | 7.00 |
| 14 | 7 | 9 KiB | 896 | 128 | 128 | 7.00 | 7.00 |
| 14 | 8 | 8 KiB | 1,024 | 256 | 256 | 4.00 | 4.00 |
| 14 | 8 | 9 KiB | 1,024 | 128 | 128 | 8.00 | 8.00 |
| 14 | 16 | 8 KiB | 2,048 | 384 | 384 | 5.33 | 5.33 |
| 14 | 16 | 9 KiB | 2,048 | 256 | 256 | 8.00 | 8.00 |
| 14 | 32 | 8 KiB | 4,096 | 640 | 640 | 6.40 | 6.40 |
| 14 | 32 | 9 KiB | 4,096 | 512 | 512 | 8.00 | 8.00 |
| 6 | 7 | 9 KiB | 896 | 128 | 128 | 7.00 | 7.00 |
| 6 | 7 | 8 KiB | 896 | 128 | 128 | 7.00 | 7.00 |
| 6 | 8 | 9 KiB | 1,024 | 128 | 128 | 8.00 | 8.00 |
| 6 | 8 | 8 KiB | 1,024 | 256 | 256 | 4.00 | 4.00 |
| 6 | 16 | 9 KiB | 2,048 | 256 | 256 | 8.00 | 8.00 |
| 6 | 16 | 8 KiB | 2,048 | 384 | 384 | 5.33 | 5.33 |
| 6 | 32 | 9 KiB | 4,096 | 512 | 512 | 8.00 | 8.00 |
| 6 | 32 | 8 KiB | 4,096 | 640 | 640 | 6.40 | 6.40 |

## Timing the boundary

At eight large POSTs per batch, 9 KiB improved throughput and reduced CPU per request in all eight matched pairs. Median paired throughput rose **42.2%**, CPU per request fell **17.3%** and read calls per request fell **50.0%**. Batch p99 rose 5.2% at the median. At seven requests, throughput fell 8.6% and CPU per request rose 9.2% at the median. This puts a limit on the benefit of sizing a buffer for a specific message boundary. The 32 controls validated 33,224,168 measured replies. Host load ranged from 23.8 to 30.7.

The [closed-loop control](../socket_batch_control.py) sends complete batches of seven or eight large POSTs on 32 persistent connections. Each connection waits for its full batch before sending another. A separate 300 ms warmup precedes a one-second measurement on new connections. The server stays pinned to one CPU and the client uses the six other CPUs in its group. Each group crosses both depth orders with both build orders over four rounds. The [32 trials](control.json) report batch latency from write start to last reply. Throughput uses the actual elapsed time including drain. CPU and scheduler wait exclude warmup here.

| Comparison | Throughput | Batch p99 | CPU/req | Read calls/req |
|---|---:|---:|---:|---:|
| Depth 7, 9 vs. 8 KiB | -8.6% (3/8) | +11.0% (3/8) | +9.2% (3/8) | ≈0% (3/8) |
| Depth 8, 9 vs. 8 KiB | +42.2% (8/8) | +5.2% (3/8) | -17.3% (8/8) | -50.0% (8/8) |

| CPU | Depth | Buffer | Responses/s | Batch p99 ms | CPU ns/req | Runnable wait ns/req | Read calls/1k |
|---:|---:|---|---:|---:|---:|---:|---:|
| 14 | 7 | 8 KiB | 1,243,560 | 0.339 | 648 | 1 | 142.9 |
| 14 | 7 | 9 KiB | 1,206,721 | 0.399 | 663 | 1 | 142.9 |
| 14 | 8 | 8 KiB | 785,563 | 0.568 | 875 | 5 | 250.0 |
| 14 | 8 | 9 KiB | 1,048,328 | 0.617 | 775 | 3 | 125.0 |
| 6 | 7 | 8 KiB | 1,127,179 | 0.488 | 709 | 6 | 142.9 |
| 6 | 7 | 9 KiB | 901,906 | 0.661 | 887 | 7 | 142.9 |
| 6 | 8 | 8 KiB | 754,534 | 0.521 | 930 | 6 | 250.0 |
| 6 | 8 | 9 KiB | 1,159,284 | 0.534 | 696 | 5 | 125.0 |

## Reproduce

Install the [test prerequisites](../../README.md#tests) on Linux with taskset and readable per-process schedstat and I/O counters. Use a fresh directory. To change the CPU placements, add two `--group SERVER CLIENTS` options in `ARGS`.

```sh
out=$(mktemp -d)
make socket-batch OUT="$out"
python3 -B bench/socket_batch_report.py bench/socket-batch --chart "$out/published.svg"
```

The last command replays the checked-in data without starting any servers.
