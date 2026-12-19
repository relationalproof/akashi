# What happens inside a socket write?

**Keep TcpStream.write.** Calling Linux sendto directly had a lower switch-adjusted p99.9 than both copies of the standard path in 6 of 24 rounds. The host ran other work throughout the measurements. Even two runs of the same executable differed by 7.6% to 10.9% at p99.9 across the four configurations.

The [earlier timeline](../timeline/README.md) attributed 83.45% of adjusted worker tail time to the write loop. This follow-up splits that interval into preparing the slice, making the call and finishing the loop. The call took **99.43% of the write interval** in the standard build's adjusted worker tail. This percentage uses a different set of requests and denominator from the earlier result.

## What transfers from RattleWire

We reviewed the committed [native worker at df76eea](https://github.com/relationalproof/RattleWire/blob/df76eea3e7d0a116891c0b4f0a55a59ad0dcee1c/wire-runtime/src/lib.rt) and its [scheduling study](https://github.com/relationalproof/RattleWire/blob/df76eea3e7d0a116891c0b4f0a55a59ad0dcee1c/benchmarks/SCHEDULING.md). Both projects use TCP_NODELAY and call the stream writer. RattleWire can preserve only the unsent part of a blocked reply. Akashi keeps a send offset and drains that output before reading again. The paced client waits for the previous response on each socket. Every measured request here produced one complete send, so there was no second write on that socket to combine with it.

We borrowed the same-build control idea. Each round runs the standard executable twice in fresh processes and the direct build once. The two standard runs use exactly the same file. This shared Linux host had no reserved test CPUs. The control measures variability under those conditions.

## Fixed-rate calls

The [probe](../phases.py) brackets either TcpStream.write or the Linux sendto binding. Rattle's stream writer already uses sendto with MSG_NOSIGNAL. The direct variant keeps that flag and timestamps the return before converting the result into an I/O error or byte count. Both timestamps are in user space. The bracket includes the binding, kernel work and clock overhead. It cannot separate TCP processing from other kernel work or interrupts.

The [recorder](../timeline.py) uses the [previous protocol](../timeline/README.md#capture-and-verification) with 256 persistent connections, 300 ms of warmup and a one-second window. The Rust client checks every status and body. The server rejects blocked or repeated writes in these probes. The [CPU 14](cpu14.json) and [CPU 6](cpu6.json) captures each cover all six run orders at both rates. One worker serves the connections. Client CPUs are 8–13 and 0–5 respectively.

We subtract the overlap of complete perf switch intervals from each call before ranking it. The first table shows the median of the six per-trial percentiles. The A/A gap is the median absolute relative difference between repeat and stream within a round. The next columns show the median paired change for direct versus each control. The final column counts rounds in which direct was faster than both controls. A/A variation is descriptive and does not establish a confidence interval.

For the second table we select each trial's slowest 0.1% of workers' service intervals after switch adjustment. Prepare, call and finish divide the total adjusted write time of those same requests. A second clock read immediately after the write interval measures adjacent-clock spacing. We report it separately and leave the cost of reading clocks in the observations. Wall call p99.9 uses elapsed time before switch adjustment. Its off-CPU share sums switch overlap over that independently selected wall-time tail.

Response sizes include HTTP headers. Each size corresponds to a different application case, so differences by size can also reflect the request and response content.

1,440,000 measured writes in 72 trials. Host load ranged from 56.4 to 74.8.

| CPU | Requests/s | Metric | Stream µs | Repeat µs | Direct µs | A/A gap | vs. stream | vs. repeat | Lower than both |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 14 | 10,000 | p50 | 6.57 | 6.06 | 6.50 | 11.9% | -4.2% | +5.9% | 2/6 |
| 14 | 10,000 | p99.9 | 21.10 | 20.92 | 21.09 | 7.6% | +0.9% | +4.5% | 1/6 |
| 14 | 30,000 | p50 | 4.66 | 4.70 | 4.69 | 5.7% | +1.9% | -0.1% | 1/6 |
| 14 | 30,000 | p99.9 | 19.71 | 18.77 | 19.65 | 10.9% | -6.2% | +1.1% | 2/6 |
| 6 | 10,000 | p50 | 5.86 | 6.20 | 5.97 | 8.0% | -1.9% | +1.3% | 2/6 |
| 6 | 10,000 | p99.9 | 20.13 | 20.56 | 19.71 | 10.6% | -2.6% | -5.2% | 3/6 |
| 6 | 30,000 | p50 | 4.61 | 4.75 | 4.89 | 4.5% | +3.3% | +1.8% | 0/6 |
| 6 | 30,000 | p99.9 | 17.69 | 17.69 | 20.57 | 8.3% | +19.9% | +11.5% | 0/6 |

### Where the write time went

| Run | Prepare | Call | Finish | Clock p50 ns | Clock p99.9 ns | Wall call p99.9 µs | Off CPU in wall tail |
|---|---:|---:|---:|---:|---:|---:|---:|
| stream | 0.35% | 99.43% | 0.22% | 20.0 | 50.0 | 40.79 | 83.17% |
| repeat | 0.68% | 99.08% | 0.24% | 20.0 | 45.5 | 44.36 | 83.46% |
| direct | 0.19% | 99.70% | 0.11% | 20.0 | 41.0 | 63.27 | 84.73% |

### Adjusted call duration by full response size

| Bytes | Calls | Stream p50 µs | Repeat p50 µs | Direct p50 µs |
|---:|---:|---:|---:|---:|
| 125 | 360,000 | 5.14 | 5.06 | 5.33 |
| 141 | 360,000 | 5.20 | 5.05 | 5.32 |
| 153 | 360,000 | 5.25 | 5.17 | 5.44 |
| 1157 | 360,000 | 5.72 | 5.56 | 5.87 |

## Saturation without timestamps

The [direct patch](direct.patch) keeps the ordinary partial-write and retry logic. This build passed the socket regression suite, including two simultaneously blocked writers. It matched the native CLI on [14,922 JSON inputs](parity.json).

In the [closed-loop comparison](costs.json), baseline is the standard Rason server and Akashi is the direct build. The server ran on CPU 14. Each client ran on CPUs 8–13 with 256 connections, 300 ms of warmup and a one-second measurement. The paired changes use ratios from the same round. Both clients saw higher p99.9 and neither showed consistent savings in user-mode instructions. This comparison has no same-file control. The exact magnitude of the changes is uncertain.

5,984,648 responses in 32 trials. Host load ranged from 63.7 to 66.2.

#### Go client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 3,643.27 | 3,651.58 | +6.5% | 3/8 |
| User instructions/req | 9,510.00 | 9,518.56 | +0.1% | 2/8 |
| User cycles/req | 4,877.50 | 4,837.53 | +2.5% | 4/8 |
| Requests/s | 143,951.00 | 132,553.50 | -15.6% | 3/8 |
| p99 µs | 11,771.48 | 14,428.93 | +20.0% | 3/8 |
| p99.9 µs | 20,010.17 | 24,356.96 | +11.6% | 2/8 |

#### Rust client, baseline vs. Akashi

| Metric | baseline | Akashi | Median paired change | Akashi wins |
|---|---:|---:|---:|---:|
| CPU ns/req | 2,803.02 | 2,840.00 | -0.6% | 4/8 |
| User instructions/req | 9,483.31 | 9,485.66 | +0.0% | 2/8 |
| User cycles/req | 4,391.99 | 4,395.08 | -1.5% | 5/8 |
| Requests/s | 232,498.50 | 221,078.00 | +0.7% | 4/8 |
| p99 µs | 3,735.66 | 3,926.49 | -3.6% | 5/8 |
| p99.9 µs | 6,458.54 | 6,903.97 | +7.5% | 3/8 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), taskset, Git and Linux perf with permission to read user-mode counters and switch events for child processes. Use disjoint physical cores in two separate L3 groups and adjust CPU lists for the host. Raw traces stay in the scratch directory. The repository keeps per-trial aggregates and binary digests.

```sh
set -eu
out=$(mktemp -d)
make build rason-server rust-client
python3 -B bench/timeline_build.py --writes --out "$out/bin"
make timeline ARGS="--writes --bin $out/bin --cpu 14 --clients-cpu 8-13 --out $out/cpu14"
make timeline ARGS="--writes --bin $out/bin --cpu 6 --clients-cpu 0-5 --out $out/cpu6"
for cpu in 14 6; do
    python3 -B bench/timeline_join.py "$out/cpu$cpu" --out "$out/cpu$cpu.json"
done
python3 -B bench/write_report.py "$out/cpu14.json" "$out/cpu6.json"
python3 -B bench/transport_build.py --direct --out "$out/plain"
AKASHI_TEST_BINARY="$out/plain/akashi_cli" python3 -B tests/runtime.py Runtime
python3 -B bench/depth.py "$out/plain/rason_server" --out "$out/parity.json"
make costs ARGS="--baseline bazel-bin/examples/rason/rason_server --candidate $out/plain/rason_server --cpu 14 --rounds 8 --out $out/costs.json"
python3 -B bench/cost_report.py "$out/costs.json"
```
