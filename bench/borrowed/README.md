# Borrowing worker buffers

**Keep per-connection buffers as the default.** Borrowing worker buffers cut median resident memory by 90.3% after 1,024 complete POSTs. When all 1,024 requests were waiting for one last byte, the reduction was 78.2%. Under the same conditions the earlier shared-buffer build retained 9,276 KiB and the borrowed build retained 2,318 KiB.

## Tail latency at a glance

Each cell shows the median of paired changes **relative to the default**. Negative values mean lower cost or latency. The two pacing configurations ran at different times on a busy loopback host. All eight comparisons include the same three executables.

| Server CPU | Pacing | Requests/s | Rounds | CPU/request | Scheduled p99.9 | From send p99.9 |
|---:|---|---:|---:|---:|---:|---:|
| 14 | Dedicated | 10,000 | 12 | -3.5% | -38.6% | -2.7% |
| 14 | Dedicated | 30,000 | 12 | +0.1% | +14.6% | +11.0% |
| 6 | Dedicated | 10,000 | 12 | -7.7% | +28.9% | -2.9% |
| 6 | Dedicated | 30,000 | 12 | -6.2% | +41.2% | +6.4% |
| 6 | Shared | 10,000 | 6 | -3.4% | -35.8% | -3.8% |
| 6 | Shared | 30,000 | 6 | -4.8% | +39.5% | +3.7% |
| 14 | Shared | 10,000 | 6 | -0.3% | -15.5% | +11.4% |
| 14 | Shared | 30,000 | 6 | -4.1% | +4.9% | -17.9% |

Across 4,320,000 measured responses in 216 trials, the borrowed build used less CPU per request than the default in 50 of 72 pairs. Scheduled p99.9 fell in 37 pairs and from-send p99.9 fell in 31. Relative to the first experiment, those latency counts were 39 and 34.

At 30,000 requests per second the median paired scheduled p99.9 rose in all four configurations, by 4.9% to 41.2% relative to the default. From-send p99.9 moved in both directions. On CPU 6 with dedicated pacing, release delay accounted for 72.1% of the candidate's tail time at that rate. These results leave the server's contribution uncertain. A follow-up should measure time inside the worker on the same requests while recording how long it waits to run.

## What changed

The [worker timeline study](../timeline/README.md) follows the same requests from scheduled arrival through epoll, processing and response delivery.

The [default worker](../../src/runtime.rt) reserves input and output space on every connection. The [first experiment](../transport/shared.patch) moves a pair of vectors from the worker to a connection and back for a complete request. A stalled request retains the entire input allocation.

The [new experiment](../transport/borrowed.patch) reads into a worker's 8 KiB array. The decoder borrows the bytes read during this event. If a request spans reads, the connection copies its incomplete suffix into a private vector, then appends subsequent reads there. The decoder continues to use offsets. The connection drops the vector when no suffix remains. This costs an extra copy for fragmented input. The limit on logical input stays at 72 KiB. Vector capacity can exceed the current length.

The worker clears its output vector before each decode. A blocked send transfers ownership to the connection and keeps the send offset. Reads resume only once that reply drains. The worker discards an output allocation above 72 KiB after the event. Reused buffers expose only their valid prefixes. The runtime does not erase old bytes.

The [socket regressions](../../tests/runtime.py) cover interleaved partial pipelines, a maximum-size header and body followed by another request, and two simultaneous blocked writers while a third connection makes progress. The [Rason build matched the native CLI](parity.json) on status, headers and body for 14,922 inputs. These are runtime tests. Socket I/O is outside the [formal proofs](../../README.md#what-the-proofs-cover).

## Resident memory

The [six permutations](buffers.json) use one worker on CPU 14 and 1,024 persistent loopback connections. Each connection completes a POST with a 1 KiB title, sends another POST up to its last byte and then supplies that byte. The [runner](../transport.py) waits for all sockets to register and for the receive queues to drain at the partial step. It verifies both responses. Medians come from Linux smaps_rollup, which covers the entire process and excludes kernel socket buffers. Freed allocations can remain resident.

The second table uses a separate GDB trace with 32 connections. Large resizes count heap resize events of at least 1,024 bytes during the first and second bursts with the 1 KiB title. The earlier [RattleWire study](../transport/README.md) describes the setup optimization that all three builds share.

| RSS (KiB) | accept4 | Shared buffers | Borrowed | Reduction vs. accept4 |
|---|---:|---:|---:|---:|
| Accepted | 9,524.0 | 1,048.0 | 1,028.0 | 89.2% |
| Full POST | 10,624.0 | 1,060.0 | 1,034.0 | 90.3% |
| Waiting on last byte | 10,624.0 | 9,276.0 | 2,318.0 | 78.2% |
| Resumed POST | 10,624.0 | 3,156.0 | 2,322.0 | 78.1% |

| Build | accept4 | ioctl | setsockopt | epoll_ctl | First large resizes | Repeat large resizes |
|---|---:|---:|---:|---:|---:|---:|
| accept | 33 | 0 | 32 | 32 | 32 | 0 |
| shared | 33 | 0 | 32 | 32 | 1 | 0 |
| borrowed | 33 | 0 | 32 | 32 | 1 | 0 |

## Saturation

The [closed-loop trials](costs.json) compare the first experiment (baseline) with the borrowed build (Akashi). Each client uses 256 connections on CPUs 8–13 against one worker on CPU 14. A 300 ms warmup precedes a one-second measurement. Linux perf counts user instructions and cycles. Server CPU comes from schedstat.

Instructions per request fell in all 16 pairs. The Go and Rust clients disagree on throughput, CPU time and p99.9. Each change is the median of within-round ratios minus one, so its sign can differ from a comparison of column medians.

4,309,348 responses in 32 trials. Host load ranged from 54.3 to 79.4.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 3,939.99 | 3,723.94 | -4.5% | 6/8 |
| User instructions/req | 9,575.35 | 9,509.52 | -0.7% | 8/8 |
| User cycles/req | 4,763.80 | 4,609.11 | -1.4% | 6/8 |
| Requests/s | 105,329.50 | 116,008.50 | +8.9% | 5/8 |
| p99 µs | 14,941.78 | 13,569.88 | -8.2% | 7/8 |
| p99.9 µs | 22,674.57 | 19,996.76 | -4.2% | 5/8 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 3,287.99 | 3,182.49 | +7.3% | 2/8 |
| User instructions/req | 9,544.08 | 9,484.96 | -0.6% | 8/8 |
| User cycles/req | 4,427.01 | 4,351.34 | +1.9% | 4/8 |
| Requests/s | 150,115.50 | 159,943.00 | -8.3% | 4/8 |
| p99 µs | 5,545.26 | 5,496.42 | +15.2% | 3/8 |
| p99.9 µs | 8,911.68 | 8,241.87 | +9.2% | 3/8 |

## Scheduled arrivals

The [Rust client](../client/src/paced.rs) schedules 10,000 or 30,000 JSON POSTs per second on 256 persistent connections, warms up for 300 ms and measures for one second. Every scheduled request drains and its response is checked. Each six-round block covers all six build orders. Every build occupies each position once per rate order. Each server uses a single worker. CPU time per request includes warmup and connection setup here.

- **Reference** (Akashi) uses the default per-connection buffers.
- **Intermediate** uses the first shared-buffer experiment.
- **Candidate** borrows worker buffers.

Absolute columns show medians. Paired columns show the candidate's median change relative to each other build, followed by the number of rounds with a lower value. Scheduled p99.9 starts at the intended arrival. From-send p99.9 starts when the client begins its write. Both end after the client receives the response. The [stage shares](../pacing/README.md#measurement) use the elapsed time of requests at or above each trial's own scheduled p99.9. Client and kernel scheduling can affect even the from-send interval. The one-minute load average was sampled before each trial.

### Dedicated pacing CPU

These runs pin the pacing thread to one logical CPU. Other processes on the host can still use it. The five client I/O threads share the remaining five CPUs.

[Server CPU 14, pacing CPU 8, I/O CPUs 9–13](cpu14.json)

1,440,000 measured responses in 72 trials. Host load ranged from 64.0 to 85.1.

#### 10,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 8,587.29 | 8,621.15 | 7,995.45 | -3.5% (9/12) | -1.5% (8/12) |
| p50 µs | 33.59 | 33.42 | 31.96 | -7.2% (9/12) | -3.6% (11/12) |
| p99 µs | 3,533.78 | 3,660.33 | 2,322.74 | -25.0% (8/12) | -21.7% (9/12) |
| p99.9 µs | 6,580.64 | 10,145.97 | 4,554.53 | -38.6% (8/12) | -43.7% (10/12) |
| Release p99.9 µs | 3,685.36 | 6,433.00 | 2,780.65 | -25.4% (8/12) | -31.6% (10/12) |
| Send lag p99.9 µs | 4,898.62 | 7,325.67 | 3,490.34 | -29.0% (8/12) | -49.3% (10/12) |
| From send p99.9 µs | 2,575.31 | 2,258.33 | 2,556.79 | -2.7% (7/12) | +19.3% (4/12) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 120 | 47.0% | 0.0% | 10.1% | 42.9% |
| intermediate | 120 | 72.0% | 0.0% | 13.8% | 14.3% |
| candidate | 120 | 49.5% | 0.0% | 15.4% | 35.1% |

#### 30,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 6,242.46 | 5,899.75 | 5,997.95 | +0.1% (6/12) | +1.9% (4/12) |
| p50 µs | 59.05 | 156.20 | 93.50 | +81.4% (5/12) | -20.2% (8/12) |
| p99 µs | 4,658.09 | 4,791.70 | 4,821.21 | +2.3% (6/12) | -15.8% (8/12) |
| p99.9 µs | 11,068.34 | 8,100.92 | 9,225.20 | +14.6% (5/12) | -14.8% (8/12) |
| Release p99.9 µs | 8,493.86 | 4,850.81 | 5,034.87 | +2.7% (5/12) | -33.6% (9/12) |
| Send lag p99.9 µs | 10,604.33 | 7,782.75 | 7,187.97 | +17.9% (5/12) | -16.2% (8/12) |
| From send p99.9 µs | 3,938.98 | 3,561.34 | 3,570.01 | +11.0% (4/12) | +10.2% (5/12) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 360 | 68.0% | 0.0% | 18.8% | 13.2% |
| intermediate | 360 | 59.1% | 0.1% | 18.6% | 22.3% |
| candidate | 360 | 43.2% | 0.0% | 29.9% | 26.9% |

[Server CPU 6, pacing CPU 0, I/O CPUs 1–5](cpu6.json)

1,440,000 measured responses in 72 trials. Host load ranged from 67.2 to 77.1.

#### 10,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 9,516.27 | 9,328.75 | 9,358.00 | -7.7% (8/12) | +0.2% (6/12) |
| p50 µs | 34.19 | 34.94 | 34.16 | -0.0% (6/12) | -1.0% (7/12) |
| p99 µs | 3,382.19 | 4,126.61 | 3,596.61 | +11.6% (6/12) | -15.7% (6/12) |
| p99.9 µs | 6,240.54 | 7,018.27 | 7,065.17 | +28.9% (5/12) | -4.8% (7/12) |
| Release p99.9 µs | 4,522.73 | 5,210.60 | 5,138.24 | +9.2% (6/12) | -12.5% (6/12) |
| Send lag p99.9 µs | 5,143.96 | 5,707.68 | 6,306.11 | +32.6% (5/12) | +5.5% (5/12) |
| From send p99.9 µs | 2,311.57 | 2,455.42 | 2,318.00 | -2.9% (6/12) | -20.3% (7/12) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 120 | 58.6% | 0.0% | 9.6% | 31.8% |
| intermediate | 120 | 68.1% | 0.0% | 9.4% | 22.5% |
| candidate | 120 | 59.0% | 0.0% | 25.7% | 15.3% |

#### 30,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 6,748.36 | 6,331.21 | 6,275.07 | -6.2% (9/12) | -1.3% (7/12) |
| p50 µs | 36.93 | 337.64 | 407.66 | +228.8% (5/12) | +8.2% (5/12) |
| p99 µs | 8,407.15 | 7,598.53 | 9,579.01 | +67.7% (5/12) | +25.0% (4/12) |
| p99.9 µs | 14,469.03 | 11,330.08 | 14,790.58 | +41.2% (5/12) | +24.1% (3/12) |
| Release p99.9 µs | 10,029.77 | 7,888.91 | 10,748.04 | +54.2% (5/12) | +28.2% (5/12) |
| Send lag p99.9 µs | 12,950.78 | 9,856.67 | 13,617.72 | +52.0% (5/12) | +19.9% (3/12) |
| From send p99.9 µs | 3,135.91 | 4,172.27 | 3,521.20 | +6.4% (4/12) | -14.3% (7/12) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 360 | 69.3% | 1.1% | 15.3% | 14.3% |
| intermediate | 360 | 69.3% | 0.0% | 16.0% | 14.7% |
| candidate | 360 | 72.1% | 0.8% | 19.2% | 8.0% |

### Shared client pool

These repeats use the [previous study's](../transport/README.md#persistent-connections) client placement. The pacing thread and five I/O threads can all run on any of the six client CPUs. The repeats ran later, so changes across sections can also reflect changes in host load.

[Server CPU 6, client CPUs 0–5](pool6.json)

720,000 measured responses in 36 trials. Host load ranged from 68.7 to 77.6.

#### 10,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 9,504.63 | 9,821.09 | 9,161.73 | -3.4% (4/6) | -4.5% (4/6) |
| p50 µs | 33.21 | 27.42 | 27.82 | -13.8% (4/6) | +0.3% (3/6) |
| p99 µs | 5,184.36 | 2,028.40 | 1,629.12 | -45.3% (4/6) | -21.9% (4/6) |
| p99.9 µs | 8,212.37 | 3,785.37 | 3,545.03 | -35.8% (5/6) | -16.1% (4/6) |
| Release p99.9 µs | 6,040.15 | 2,308.33 | 3,089.78 | -26.2% (5/6) | -15.8% (5/6) |
| Send lag p99.9 µs | 7,221.75 | 2,480.14 | 3,407.78 | -30.7% (5/6) | -11.1% (4/6) |
| From send p99.9 µs | 2,355.84 | 2,115.41 | 2,129.45 | -3.8% (3/6) | -10.2% (4/6) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 60 | 63.4% | 0.0% | 15.5% | 21.1% |
| intermediate | 60 | 52.8% | 0.0% | 8.8% | 38.4% |
| candidate | 60 | 57.6% | 0.0% | 5.8% | 36.7% |

#### 30,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 7,103.01 | 6,856.58 | 6,833.31 | -4.8% (6/6) | -3.5% (5/6) |
| p50 µs | 23.59 | 24.81 | 26.65 | +11.2% (1/6) | +8.5% (2/6) |
| p99 µs | 2,568.21 | 2,684.94 | 3,237.26 | +39.8% (2/6) | +18.9% (2/6) |
| p99.9 µs | 3,537.73 | 4,121.17 | 5,818.21 | +39.5% (2/6) | +9.8% (1/6) |
| Release p99.9 µs | 2,530.79 | 2,605.14 | 2,974.13 | +17.7% (2/6) | +11.3% (2/6) |
| Send lag p99.9 µs | 3,162.30 | 3,323.18 | 3,414.77 | +9.0% (2/6) | +9.7% (2/6) |
| From send p99.9 µs | 2,837.86 | 3,038.77 | 3,472.57 | +3.7% (2/6) | +24.1% (2/6) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 180 | 34.1% | 0.0% | 35.1% | 30.8% |
| intermediate | 180 | 13.8% | 0.0% | 9.9% | 76.3% |
| candidate | 180 | 30.4% | 0.0% | 14.4% | 55.3% |

[Server CPU 14, client CPUs 8–13](pool14.json)

720,000 measured responses in 36 trials. Host load ranged from 75.6 to 79.4.

#### 10,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 10,135.51 | 9,573.34 | 9,742.21 | -0.3% (3/6) | +2.4% (1/6) |
| p50 µs | 30.58 | 29.38 | 31.28 | +0.1% (3/6) | +7.5% (2/6) |
| p99 µs | 3,154.91 | 2,620.72 | 2,240.82 | -14.7% (4/6) | -1.9% (3/6) |
| p99.9 µs | 5,423.65 | 4,557.31 | 4,694.04 | -15.5% (4/6) | +9.0% (3/6) |
| Release p99.9 µs | 3,794.47 | 3,463.55 | 3,147.09 | -20.3% (3/6) | -9.3% (3/6) |
| Send lag p99.9 µs | 4,103.98 | 4,021.17 | 4,350.52 | +1.0% (3/6) | +10.2% (3/6) |
| From send p99.9 µs | 2,217.57 | 2,499.24 | 2,484.00 | +11.4% (1/6) | -0.6% (3/6) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 60 | 67.9% | 0.0% | 9.2% | 22.9% |
| intermediate | 60 | 63.6% | 0.0% | 20.9% | 15.5% |
| candidate | 60 | 57.4% | 0.0% | 30.2% | 12.5% |

#### 30,000 scheduled requests per second

| Metric | Reference | Intermediate | Candidate | Paired vs. reference | Paired vs. intermediate |
|---|---:|---:|---:|---:|---:|
| CPU ns/request | 7,127.69 | 6,772.52 | 6,908.88 | -4.1% (5/6) | +4.4% (2/6) |
| p50 µs | 28.89 | 41.98 | 25.90 | -4.7% (4/6) | -2.8% (3/6) |
| p99 µs | 3,159.54 | 3,103.36 | 3,982.77 | +14.6% (3/6) | +7.2% (3/6) |
| p99.9 µs | 5,202.45 | 5,950.55 | 6,263.48 | +4.9% (3/6) | -11.4% (3/6) |
| Release p99.9 µs | 2,438.62 | 2,965.22 | 2,872.88 | +18.6% (1/6) | +4.3% (3/6) |
| Send lag p99.9 µs | 3,487.89 | 3,523.57 | 4,703.77 | +34.3% (2/6) | +8.5% (3/6) |
| From send p99.9 µs | 3,290.92 | 3,228.26 | 3,691.77 | -17.9% (4/6) | +21.8% (2/6) |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 180 | 16.4% | 3.9% | 18.9% | 60.8% |
| intermediate | 180 | 39.2% | 0.0% | 19.6% | 41.2% |
| candidate | 180 | 41.2% | 5.5% | 13.8% | 39.5% |

## Reproduce

Use the [project prerequisites](../../README.md#tests), Git, Linux perf, GDB with Python, taskset and a file descriptor limit above 1,024. Choose physical cores suited to your host. Both patches apply to disposable source copies. Temporary build paths can affect executable digests. Compare the hashes within a run.

```sh
set -eu
out=$(mktemp -d)
make build rason-server rust-client
python3 -B bench/transport_build.py --out "$out/shared"
python3 -B bench/transport_build.py --borrowed --out "$out/borrowed"
shared="$out/shared/rason_server"
borrowed="$out/borrowed/rason_server"
AKASHI_TEST_BINARY="$out/borrowed/akashi_cli" python3 -B tests/runtime.py Runtime
python3 -B bench/depth.py "$borrowed" --out "$out/parity.json"
make costs ARGS="--baseline $shared --candidate $borrowed --cpu 14 --rounds 8 --out $out/costs.json"
make transport ARGS="--shared $shared --borrowed $borrowed --out $out/buffers.json"
builds="--intermediate $shared --candidate $borrowed"
make paced ARGS="$builds --cpu 14 --clients-cpu 8-13 --pacer-cpu 8 --rounds 12 --out $out/cpu14.json"
make paced ARGS="$builds --cpu 6 --clients-cpu 0-5 --pacer-cpu 0 --rounds 12 --out $out/cpu6.json"
make paced ARGS="$builds --cpu 6 --clients-cpu 0-5 --rounds 6 --out $out/pool6.json"
make paced ARGS="$builds --cpu 14 --clients-cpu 8-13 --rounds 6 --out $out/pool14.json"
python3 -B bench/transport_report.py "$out/buffers.json"
python3 -B bench/cost_report.py "$out/costs.json"
for run in cpu14 cpu6 pool6 pool14; do
    python3 -B bench/paced_report.py "$out/$run.json"
done
```
