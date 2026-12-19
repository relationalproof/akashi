# Where the typed POST spends time

On this shared Linux host, most elapsed time for the slowest requests came **after the worker finished writing**. We isolated two changes. Reusing the Go client's body buffer saved client allocations but moved tail latency in both directions. Storing the first custom response header inline removed one server allocation for each successful POST.

These are Akashi experiments. The [six-server comparison](../concurrency.md) used the original reader and the pre-change Akashi executable. The two experiments below use its SHA-256 digest as the server baseline. They do not update the framework rankings.

## Request timeline

The [initial 128](initial128.json) and [256](initial256.json) traces put 91.1% and 83.1% of tail request time after the server write. We repeated the trials with a timestamp after Go's `bufio.Reader.Peek(1)` to split that interval. Both runs used the same instrumented worker. The extra client call can perturb timing.

All percentages below divide summed stage time by summed request time across six trials. Concurrent intervals overlap. The tail contains all requests at or above **each trial's own p99**. A stage share describes elapsed time for that group and cannot predict a change in p99.

| Clients | Group | Requests | To poll return | In batch | Read | Dispatch | Write | Until first byte observed | Receive |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [128](phase128.json) | All | 599,778 | 45.19% | 17.01% | 0.08% | 0.10% | 0.44% | 31.91% | 5.27% |
| 128 | Tail | 6,001 | 6.87% | 2.11% | 0.01% | 0.01% | 0.06% | 55.98% | 34.96% |
| [256](phase256.json) | All | 613,104 | 65.75% | 10.60% | 0.05% | 0.05% | 0.24% | 18.21% | 5.09% |
| 256 | Tail | 6,134 | 14.20% | 2.27% | 0.01% | 0.01% | 0.05% | 40.27% | 43.18% |

The first interval starts just before the client write and includes send time and the wait for the worker's poll to return. In-batch time ends when the worker starts reading this socket. Dispatch includes HTTP decoding, validation, routing and response encoding. The final two intervals include kernel delivery, Go scheduling, buffering, HTTP parsing and any descheduling. The timer stops after body close, before the final status and body comparisons. These timestamps cannot separate scheduler delay from parser CPU time.

[The probe](../phases.py) instruments a temporary copy of the worker and buffers events until connections close. It matches each client source port and request number, accounting for warmup and the final request crossing the deadline. The probe requires a single read and a complete write, rejects inconsistent timing order, and checks that the parts sum to the whole. Both processes use the host realtime clock. A client can see a byte before the worker returns from write. We end the write interval at the earlier timestamp and count such overlaps in `clipped`. The reports retain per-trial sums.

## Changing only the client

The same poc.9 server ran against the default Go reader (`io.ReadAll`) and a reusable `bytes.Buffer` per connection. Both read through EOF, close the body and check status, response bytes and keep-alive. The allocation counters cover the whole measured Go process from connection readiness through worker completion, including trailing requests. We divide by the number of counted requests. This diagnostic remains opt-in. The default reader still runs in every cross-framework comparison.

All paired tables show independent medians and the median of within-round percentage changes. These can have opposite signs. Higher throughput and lower values for other metrics count as improvements. Each HTTP test alternated order across 12 pairs on loopback with a 300 ms warmup and a 1 s measurement, worker on CPU 5 and clients on CPUs 8–13. The host was shared throughout.

### [128 connections](reader128.json)

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 4.15 | 4.18 | +0.2% | 6/12 |
| Requests/s | 148,347.50 | 146,691.00 | -0.4% | 6/12 |
| p50 µs | 855.57 | 840.61 | +0.4% | 5/12 |
| p99 µs | 1,557.14 | 1,483.36 | -3.0% | 8/12 |
| p99.9 µs | 2,793.61 | 2,510.44 | -16.1% | 7/12 |
| Client bytes/request | 1,712.21 | 754.39 | -55.9% | 12/12 |
| Client allocations/request | 12.26 | 10.51 | -14.3% | 12/12 |

### [256 connections](reader256.json)

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 4.63 | 4.29 | -0.9% | 6/12 |
| Requests/s | 135,826.50 | 144,856.50 | +1.8% | 8/12 |
| p50 µs | 1,855.36 | 1,665.17 | -5.6% | 7/12 |
| p99 µs | 3,727.27 | 3,465.57 | -12.6% | 7/12 |
| p99.9 µs | 6,403.17 | 5,895.99 | +10.3% | 6/12 |
| Client bytes/request | 1,714.35 | 758.49 | -55.8% | 12/12 |
| Client allocations/request | 12.28 | 10.53 | -14.3% | 12/12 |

## Changing only the server

The [typed driver](../typed.py) uses the CLI handler and [the four HTTP cases](../posts.py). It presents complete requests with a short Host header and checks the full encoded response. The new storage keeps one owned name and value in the response. This enlarges the response value and saves a vector allocation when there is one custom header. A second field moves the pair into an ordered vector. The strings still own their storage.

The [heap probe](heap.json) compares poc.9 with `8bcc55e`. It uses Rattle's baseline code generator for both builds because O3 can inline the frees for strings in the vector, bypassing the GDB breakpoint. Each case calibrates allocation, resize and free, then checks three identical samples after warming the output buffer. Requested bytes include the full size of each resize and do not measure live memory.

| Request body | Status | Allocation calls | Requested bytes |
|---|---:|---:|---:|
| 23 bytes, short title | 201 | 6 → 5 | 489 → 297 |
| 49 bytes, escaped Unicode | 201 | 7 → 6 | 653 → 461 |
| 1,037 bytes, long title | 201 | 6 → 5 | 2,517 → 2,325 |
| 15 bytes, invalid title | 400 | 2 → 2 | 270 → 270 |

The [in-process timings](typed.json) use O3 and thread CPU time across ten alternating pairs. The [HTTP profiles](server128.json) use ordinary CLI builds without probes and the default Go reader.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 23 bytes, CPU ns | 408.91 | 443.91 | -3.9% | 5/10 |
| 49 bytes, CPU ns | 634.27 | 720.81 | -6.7% | 6/10 |
| 1037 bytes, CPU ns | 867.77 | 931.61 | +3.6% | 3/10 |
| 15 bytes, CPU ns | 251.06 | 251.94 | +0.9% | 4/10 |

### [128 connections](server128.json)

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 3.37 | 3.32 | -2.0% | 7/12 |
| Requests/s | 178,372.50 | 182,278.50 | +1.9% | 7/12 |
| p50 µs | 690.17 | 682.54 | -0.4% | 7/12 |
| p99 µs | 1,354.06 | 1,103.19 | -7.8% | 8/12 |
| p99.9 µs | 2,119.17 | 1,655.35 | -10.7% | 7/12 |

### [256 connections](server256.json)

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| CPU µs/request | 3.65 | 3.66 | -1.7% | 8/12 |
| Requests/s | 170,228.00 | 169,649.00 | +1.4% | 8/12 |
| p50 µs | 1,431.33 | 1,456.03 | -0.8% | 7/12 |
| p99 µs | 2,538.16 | 2,434.95 | -2.5% | 7/12 |
| p99.9 µs | 3,806.53 | 4,269.76 | +5.6% | 4/12 |

The server change saved an allocation in every measured success case. The CPU and latency results varied. In particular, at 256 connections p99.9 rose 5.6% within pairs and improved in only four of twelve pairs. Keep the storage change for the allocation reduction. The extreme tail at this concurrency needs further measurement.

## Reproduce

Use a Linux x86-64 checkout of poc.10 with the sibling Rattle toolchain, Go and GDB. The two detached worktrees below use the original server code. The first also builds the uninstrumented poc.9 baseline. Choose unused sibling paths and adjust CPU numbers to match the host.

```sh
git worktree add --detach ../akashi-initial 9abce58
git worktree add --detach ../akashi-split f1dfd28
make -C ../akashi-initial build
base=../akashi-initial/bazel-bin/cli/akashi_cli
make -C ../akashi-initial phases ARGS="--clients 128 --rounds 6 --save /tmp/akashi-probe --out /tmp/initial128.json"
make -C ../akashi-initial phases ARGS="--clients 256 --rounds 6 --binary /tmp/akashi-probe --out /tmp/initial256.json"
for n in 128 256; do
  make -C ../akashi-split phases ARGS="--clients $n --rounds 6 --binary /tmp/akashi-probe --out /tmp/phase$n.json"
  make profile ARGS="--binary $base --compare-reader --clients $n --rounds 12 --out /tmp/reader$n.json"
  make profile ARGS="--baseline $base --clients $n --rounds 12 --out /tmp/server$n.json"
  python3 -B bench/paired.py /tmp/reader$n.json /tmp/server$n.json
done
make allocations ARGS="--typed --out /tmp/heap.json"
make fragments ARGS="--typed --rounds 10 --out /tmp/typed.json"
python3 -B bench/paired.py /tmp/typed.json
```
