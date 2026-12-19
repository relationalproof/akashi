# Direct JSON responses

This study covers the original two-pass writer in [poc.28](https://github.com/relationalproof/akashi/tree/v0.1.0-poc.28). Use that tag to reproduce these measurements. The [single-pass follow-up](../backfill/README.md) compares the two implementations.

**The warmed response writer made zero heap allocations and zero resizes in all 12 observed sends.** Three of four cases also had zero allocations across the entire in-process request, including HTTP parsing, routing, validation, and response encoding. The escaped Unicode title still needed one allocation and two resizes before the send began.

The [Rason example](../../examples/rason/src/main.rt) opts into this API. Existing handlers can continue returning an owned `Response`. In our [loopback comparison](#http-over-loopback), fewer allocations did not produce a consistent throughput gain. No sustained run reached two million responses in a full second.

## API and limits

`App::post_json_into` accepts an endpoint with a single-use `JsonOutput` destination. The handler owns request validation. The optional Rason adapter provides [post_text_into and TextWriter](../../adapters/rason/src/lib.rt) for a single required string field. A handler may use the decoded string until it returns.

- `out.send(status, fields, header)` accepts an object of string pairs and up to one checked response header. Invalid header names, invalid values, and server-managed names fail before any response bytes are appended. `out.send_or_else` accepts a fallback for dynamic header errors.
- `out.response(response)` returns an ordinary owned response. In-process dispatch and any route with middleware also take the owned path, so middleware can inspect, modify, or replace a response.
- The [direct writer](../../src/http.rt) counts escaped UTF-8 bytes and emits Content-Length, then appends the same [JSON fragments](../../src/json.rt) into the HTTP output buffer. This makes two passes over the fields. It removes the intermediate body string and the copy from that string into the batch. Input text is still copied into the outgoing bytes. The writer honors connection close, custom content types, and bodyless 204 and 304 responses.
- A new or growing batch buffer can allocate. Other allocations may occur in decoding, query handling, middleware, or application code. The measurements below exclude connection setup and kernel buffers.

## Heap measurements

The [probe](../direct_output.py) compiles the adapter, its example handler, and the private decoder together. It uses the baseline code generator so allocator entry points remain visible to GDB. Each case starts with a 37-byte allocation and a resize to 101 bytes for calibration. A warmup grows the output vector. Three measured repetitions clear that vector and reuse its capacity. The driver checks the complete HTTP bytes after each repetition.

In the [captured results](heap.json), calls are **allocations / resizes per request**. Bytes sum the requested sizes of these operations, including resize targets. They measure neither peak memory nor bytes copied. A [second breakpoint](send.gdb) marks entry to `JsonOutput::send`. The last column covers that entry through completion of the decoder call. The escaped case allocated 8 bytes and resized to 16 and 32 bytes before crossing this boundary.

| Case | Owned calls | Direct calls | Owned bytes | Direct bytes | After send begins |
|---|---:|---:|---:|---:|---:|
| Short title | 3 / 0 | 0 / 0 | 62 | 0 | 0 / 0 |
| Escaped Unicode | 4 / 3 | 1 / 2 | 237 | 56 | 0 / 0 |
| 1 KiB ASCII | 3 / 0 | 0 / 0 | 1,076 | 0 | 0 / 0 |
| Schema error | 1 / 0 | 0 / 0 | 46 | 0 | 0 / 0 |

## In-process CPU time

All four paired medians increased. The largest increase was 6.3% for escaped Unicode, where direct output used more CPU in five of six pairs. Counting the escaped output and then writing it scans the strings twice. This comparison measures the whole request, so it cannot isolate how much time the extra scan costs.

The [optimized probes](cpu.json) ran on CPU 14 in six pairs, alternating the order of the two executables. Both use O3 code generation. Each [measurement](../measure.rt) covers a complete request from HTTP parsing through comparison with the expected wire bytes. It includes routing and Rason validation and excludes socket I/O. The loop reuses output capacity and runs for at least 50 ms of Linux thread CPU time per case. The two time columns are independent medians. The change is the median of the six within-pair percentage changes.

| Case | Owned ns/request | Direct ns/request | Paired change | Lower CPU |
|---|---:|---:|---:|---:|
| Short title | 557.71 | 563.81 | +0.7% | 3/6 |
| Escaped Unicode | 718.04 | 763.53 | +6.3% | 1/6 |
| 1 KiB ASCII | 650.08 | 654.93 | +0.3% | 3/6 |
| Schema error | 420.02 | 435.89 | +3.0% | 1/6 |

## HTTP over loopback

The old binaries match the Rason servers from the [previous response study](../response/README.md) by SHA-256. The new servers opt into direct output. Stock uses the default 8 KiB input buffer per connection. Wide borrows an [experimental 16 KiB worker buffer](../read-budget/README.md). For both [stock](private8.json) and [wide](borrowed16.json), status, ordered headers, and body matched the corresponding old server across 14,922 inputs, including 765 successes and 14,157 validation errors.

The socket binaries predate the optional `send_or_else` helper. The measured route calls `send` directly. A [repeat check](final-stock.json) with the final stock server matched the same poc.27 binary on all 14,922 inputs.

Each [trial](timing.json) used a single server worker on CPU 14 or 6 and Rust clients on CPUs 8–13 or 0–5, respectively. After a separate 400 ms warmup, the clients used 32 persistent connections. They sent one request or a batch of 32 per connection before waiting for the responses. They checked every status and body. Batch p99 includes the write and validation of the last response.

Four short rounds rotated build order. Throughput includes the final drain. Arrows point from old to new. The absolute numbers are independent medians, while the change and win count compare throughput within each round. The ten-second trials reversed build order on the second CPU and counted only full seconds. The goal requires at least 2,000,000 validated responses in every full second on both CPUs.

Stock had lower median batch p99 on both CPUs at depth 1. At depth 32 the four short comparisons showed paired throughput changes between −2.7% and −0.1%. The best sustained median was 1,014,208 responses/s with the new wide build on CPU 6. Heavy shared-host load and one sustained run per build on each CPU limit conclusions about small differences. Direct output remains opt-in.

80,816,500 checked responses in 72 trials. Host load ranged from 111.3 to 146.1.

### One-second comparisons

| CPU | Depth | Policy | Old req/s | New req/s | Paired change | Faster | CPU ns/request | Batch p99 µs |
|---:|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 1 | stock | 90,888 | 135,876 | +4.6% | 3/4 | 2735 → 2648 | 4,119.2 → 3,369.9 |
| 14 | 1 | wide | 99,469 | 91,907 | -6.3% | 1/4 | 2667 → 2611 | 3,877.3 → 4,154.5 |
| 14 | 32 | stock | 572,519 | 570,353 | -2.7% | 1/4 | 915 → 940 | 6,813.5 → 5,975.5 |
| 14 | 32 | wide | 668,412 | 637,101 | -0.2% | 2/4 | 859 → 841 | 5,623.5 → 6,086.9 |
| 6 | 1 | stock | 196,199 | 213,802 | +1.3% | 2/4 | 2392 → 2401 | 2,163.0 → 1,484.1 |
| 6 | 1 | wide | 213,546 | 209,681 | -2.2% | 2/4 | 2325 → 2360 | 1,728.6 → 1,735.3 |
| 6 | 32 | stock | 855,128 | 876,609 | -0.5% | 2/4 | 823 → 825 | 3,737.3 → 3,416.0 |
| 6 | 32 | wide | 895,859 | 893,415 | -0.1% | 2/4 | 795 → 771 | 3,823.8 → 3,986.5 |

### Ten consecutive seconds at depth 32

| CPU | Build | Minimum/s | Median/s | Maximum/s | Seconds ≥ 2M | CPU ns/request | Batch p99 µs |
|---:|---|---:|---:|---:|---:|---:|---:|
| 6 | stock-old | 594,432 | 763,808 | 908,736 | 0/10 | 847 | 4,220.5 |
| 6 | stock-new | 763,136 | 818,192 | 906,112 | 0/10 | 830 | 3,979.3 |
| 6 | wide-old | 829,280 | 946,144 | 1,073,664 | 0/10 | 781 | 3,877.2 |
| 6 | wide-new | 907,712 | 1,014,208 | 1,095,840 | 0/10 | 758 | 3,606.9 |
| 14 | stock-old | 329,984 | 381,696 | 497,568 | 0/10 | 964 | 6,948.1 |
| 14 | stock-new | 300,544 | 366,352 | 500,288 | 0/10 | 985 | 8,121.1 |
| 14 | wide-old | 355,296 | 413,296 | 512,672 | 0/10 | 869 | 7,441.5 |
| 14 | wide-new | 367,936 | 426,032 | 468,480 | 0/10 | 837 | 7,138.9 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux x86-64, GDB, and taskset. Run from the repository root with the poc.27 commit and tag available locally. The temporary worktree shares the sibling Rattle and Rason checkouts. Adjust CPU 14 and the two [server and client groups](../read-budget/README.md#reproduce) for your host.

```sh
set -eu
out=$(mktemp -d)
old=$(mktemp -d ../akashi-before.XXXXXX)
git worktree add --detach "$old" v0.1.0-poc.27
(cd "$old" && python3 -B bench/read_budget_build.py --out "$out/old")
git worktree remove "$old"
python3 -B bench/read_budget_build.py --out "$out/new"
for build in private8 borrowed16; do
    python3 -B bench/depth.py "$out/new/$build/rason_server" \
        --baseline "$out/old/$build/rason_server" --out "$out/$build.json"
done
make rason-server
python3 -B bench/depth.py bazel-bin/examples/rason/rason_server \
    --baseline "$out/old/private8/rason_server" --out "$out/final-stock.json"
make read-budget ARGS="--response-baseline $out/old --bin $out/new --out $out/timing.json"
python3 -B bench/direct_output.py --bin "$out/heap" --out "$out/heap.json"
python3 -B bench/direct_output.py --cpu 14 --bin "$out/cpu" --out "$out/cpu.json"
python3 -B bench/direct_report.py "$out"
```
