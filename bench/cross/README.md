# JSON POST at 256 connections with two load clients

Akashi ranked second by median throughput with both clients. Ohkami led with Go and Axum led with Rust. For p99.9, Axum had the lowest median with Go and Ohkami had the lowest with Rust. Akashi led one of six rounds on p99.9 with each client.

All six frameworks recorded a lower median p99.9 with Rust. For Akashi, the paired decrease was 28.5% and Rust reported a lower p99.9 in five rounds. The change applies to the entire client-server measurement. Client scheduling, parsing and the varying host load can all affect it.

## Six frameworks

We ran each server against the [Go client](../load.go) and the [Rust client](../client/src/main.rs) back to back. Both clients used six logical CPUs (8–13) and each server used CPU 5. The server process restarted for each trial. Server order rotated across six rounds, with each server in each position once. Go went first in odd rounds and Rust went first in even rounds. Each trial had 1 s of warmup and 2 s of measurement.

The first table shows medians of the trial metrics. Ranges show the lowest and highest trial values. The final column counts rounds in which a server led its client group on throughput, p99 and p99.9. Ties count for each leader. The second table compares p99.9 within the same server and round, using Go as the denominator. A negative change means Rust recorded a shorter tail. The clients ran sequentially on a shared host. Changing clients affects both offered load and the time spent observing the response.

11,955,363 responses across 72 trials at 256 connections. The host load average ranged from 12.0 to 64.9.

| Client | Server | Req/s | Req/s range | p50 µs | p99 µs | p99.9 µs | p99.9 range µs | Leads (rate / p99 / p99.9) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Go | Ohkami | 113,512.0 | 50,142–139,236 | 1,830.7 | 12,080.4 | 20,856.5 | 17,695–24,741 | 3 / 1 / 1 |
| Go | Akashi | 90,338.0 | 61,010–149,000 | 2,299.5 | 13,396.9 | 22,195.6 | 15,815–48,600 | 2 / 1 / 1 |
| Go | Axum | 86,464.8 | 53,550–122,360 | 2,477.6 | 12,795.7 | 18,574.4 | 7,996–27,999 | 0 / 2 / 1 |
| Go | Actix Web | 77,646.8 | 26,578–98,624 | 2,970.7 | 13,857.0 | 25,519.2 | 6,107–45,811 | 1 / 1 / 1 |
| Go | Hono-Bun | 74,366.0 | 63,583–115,104 | 2,890.7 | 13,560.7 | 25,008.8 | 4,925–44,642 | 0 / 1 / 2 |
| Go | Hono-Node | 41,192.0 | 23,734–52,163 | 6,003.4 | 17,339.9 | 30,326.3 | 16,605–34,081 | 0 / 0 / 0 |
| Rust | Axum | 108,230.8 | 56,886–123,734 | 2,306.8 | 11,035.6 | 14,629.0 | 2,994–22,648 | 3 / 1 / 1 |
| Rust | Akashi | 104,868.0 | 71,346–149,054 | 2,207.1 | 10,209.6 | 17,119.3 | 7,007–21,291 | 1 / 1 / 1 |
| Rust | Ohkami | 96,893.0 | 70,804–158,888 | 2,400.8 | 9,585.9 | 11,409.3 | 8,814–16,917 | 1 / 2 / 2 |
| Rust | Actix Web | 83,374.8 | 29,390–110,038 | 2,688.6 | 12,769.6 | 21,105.1 | 13,346–76,031 | 1 / 0 / 0 |
| Rust | Hono-Bun | 81,315.5 | 42,702–101,170 | 2,721.9 | 9,699.9 | 13,904.9 | 6,435–22,762 | 0 / 2 / 2 |
| Rust | Hono-Node | 47,192.5 | 33,244–60,610 | 4,643.7 | 16,011.0 | 22,510.0 | 17,965–30,261 | 0 / 0 / 0 |

| Server | Go p99.9 µs | Rust p99.9 µs | Median paired change | Lower with Rust |
|---|---:|---:|---:|---:|
| Akashi | 22,195.61 | 17,119.29 | -28.5% | 5/6 |
| Hono-Node | 30,326.34 | 22,509.99 | -13.4% | 3/6 |
| Hono-Bun | 25,008.79 | 13,904.93 | -29.3% | 5/6 |
| Axum | 18,574.43 | 14,628.98 | -21.4% | 4/6 |
| Ohkami | 20,856.49 | 11,409.26 | -45.6% | 6/6 |
| Actix Web | 25,519.18 | 21,105.15 | -10.9% | 4/6 |

[Raw six-server trials](servers.json) · [Earlier Go comparison](../concurrency.md)

## Can we reproduce the p99.9 increase?

The [original Go profile](../phases/README.md) measured a 5.6% paired increase in p99.9 when Akashi started storing the first response header inline. We reused those exact poc.9 and poc.10 server executables and crossed them with both clients. The four combinations rotated through all four positions three times each. Each combination followed each of the others equally often within a round. Each trial used a 300 ms warmup and a 1 s measurement.

This repeat kept the same connections through warmup and measurement. The original scheduler profile started a fresh client process after warmup. The original and repeat also ran under different host loads. Compare the two builds within each experiment.

4,978,619 responses across 48 trials at 256 connections. The host load average ranged from 42.2 to 66.6.

| Client and metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| Go Requests/s | 104,434.50 | 107,488.50 | -2.3% | 4/12 |
| Go p50 µs | 2,182.28 | 2,146.65 | +1.7% | 5/12 |
| Go p99 µs | 12,270.20 | 12,498.10 | +21.2% | 5/12 |
| Go p99.9 µs | 22,308.21 | 19,305.16 | +19.2% | 4/12 |
| Rust Requests/s | 112,266.50 | 117,467.50 | +8.1% | 10/12 |
| Rust p50 µs | 2,250.16 | 2,094.98 | -4.8% | 10/12 |
| Rust p99 µs | 4,938.14 | 4,572.68 | -5.3% | 8/12 |
| Rust p99.9 µs | 8,111.89 | 6,424.56 | -14.9% | 7/12 |

Go repeated the direction of the previous p99.9 result. The median within-round change was +19.2%, with four improvements in twelve pairs. Although the independent Go medians fell from 22.31 to 19.31 ms, the slower observation in eight individual pairs was poc.10. With Rust, p99.9 fell 14.9% within pairs and improved in seven pairs. Throughput also moved in opposite directions. The allocation saving is reproducible in the heap probe, but these samples do not establish a consistent tail latency effect across clients.

[Raw build comparison](headers.json)

## What the clients measure

Both clients use the same [four requests](../posts.py) and send identical HTTP/1.1 bytes for a given port. Each persistent TCP connection has one outstanding request. Its case sequence starts at the connection index modulo four and advances after every response. The clients wait until all connections are ready, then use a common start and end time within each run. Only requests started in the measurement window and completed before its end count. The clients also check warmup and boundary responses.

Each latency sample runs from just before sending through reading the entire response, including HTTP parsing. Go uses the standard HTTP reader, reads through EOF and closes the response body. Rust uses Tokio, httparse and an 8 KiB buffer per connection. Its parser supports the length-delimited HTTP/1.1 responses in this workload and rejects transfer encoding, duplicate lengths and oversized frames. Both clients verify status, body bytes and persistence before continuing. A separate Python preflight checks the content type, route header and additional validation cases.

Both use a monotonic clock and sort individual samples after the measurement. For a percentile fraction *p*, the zero-based index is floor(*p* × count). The runner rejects idle connections. The reports use per-trial percentiles, never a single percentile pooled across runs. Median percentage changes come from paired ratios and can differ in sign from the change between two independent medians.

These closed-loop measurements include client scheduling and network time. A delayed response also delays the next request on that socket. The results apply to this workload and host. They cannot establish maximum server capacity or isolate server CPU time.

## Reproduce

Use the [test prerequisites](../../README.md#tests) and Linux taskset. The second command sequence builds the older CLI in a sibling worktree with access to the same Rattle toolchain. Set `--cpu` and `--clients-cpu` to disjoint CPU sets available on your machine. The recorded executable hashes in the JSON files identify the measured builds. The [runner](../cross.py) shipped in `2910534`. The six-server run started with `4662f7f` checked out and that runner in the working tree.

```sh
make cross ARGS="--clients 256 --out /tmp/servers.json"
python3 -B bench/cross_report.py /tmp/servers.json

git worktree add --detach ../akashi-poc9 v0.1.0-poc.9
make -C ../akashi-poc9 build
make cross ARGS="--clients 256 --baseline ../akashi-poc9/bazel-bin/cli/akashi_cli --rounds 12 --warm-ms 300 --measure-ms 1000 --out /tmp/headers.json"
python3 -B bench/cross_report.py /tmp/headers.json
```
