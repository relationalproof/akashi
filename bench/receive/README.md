# What happens after the server callback?

**Check the load generator before tuning Akashi's socket writes.** In the [previous study](../turn-wait/README.md), 45.05% of elapsed time in the slowest single POSTs fell between the end of the server callback and client validation. We repeated that workload with ordinary reads and a Linux receive probe.

All client workers were off CPU for 81.74% of post-callback tail time with ordinary reads and 90.28% with timestamped reads.

With the probe, every single response had a kernel receive timestamp by the end of the server callback. Of the remaining time in the slowest singles, **83.37%** elapsed before the read task's wake notification and **16.45%** between notification and the successful read poll. The final HTTP parsing and validation step took **0.03%**. These are shares of the post-callback interval in this capture. They cannot be applied directly to the earlier 45.05%.

![Post-callback share for each of 16 adjacent pairs, comparing ordinary reads with timestamped reads](pairs.svg)

## Workload and matching

32 captures with 802,352 singles. The timestamped client recorded 391,688 singles and matched 391,613 task notifications. 391,688 kernel timestamps fell at or before callback completion. 0 singles needed multiple reads. Mean time from the first server write attempt to the kernel timestamp was 1.97 µs.

The [capture runner](../receive_capture.py) uses the same 95% batch mix, 32 persistent loopback sockets and four server configurations as the [callback experiment](../turns/README.md). Each socket sends 95% of logical POSTs in batches of eight and 5% as singles. Only singles enter this analysis. Each exchange waits for validation of the complete response or batch before the next write. Each run uses a fresh worker, one second of traffic without warmup, and a drain through the end of each socket's cycle.

CPU 14 uses six Tokio workers on CPUs 8–13. CPU 6 uses CPUs 0–5. Each placement and build gets two pairs of adjacent runs. The second round reverses the order of ordinary and timestamped reads within each pair. Both modes record Linux perf switch events for the client threads and use the same [disposable worker](../turn_trace_build.py) with an extra timestamp before the first write attempt in each callback. No tracing code runs in the public server.

The [join](../receive_join.py) matches client port and socket order, replays batch splits and continuations, and checks the timestamp sequence. For each capture we select all singles at or above its own p99.9 from the start of the client write through validation. Ties are included. We sum durations for this same set at every stage. Simultaneous requests can overlap the same scheduling event.

## Where the receive time went

**After callback** uses total elapsed client time as its denominator. The next six columns divide only the time after the callback into consecutive intervals. The last row includes all timestamped singles. Other rows use the end-to-end tail.

| Sample | Singles | After callback | Delivery | To wake | To poll | Unmarked | Read | Validation |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 8 KiB | 76 | 57.17% | 0.00% | 88.10% | 11.64% | 0.00% | 0.25% | 0.01% |
| 9 KiB | 117 | 60.32% | 0.00% | 86.31% | 13.61% | 0.00% | 0.06% | 0.01% |
| 9 KiB / 4 | 119 | 28.34% | 0.00% | 71.56% | 28.21% | 0.00% | 0.17% | 0.06% |
| 9 KiB / 2 | 90 | 8.75% | 0.00% | 55.88% | 43.48% | 0.00% | 0.51% | 0.14% |
| Pooled tail | 402 | 41.26% | 0.00% | 83.37% | 16.45% | 0.00% | 0.16% | 0.03% |
| All singles | 391,688 | 19.52% | 0.00% | 63.17% | 34.58% | 0.07% | 1.64% | 0.55% |

The Linux [probe](../client/src/pipeline/receive_probe.rs) uses SO_TIMESTAMPNS and recvmsg for individual responses. The kernel timestamp measures software reception on loopback. The first write attempt to that timestamp includes work in the send path. An external network would add other sources of delay.

- **Delivery** ends at the first read's kernel timestamp. Delivery that overlaps the callback contributes zero here.
- **To wake** ends when the waker registered with Tokio for the preceding pending read is invoked. This can include network stack processing, event delivery and time before the runtime processes readiness.
- **To poll** ends at entry to the read poll that gets the first bytes. Task notification and Linux thread wakeup are separate events.
- **Unmarked** covers the interval from receipt to poll when the read was immediately ready or a notification could not be placed between receipt and poll.
- **Read** covers the successful read poll through the last read, including the probe's control-message handling.
- **Validation** covers the remaining HTTP framing, status and body checks after the last read. Every timestamped single fit in one read.

Each interval starts no earlier than callback completion and ends no later than client validation. When validation finishes first, all six intervals are zero.

## Client scheduling

We intersect complete perf switch-out and switch-in pairs for each client thread. The first two columns cover time from receipt to notification after clipping. The last two cover notification to poll. Each preemption column is a subset of its preceding column, with the same denominator.

| Sample | All workers off CPU before wake | With preemption | Reader off CPU after wake | With preemption |
|---|---:|---:|---:|---:|
| 8 KiB | 98.78% | 6.66% | 82.16% | 60.83% |
| 9 KiB | 97.34% | 18.05% | 88.48% | 80.36% |
| 9 KiB / 4 | 95.51% | 12.14% | 85.26% | 61.02% |
| 9 KiB / 2 | 90.87% | 73.31% | 88.90% | 78.33% |
| Pooled tail | 97.43% | 14.95% | 86.20% | 70.60% |
| All singles | 69.52% | 39.74% | 67.07% | 56.89% |

Before notification, all six Tokio workers must have overlapping off-CPU intervals to count. The preempted subset requires at least one explicit preemption flag. After notification, we follow the thread that ultimately reads the bytes. Tokio can move a task between threads. Overlap with that thread's switch interval does not prove the task had already been assigned to it. A switch without a preemption flag can include time asleep and time waiting to run after a wakeup. These records cannot distinguish those two intervals.

## Observer effects and sensitivity

The ordinary client uses Tokio's normal TCP read. The probe adds a socket option, a wrapped waker, extra clock reads and a recvmsg path for singles. The [observations](observations.json) include both modes. Throughput and single p99.9 changes are medians of paired probe-to-ordinary ratios minus one. The last two columns give the pooled post-callback share of total tail time for each mode.

| Build | Pairs | POSTs/s change | Single p99.9 change | Ordinary share | Probe share |
|---|---:|---:|---:|---:|---:|
| 8 KiB | 4 | -14.84% | +55.18% | 37.43% | 57.17% |
| 9 KiB | 4 | +4.44% | -6.17% | 20.83% | 60.32% |
| 9 KiB / 4 | 4 | +4.44% | -15.46% | 9.09% | 28.34% |
| 9 KiB / 2 | 4 | -14.32% | +79.97% | 12.24% | 8.75% |
| All pairs | 16 | -1.99% | +18.17% | 18.24% | 41.26% |

The median post-callback share per capture was 13.57% with ordinary reads and 30.10% with the probe. The median share of the post-callback interval up to notification was 66.54%. Excluding the two probes with the most total post-callback tail time leaves 352 tail samples. The post-callback share becomes 26.30%, with 68.66% of that time up to notification.

The one-minute host load at capture start ranged from 111.6 to 128.4 on this shared machine. The difference between modes includes host variation. The paired results make the instrumentation cost and trial variability important to consider when interpreting the breakdown. For a follow-up, compare the same worker and request stream with different client thread placements and verify client wakeup behavior before drawing server performance conclusions.

## Reproduce

Use the [test prerequisites](../../README.md#tests) on Linux with TCP receive timestamps, taskset, SMT topology information and permission to record perf switch events for a child process. Select alternative placements with two `--group SERVER CLIENTS` arguments in `ARGS`. Keep the output outside the repository. The raw callback and client switch logs used 721 MiB here.

```sh
out=$(mktemp -d)
make receive OUT="$out"
```

Replay the checked-in summaries and figure without running a server.

```sh
python3 -B bench/receive_report.py bench/receive/observations.json --chart /tmp/akashi-receive.svg
```
