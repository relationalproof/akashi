# HTTP response encoding

**The new writer used 17.8% less CPU per response in the isolated test.** Header construction and wire encoding took less CPU in all eight pairs. JSON string escaping stays unchanged. Grouping JSON punctuation produced nearly identical serialization time to the length-only build and increased median combined cost.

**No sustained trial reached two million responses in any full second.** At depth 32 the four short comparisons showed paired throughput gains from 1.3% to 8.2%. All four had lower median batch p99 and server CPU cost per request. At depth 1 the default configuration was faster in only one of eight initial pairs. The [sequential replay](#sequential-replay) found lower median p99 on both CPUs and mixed throughput.

## In-process CPU time

The [driver](../response_cost.rt) measures thread CPU nanoseconds per response on CPU 14. Each sample repeats the same four [JSON POST response cases](../posts.py) until it uses at least 30 ms of thread CPU time. The driver checks the complete HTTP bytes against independent expectations before timing. Each executable occupies every position twice over [eight rounds](cpu.json). The absolute columns are medians. Changes use medians of within-round ratios.

- **Original** uses the [poc.26 encoder](https://github.com/relationalproof/akashi/tree/v0.1.0-poc.26/src).
- **Length** writes the decimal body length and final CRLF pair from a stack buffer. The default content type and the Content-Length prefix share one append.
- **Punctuation** adds an [experimental JSON change](punctuation.patch) to Length. It groups adjacent delimiters into string literals. Compare it with Length to isolate the change.
- **Current** builds on Length. It copies header names and values directly from string slices and skips case-insensitive comparisons when byte lengths differ. All header validation still applies.

The JSON row creates and drops the string object. The header row creates and drops a response with an empty body and sets X-Route on the three successful responses. The wire row borrows prepared responses, writes the status line and headers, and copies the body to a reusable buffer. The combined row builds the whole response, writes it, and releases it. These are separate loops with different compiler and allocator behavior, so the rows need not sum to the combined cost. The JSON implementation is identical in Original, Length, and Current.

| Stage | Original | Length | Punctuation | Current | Current vs. original | Lower CPU |
|---|---:|---:|---:|---:|---:|---:|
| json | 60.77 | 62.76 | 62.84 | 59.92 | -4.4% | 6/8 |
| header | 38.71 | 39.49 | 40.65 | 24.09 | -38.6% | 8/8 |
| wire | 30.54 | 24.84 | 24.85 | 22.66 | -24.9% | 8/8 |
| combined | 132.12 | 128.88 | 135.91 | 107.66 | -17.8% | 6/8 |

## HTTP over loopback

The [socket trials](timing.json) compare the previous and current Rason servers. Stock uses the default 8 KiB input buffer per connection. Wide uses the [experimental 16 KiB worker buffer](../read-budget/README.md) in both versions. The previous binaries are the ones from the [adaptive study](../adaptive/timing.json). Both [stock](private8.json) and [wide](borrowed16.json) matched the previous native CLI on status, headers, and body across all 14,922 JSON inputs.

Each trial uses one server CPU and six separate client cores in the same L3 group. The Rust client uses 32 persistent connections after a separate 400 ms warmup. It validates the status and body of every response, including expected 400 errors. At depth 1, the client waits for each response. At depth 32, it sends a whole batch before reading any responses. Batch p99 includes the client write and validation of the last response. These are closed-loop tests on a shared host.

Four short rounds rotate all builds at each depth on each CPU. The table reports independent medians, with arrows pointing from old to new. Changes and faster-round counts compare throughput within each round. Throughput includes the final drain in both elapsed time and response count. The sustained check requires **at least 2,000,000 validated responses in every full second on both CPUs**. The ten-second trials reverse build order on the second CPU and exclude the drain from the per-second counts. One sustained run per build per CPU limits conclusions about repeatability.

122,547,080 checked responses in 72 trials. Host load ranged from 22.1 to 89.1.

### One-second comparisons

| CPU | Depth | Policy | Old req/s | New req/s | Paired change | Faster | CPU ns/request | Batch p99 µs |
|---:|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 1 | stock | 328,526 | 305,568 | -6.4% | 0/4 | 1986 → 2040 | 259.3 → 391.8 |
| 14 | 1 | wide | 298,723 | 305,253 | -0.3% | 2/4 | 2103 → 2056 | 352.0 → 290.8 |
| 14 | 32 | stock | 1,065,982 | 1,060,335 | +8.2% | 2/4 | 785 → 760 | 2,380.5 → 2,071.7 |
| 14 | 32 | wide | 1,374,795 | 1,428,438 | +5.8% | 2/4 | 645 → 632 | 1,840.8 → 1,808.8 |
| 6 | 1 | stock | 295,154 | 293,970 | -3.1% | 1/4 | 2138 → 2124 | 303.7 → 269.4 |
| 6 | 1 | wide | 291,656 | 305,875 | +6.1% | 3/4 | 2173 → 2070 | 322.3 → 223.9 |
| 6 | 32 | stock | 986,752 | 1,089,137 | +1.3% | 2/4 | 808 → 751 | 2,450.1 → 2,198.5 |
| 6 | 32 | wide | 1,198,758 | 1,346,189 | +6.8% | 4/4 | 722 → 660 | 2,357.7 → 1,969.1 |

### Ten consecutive seconds at depth 32

| CPU | Build | Minimum/s | Median/s | Maximum/s | Seconds ≥ 2M | CPU ns/request | Batch p99 µs |
|---:|---|---:|---:|---:|---:|---:|---:|
| 6 | stock-old | 513,472 | 801,072 | 911,360 | 0/10 | 830 | 5,329.1 |
| 6 | stock-new | 584,416 | 695,536 | 823,072 | 0/10 | 835 | 5,227.3 |
| 6 | wide-old | 856,512 | 976,944 | 1,122,528 | 0/10 | 760 | 3,738.0 |
| 6 | wide-new | 861,184 | 1,029,936 | 1,117,632 | 0/10 | 747 | 3,550.1 |
| 14 | stock-old | 758,368 | 911,104 | 1,013,152 | 0/10 | 837 | 3,089.4 |
| 14 | stock-new | 877,952 | 1,067,728 | 1,195,744 | 0/10 | 763 | 2,451.2 |
| 14 | wide-old | 873,984 | 963,056 | 1,076,160 | 0/10 | 790 | 3,490.6 |
| 14 | wide-new | 854,816 | 1,000,320 | 1,041,568 | 0/10 | 776 | 3,453.3 |

## Checking single-request performance

The [follow-up](sequential.json) uses the same client and two stock binaries as the first sweep. It runs eight one-second pairs per CPU, alternating which binary goes first. Each connection waits for a response before sending its next request. The follow-up ran after the first sweep at a different host load, so the two data sets stay separate.

5,443,220 checked responses in 32 trials. Host load ranged from 137.5 to 145.6.

### Sequential replay

| CPU | Depth | Policy | Old req/s | New req/s | Paired change | Faster | CPU ns/request | Batch p99 µs |
|---:|---:|---|---:|---:|---:|---:|---:|---:|
| 14 | 1 | stock | 158,986 | 179,688 | +12.5% | 6/8 | 2570 → 2519 | 2,473.7 → 2,208.6 |
| 6 | 1 | stock | 177,486 | 184,938 | -3.5% | 3/8 | 2437 → 2419 | 2,184.5 → 1,941.1 |

The new encoder won nine of sixteen follow-up pairs. The paired change was +12.5% on CPU 14 and −3.5% on CPU 6. On CPU 14 the direction reversed from the first comparison. Both CPUs saw slightly lower median server CPU time per request and lower median p99 in this replay. We kept the header changes for their measured encoding savings. These runs leave the effect on sequential throughput uncertain.

## Reproduce

Use the [test prerequisites](../../README.md#tests) and Linux taskset. Run from the repository root. The temporary worktree sits alongside Akashi to share the same Rattle and Rason checkouts. The server build script also builds the other fixed socket configurations. To change the placement, pass two `--group SERVER CLIENTS` pairs in `ARGS` as in the [read size study](../read-budget/README.md#reproduce).

```sh
set -eu
out=$(mktemp -d)
old=$(mktemp -d ../akashi-before.XXXXXX)
git worktree add --detach "$old" v0.1.0-poc.26
(cd "$old" && python3 -B bench/read_budget_build.py --out "$out/old")
git worktree remove "$old"
python3 -B bench/read_budget_build.py --out "$out/new"
for build in private8 borrowed16; do
    python3 -B bench/depth.py "$out/new/$build/rason_server" \
        --baseline "$out/old/private8/akashi_cli" --out "$out/$build.json"
done
make read-budget ARGS="--response-baseline $out/old --bin $out/new --out $out/timing.json"
make read-budget ARGS="--response-baseline $out/old --bin $out/new --sequential --out $out/sequential.json"

python3 -B bench/response_cost.py --revision v0.1.0-poc.26 --out "$out/original"
python3 -B bench/response_cost.py --revision afbe4e4 --out "$out/length"
python3 -B bench/response_cost.py --revision afbe4e4 --punctuation --out "$out/punctuation"
python3 -B bench/response_cost.py --out "$out/current"
python3 -B bench/response_cost.py --compare "$out" --out "$out/cpu.json"
python3 -B bench/response_report.py "$out"
```
