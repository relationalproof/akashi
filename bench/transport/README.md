# Socket I/O lessons from RattleWire

We adopted **nonblocking accept4 with no peer address**. In 12 pairs with one JSON POST per connection, Akashi used 1.1% fewer user instructions and 3.1% less server CPU time per connection. The instruction count fell in all 12 pairs. Persistent traffic showed mixed latency results.

We kept **worker buffer reuse** as a buildable experiment. It reduced median process RSS by 90.1% after 1,024 connected clients each completed a POST. With an incomplete request on every connection the reduction was 7.6%. Its scheduled p99.9 increased in five of six comparisons of rate and placement. The test host was busy and client release delays varied substantially.

A [follow-up experiment](../borrowed/README.md) borrows the worker's buffers for complete requests and copies incomplete input into per-connection storage. It compares both designs with the default worker in the same rounds.

## What transfers to Akashi

We reviewed [RattleWire at 1d659c2](https://github.com/relationalproof/RattleWire/tree/1d659c2c1cc577c8d8dcfa006880893d8e2fe39d) alongside Akashi. Akashi has no new dependency. Its decoder, handlers, request limits, timeouts and response format stay in place.

| RattleWire mechanism | Akashi decision |
|---|---|
| [Native poller](https://github.com/relationalproof/RattleWire/blob/1d659c2c1cc577c8d8dcfa006880893d8e2fe39d/wire-runtime/src/poller.rt) | Accept with SOCK_NONBLOCK and SOCK_CLOEXEC in one syscall. Skip the peer address in the public loop. The optional phase probe asks for it separately to join traces. |
| [Session storage and worker scratch](https://github.com/relationalproof/RattleWire/blob/1d659c2c1cc577c8d8dcfa006880893d8e2fe39d/wire-runtime/src/lib.rt) | Try lazy input allocation and one reusable input/output pair per worker. Akashi can move owned vectors without copying pending bytes. |
| [Blocked writes](https://github.com/relationalproof/RattleWire/blob/1d659c2c1cc577c8d8dcfa006880893d8e2fe39d/wire-runtime/src/transfer.rt) | Preserve the unsent suffix and pause reads. Akashi retains the output vector and send offset through retries. The two implementations have different invariants and the RattleWire proofs do not cover Akashi. |
| [HTTP and WebSocket handlers](https://github.com/relationalproof/RattleWire/blob/1d659c2c1cc577c8d8dcfa006880893d8e2fe39d/README.md) | The reviewed HTTP path handles bodyless GET. The Akashi workload uses POST bodies, validation and pipelining. A WebSocket adapter would need a separate upgrade and session contract. |
| [Hosted io_uring backend](https://github.com/relationalproof/RattleWire/blob/1d659c2c1cc577c8d8dcfa006880893d8e2fe39d/wire-runtime/README.md) | The hosted loop uses a single-worker C host with its own dispatch interface. These measurements cover native Rattle epoll only. |

## Three Rason server builds

- **base** uses [poc.19](https://github.com/relationalproof/akashi/tree/8ff3cbb). The standard listener already used accept4. It returned a peer address and Akashi separately enabled nonblocking I/O.
- **accept** uses the [new setup path](../../src/runtime.rt). This is the default. It retains TCP_NODELAY, the 64-accept budget and per-connection buffers.
- **shared** adds the [buffer experiment](shared.patch) to accept. An incomplete request keeps its input vector. A blocked write keeps its own output until drained. The worker caches at most one 8 KiB input and one output with capacity at most 72 KiB. Only the filled input prefix and current output length are exposed. Reusing storage does not scrub bytes.

## Short connections

The [connection runner](../connect.py) alternates which build goes first on CPU 14. A client on CPU 9 sends 32 warmup requests and then 2,048 measured requests per trial, each on a new connection with `Connection: close`. It checks all four POST cases, including the 400 response. Linux perf counts server user-mode instructions and cycles. Linux schedstat measures server CPU time. The [raw results](connect.json) include the build hashes. Each percentage uses the median of within-round ratios. The absolute columns show independent medians.

49,152 connections in 24 trials. Host load ranged from 50.0 to 55.2.

| Per connection | Original | accept4 | Median paired change | Lower pairs |
|---|---:|---:|---:|
| User instructions | 13,367.80 | 13,197.56 | -1.1% | 12/12 |
| User cycles | 8,966.27 | 8,125.67 | -4.5% | 9/12 |
| CPU ns | 12,730.69 | 11,974.23 | -3.1% | 9/12 |

## Memory and syscall counts

The [snapshot runner](../transport.py) tests all six build orders. One worker holds 1,024 connections on loopback. The [raw snapshots](buffers.json) cover accepted sockets, a complete POST with a 1 KiB title, a second POST missing its last byte and completion of that request. The runner waits for epoll registration before the first snapshot and for the kernel receive queues to drain before the partial snapshot. Each full response must match. RSS comes from Linux smaps_rollup and includes the whole server process. Kernel socket memory is outside that measure. RSS can remain elevated after buffers are released.

A separate [GDB run](../socket_gdb.py) queues 32 new connections before the initial poll. It counts syscalls through the first complete burst. The 33rd accept4 finds no further connections. The resize columns count entries to the Rattle heap resize routine of at least 1,024 bytes during the first and repeated large-title bursts on these same connections. Each burst used one read and one sendto per request in every build. The measured syscall saving is one ioctl per new connection.

| RSS (KiB) | Original | accept4 | Shared buffers | Reduction vs. original |
|---|---:|---:|---:|---:|
| Accepted | 10,744.0 | 10,748.0 | 1,052.0 | 90.2% |
| Full POST | 10,744.0 | 10,750.0 | 1,064.0 | 90.1% |
| Waiting on last byte | 10,744.0 | 10,750.0 | 9,928.0 | 7.6% |
| Resumed POST | 10,744.0 | 10,750.0 | 3,800.0 | 64.6% |

| Build | accept4 | ioctl | setsockopt | epoll_ctl | First large resizes | Repeat large resizes |
|---|---:|---:|---:|---:|---:|---:|
| base | 33 | 32 | 32 | 32 | 32 | 0 |
| accept | 33 | 0 | 32 | 32 | 32 | 0 |
| shared | 33 | 0 | 32 | 32 | 1 | 0 |

## Persistent connections

The [saturation run](costs.json) compares original and shared builds. The table label Akashi refers to the shared-buffer candidate here. The server ran on CPU 14 and the Go and Rust clients on CPUs 8–13. Each client used 256 connections. Both clients saw lower paired server CPU per request and higher paired p99.9. Go throughput rose 14.7% and Rust throughput fell 2.0%.

3,714,072 responses in 32 trials. Host load ranged from 107.6 to 151.7.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 4,626.00 | 4,527.58 | -4.6% | 4/8 |
| User instructions/req | 9,532.76 | 9,591.34 | +0.6% | 0/8 |
| User cycles/req | 5,467.98 | 4,856.43 | -11.0% | 7/8 |
| Requests/s | 85,014.00 | 89,680.50 | +14.7% | 5/8 |
| p99 µs | 15,434.37 | 17,167.08 | +13.6% | 1/8 |
| p99.9 µs | 23,447.24 | 34,176.28 | +35.0% | 1/8 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 3,689.54 | 3,271.79 | -6.3% | 6/8 |
| User instructions/req | 9,497.37 | 9,546.25 | +0.5% | 0/8 |
| User cycles/req | 4,943.83 | 4,399.06 | -10.4% | 8/8 |
| Requests/s | 132,612.00 | 155,032.50 | -2.0% | 4/8 |
| p99 µs | 7,060.41 | 6,437.38 | +11.7% | 3/8 |
| p99.9 µs | 10,618.08 | 10,199.82 | +24.3% | 3/8 |

## Fixed-rate comparisons

The [scheduled client](../paced/README.md) uses 256 persistent connections, 300 ms of warmup and a one-second measurement window. It includes queueing before the client write and verifies all outstanding responses after the window. Each table has eight pairs per rate. The client and server share an L3 group on separate physical cores. The cores are available to other processes.

The accept-only change affects connection setup before the timed arrivals. Even this control had large swings in scheduled p99.9. At 30,000 requests per second, the release delay p99.9 rose 243.4% in that comparison. On the same placement, isolating buffer reuse reduced CPU per request by 7.3% and increased scheduled p99.9 by 46.2%. From the actual socket write, paired p99.9 fell 23.2%. These measurements cannot establish a server-side latency improvement or isolate a cause for the increase in scheduled latency.

### Original versus accept only

[CPU 6 and client CPUs 0–5](setup.json).

640,000 measured responses in 32 trials. Host load ranged from 75.6 to 93.5.

#### 10,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 9,725.96 | 9,690.18 | +2.6% | 3/8 |
| p50 µs | 34.45 | 33.26 | -6.4% | 5/8 |
| p99 µs | 2,451.74 | 1,827.39 | -28.0% | 6/8 |
| p99.9 µs | 5,945.51 | 2,722.01 | -44.6% | 6/8 |
| Release p99.9 µs | 2,485.72 | 1,250.09 | -61.5% | 6/8 |
| Send lag p99.9 µs | 3,926.89 | 2,157.53 | -52.2% | 7/8 |
| From send p99.9 µs | 2,592.37 | 2,190.03 | -0.5% | 4/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 80 | 37.4% | 0.0% | 28.3% | 34.4% |
| candidate | 80 | 10.2% | 0.0% | 30.8% | 59.0% |

#### 30,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 6,492.53 | 6,569.11 | +1.3% | 3/8 |
| p50 µs | 50.07 | 171.65 | +0.5% | 3/8 |
| p99 µs | 2,948.99 | 7,303.81 | +75.8% | 2/8 |
| p99.9 µs | 4,388.82 | 12,825.68 | +88.1% | 2/8 |
| Release p99.9 µs | 1,112.53 | 5,703.53 | +243.4% | 2/8 |
| Send lag p99.9 µs | 2,539.77 | 8,209.99 | +143.1% | 2/8 |
| From send p99.9 µs | 3,640.31 | 4,544.84 | +28.1% | 2/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 240 | 17.0% | 0.5% | 12.4% | 70.0% |
| candidate | 240 | 33.2% | 9.9% | 21.0% | 35.9% |

### Original versus shared buffers

[CPU 14 and client CPUs 8–13](paced.json).

640,000 measured responses in 32 trials. Host load ranged from 134.0 to 152.8.

#### 10,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 10,853.91 | 10,308.76 | -6.0% | 6/8 |
| p50 µs | 29.09 | 31.41 | +5.5% | 3/8 |
| p99 µs | 1,974.15 | 3,721.21 | +12.1% | 4/8 |
| p99.9 µs | 3,628.62 | 6,423.64 | +51.6% | 3/8 |
| Release p99.9 µs | 2,255.39 | 5,377.43 | +20.3% | 2/8 |
| Send lag p99.9 µs | 2,393.50 | 5,990.89 | +26.0% | 2/8 |
| From send p99.9 µs | 2,375.13 | 2,994.31 | +22.4% | 4/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 80 | 29.3% | 0.0% | 7.6% | 63.1% |
| candidate | 80 | 49.6% | 0.0% | 9.5% | 40.9% |

#### 30,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 7,928.43 | 7,512.51 | -4.1% | 7/8 |
| p50 µs | 25.35 | 42.73 | +49.9% | 1/8 |
| p99 µs | 2,655.26 | 4,760.62 | +61.6% | 0/8 |
| p99.9 µs | 4,322.63 | 7,517.73 | +79.3% | 0/8 |
| Release p99.9 µs | 2,390.53 | 4,121.49 | +73.8% | 1/8 |
| Send lag p99.9 µs | 3,104.36 | 5,924.26 | +54.3% | 0/8 |
| From send p99.9 µs | 3,030.76 | 4,321.66 | +34.0% | 2/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 240 | 26.4% | 0.0% | 18.0% | 55.6% |
| candidate | 240 | 48.0% | 0.0% | 17.4% | 34.5% |

### Original versus shared buffers on another CPU group

[CPU 6 and client CPUs 0–5](base.json).

640,000 measured responses in 32 trials. Host load ranged from 102.6 to 117.0.

#### 10,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 10,215.10 | 9,796.52 | -1.3% | 6/8 |
| p50 µs | 30.08 | 30.21 | -7.3% | 5/8 |
| p99 µs | 2,709.25 | 1,784.34 | -34.8% | 7/8 |
| p99.9 µs | 4,815.93 | 3,861.61 | -24.0% | 6/8 |
| Release p99.9 µs | 3,259.50 | 1,822.90 | -48.4% | 8/8 |
| Send lag p99.9 µs | 3,607.30 | 2,977.62 | -35.7% | 6/8 |
| From send p99.9 µs | 2,626.41 | 2,394.06 | +10.7% | 3/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 80 | 70.7% | 0.0% | 13.3% | 16.0% |
| candidate | 80 | 14.8% | 0.0% | 28.2% | 57.0% |

#### 30,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 7,459.37 | 6,973.55 | -7.2% | 6/8 |
| p50 µs | 25.34 | 39.97 | +61.7% | 4/8 |
| p99 µs | 3,253.89 | 7,990.89 | +218.3% | 3/8 |
| p99.9 µs | 6,615.21 | 12,324.57 | +112.4% | 2/8 |
| Release p99.9 µs | 2,899.89 | 5,630.32 | +95.0% | 2/8 |
| Send lag p99.9 µs | 4,128.04 | 8,469.07 | +163.6% | 3/8 |
| From send p99.9 µs | 3,696.63 | 4,186.61 | -6.0% | 4/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 240 | 12.3% | 0.0% | 29.4% | 58.3% |
| candidate | 240 | 48.0% | 0.4% | 12.8% | 38.8% |

### Accept only versus shared buffers

[CPU 6 and client CPUs 0–5](accept.json).

640,000 measured responses in 32 trials. Host load ranged from 96.2 to 109.0.

#### 10,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 9,932.37 | 10,227.64 | -2.3% | 5/8 |
| p50 µs | 32.37 | 33.73 | +0.1% | 4/8 |
| p99 µs | 2,254.19 | 2,675.07 | +30.9% | 3/8 |
| p99.9 µs | 4,359.16 | 6,672.67 | +45.3% | 3/8 |
| Release p99.9 µs | 3,392.57 | 5,447.73 | +62.9% | 3/8 |
| Send lag p99.9 µs | 4,106.42 | 5,947.10 | +27.6% | 3/8 |
| From send p99.9 µs | 2,414.15 | 2,539.17 | -0.0% | 4/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 80 | 74.3% | 0.0% | 18.0% | 7.7% |
| candidate | 80 | 69.8% | 0.0% | 14.3% | 16.0% |

#### 30,000 scheduled requests per second

| Metric | Baseline | Candidate | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU ns/request | 7,250.35 | 6,861.13 | -7.3% | 6/8 |
| p50 µs | 29.50 | 30.87 | -0.5% | 4/8 |
| p99 µs | 4,344.01 | 7,638.98 | +45.2% | 3/8 |
| p99.9 µs | 7,327.19 | 13,319.28 | +46.2% | 4/8 |
| Release p99.9 µs | 4,105.52 | 6,661.68 | +13.3% | 2/8 |
| Send lag p99.9 µs | 5,987.85 | 8,843.91 | +51.0% | 4/8 |
| From send p99.9 µs | 4,543.71 | 3,491.13 | -23.2% | 6/8 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| Akashi | 240 | 36.4% | 0.0% | 23.1% | 40.6% |
| candidate | 240 | 55.1% | 0.0% | 14.6% | 30.3% |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Git, GDB with Python, Linux perf and taskset. Allow enough file descriptors for 1,024 sockets. Adjust affinities for the host. The temporary builder applies the experiment to an isolated source copy. Rebuilding under a different path can change executable digests.

```sh
make check rason-check
out=$(mktemp -d)
mkdir "$out/original"
git archive 8ff3cbb | tar -x -C "$out/original"
ln -s "$(realpath ../rattle)" "$out/rattle"
make -C "$out/original" rason-server
base="$out/original/bazel-bin/examples/rason/rason_server"
accept="$PWD/bazel-bin/examples/rason/rason_server"
python3 -B bench/transport_build.py --out "$out/shared"
shared="$out/shared/rason_server"
AKASHI_TEST_BINARY="$out/shared/akashi_cli" python3 tests/runtime.py Runtime
python3 -B bench/depth.py "$shared"
make connect-costs ARGS="--base $base --out $out/connect.json"
make transport ARGS="--base $base --shared $shared --out $out/buffers.json"
make costs ARGS="--baseline $base --candidate $shared --cpu 14 --rounds 8 --out $out/costs.json"
make paced ARGS="--baseline $base --candidate $shared --out $out/paced.json"
cpus="--cpu 6 --clients-cpu 0-5"
make paced ARGS="$cpus --baseline $base --candidate $shared --out $out/base.json"
make paced ARGS="$cpus --baseline $accept --candidate $shared --out $out/accept.json"
make paced ARGS="$cpus --baseline $base --candidate $accept --out $out/setup.json"
for name in connect buffers; do python3 -B bench/transport_report.py "$out/$name.json"; done
python3 -B bench/cost_report.py "$out/costs.json"
for name in paced base accept setup; do python3 -B bench/paced_report.py "$out/$name.json"; done
```
