# Event batches and JSON POST latency

The [six-server run](../concurrency.md) showed Akashi's highest median p99 at 128 connections. We used 128 and 256 persistent connections for separate tests of how many ready events the worker should fetch per `epoll_wait` call.

**We kept the default of 64 events.** In the two-build follow-up, 128 events reduced paired p99 by 4.4% at 128 connections but cost 5.8% in throughput. At 256 connections, throughput rose 3.6% and p99 rose 0.5%. Paired p99.9 increased by 10.6% and 6.4%, respectively. The shared host showed substantial variation in runnable wait. These results do not support a general reduction in tail latency by changing the batch limit alone.

## What changed

The [builder](../batches.py) makes disposable copies of the library and CLI. Only the size of the event buffer, its event limit and the corresponding timestamp scratch array vary. The listener accepts at most 64 connections on each ready event in every build. All workers still timestamp successful I/O at the end of a batch. A larger limit allows more sockets to be serviced before the next poll, and can delay that shared timestamp. It does not require the kernel to wait for a full batch.

| Four-build trial label | Maximum events |
|---|---:|
| baseline | 64 (the binary from the six-server comparison) |
| current | 16 |
| events128 | 128 |
| events256 | 256 |

The [socket tests](../../tests/runtime.py) check progress with 257 active connections, including 128 that withhold the last byte of a JSON body until all 129 other responses arrive. Each candidate also ran the queued readiness and backpressure tests.

## Worker scheduling

For each connection count, the [trace driver](../tail.py) aligned client request intervals with Linux scheduler switches on the baseline worker. Each capture includes four trials with 500 ms of warmup and 1,500 ms of measurement. We used a fixed threshold of 5 ms in both captures. The final column requires an explicit preemption followed by time off CPU covering at least half the request duration.

| Connections | Requests | At least 5 ms | Worker off CPU for at least half | Preempted for at least half |
|---|---:|---:|---:|---:|
| [128](trace128.json) | 535,909 | 14,843 | 6,176 (41.6%) | 2,586 (17.4%) |
| [256](trace.json) | 474,567 | 72,144 | 16,936 (23.5%) | 4,159 (5.8%) |

Several requests can span the same switch. The traces do not identify which connection the worker was servicing, how long requests waited in a queue, or whether the load client was runnable. These captures were separate from the comparisons below.

## Paired trials

The [profiler](../profile.py) rotated four binaries over 12 rounds per connection count. Each occupied each position three times and followed each other binary three times within rounds. The server used CPU 5. The Go client used CPUs 8–13 and checked the status and body of every response. Each trial used a fresh server, a separate 300 ms warmup, and one second of measurement. The client allowed one outstanding request per connection.

The first two columns of numbers are medians. The change is the median of the candidate-to-baseline ratios within each round minus one. Lower times and higher throughput count as improvements. Each comparison uses the 64-event build as its baseline. The two sets of rounds ran at different times on a shared host.

### 128 connections

In these [trials](rotation128.json), the one-minute load average ranged from 73.3 to 89.6. Server runnable wait ranged from 9 to 694 ms per trial.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| current CPU µs/request | 5.44 | 5.57 | +0.2% | 6/12 |
| current Requests/s | 76,218.50 | 76,347.00 | +1.2% | 6/12 |
| current p50 µs | 1,077.60 | 1,095.80 | +0.1% | 6/12 |
| current p99 µs | 10,430.02 | 9,347.23 | +3.2% | 5/12 |
| current p99.9 µs | 17,734.28 | 17,459.76 | +5.7% | 4/12 |
| events128 CPU µs/request | 5.44 | 5.36 | +0.4% | 5/12 |
| events128 Requests/s | 76,218.50 | 75,960.50 | +2.9% | 7/12 |
| events128 p50 µs | 1,077.60 | 1,068.06 | +0.8% | 4/12 |
| events128 p99 µs | 10,430.02 | 10,137.53 | -8.7% | 7/12 |
| events128 p99.9 µs | 17,734.28 | 16,727.66 | +0.9% | 6/12 |
| events256 CPU µs/request | 5.44 | 5.62 | +1.1% | 5/12 |
| events256 Requests/s | 76,218.50 | 66,853.50 | +0.6% | 6/12 |
| events256 p50 µs | 1,077.60 | 1,231.94 | +6.8% | 4/12 |
| events256 p99 µs | 10,430.02 | 9,730.90 | -9.9% | 8/12 |
| events256 p99.9 µs | 17,734.28 | 16,919.69 | -8.8% | 8/12 |

### 256 connections

In these [trials](rotation.json), the one-minute load average ranged from 88.5 to 101.7. Server runnable wait ranged from 67 to 651 ms per trial.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| current CPU µs/request | 6.08 | 6.22 | -1.5% | 7/12 |
| current Requests/s | 74,145.50 | 68,195.00 | -0.2% | 6/12 |
| current p50 µs | 2,449.83 | 2,259.69 | -10.5% | 8/12 |
| current p99 µs | 19,859.77 | 21,920.42 | +12.2% | 6/12 |
| current p99.9 µs | 35,209.93 | 35,730.17 | +2.5% | 6/12 |
| events128 CPU µs/request | 6.08 | 6.27 | +2.5% | 6/12 |
| events128 Requests/s | 74,145.50 | 80,929.00 | +5.6% | 7/12 |
| events128 p50 µs | 2,449.83 | 2,416.82 | +1.9% | 6/12 |
| events128 p99 µs | 19,859.77 | 19,494.17 | -3.3% | 7/12 |
| events128 p99.9 µs | 35,209.93 | 29,105.59 | -10.5% | 6/12 |
| events256 CPU µs/request | 6.08 | 6.03 | -0.9% | 7/12 |
| events256 Requests/s | 74,145.50 | 74,756.00 | -4.2% | 4/12 |
| events256 p50 µs | 2,449.83 | 1,932.70 | -6.9% | 7/12 |
| events256 p99 µs | 19,859.77 | 21,206.75 | +1.3% | 6/12 |
| events256 p99.9 µs | 35,209.93 | 33,806.66 | -5.1% | 9/12 |

## Two-build follow-up

The 128-event candidate had a lower paired median p99 and higher throughput at both connection counts in the four-build experiment. Its p99 improved in seven of twelve pairs at each count. For p99.9, exactly six pairs improved at each count. We repeated just this comparison with the same binaries, alternating the order across twelve rounds per connection count. In these two tables **Current** is the 128-event candidate and **Baseline** is the 64-event default.

### [128 connections](repeat128.json)

Server runnable wait ranged from 473 to 742 ms per trial.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 6.44 | 6.76 | +3.0% | 5/12 |
| Requests/s | 31,117.00 | 32,637.50 | -5.8% | 5/12 |
| p50 µs | 3,619.96 | 3,408.75 | +2.2% | 6/12 |
| p99 µs | 12,389.42 | 12,845.33 | -4.4% | 7/12 |
| p99.9 µs | 16,535.04 | 17,100.57 | +10.6% | 5/12 |

### [256 connections](repeat256.json)

Server runnable wait ranged from 64 to 784 ms per trial.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 6.27 | 6.35 | +1.6% | 4/12 |
| Requests/s | 66,177.50 | 74,524.00 | +3.6% | 7/12 |
| p50 µs | 2,956.44 | 2,642.02 | -3.8% | 9/12 |
| p99 µs | 15,022.03 | 17,085.04 | +0.5% | 6/12 |
| p99.9 µs | 22,022.05 | 25,249.90 | +6.4% | 5/12 |

## Reproduce

Run from the repository root with the Rattle toolchain, Go and Linux perf available. The scheduler capture requires permission to record switches for a child process. The baseline is the regular CLI build.

```sh
make batches ARGS="--out /tmp/akashi-batches"
for size in 16 128 256; do
  AKASHI_TEST_BINARY=/tmp/akashi-batches/events$size python3 -B tests/runtime.py \
    Runtime.test_more_ready_peers_than_batch_slots \
    Runtime.test_json_progress_across_batches Runtime.test_backpressure
done

for n in 256 128; do
  make tail ARGS="--clients $n --threshold-us 5000 --rounds 4 --out /tmp/trace$n.json"
  make profile ARGS="--clients $n --rounds 12 --baseline bazel-bin/cli/akashi_cli --binary /tmp/akashi-batches/events16 --variant events128=/tmp/akashi-batches/events128 --variant events256=/tmp/akashi-batches/events256 --out /tmp/rotation$n.json"
  python3 -B bench/paired.py /tmp/rotation$n.json
done

for n in 128 256; do
  make profile ARGS="--clients $n --rounds 12 --baseline bazel-bin/cli/akashi_cli --binary /tmp/akashi-batches/events128 --out /tmp/repeat$n.json"
  python3 -B bench/paired.py /tmp/repeat$n.json
done
```
