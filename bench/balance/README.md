# Does balancing socket counts help Akashi's tail latency?

**Keep the current SO_REUSEPORT behavior.** The least-connections candidate assigned 64 sockets to each of four workers in all 48 candidate trials. The largest worker share of server CPU fell in 43 of 48 pairs. Scheduled p99.9 improved in 24 pairs and server CPU time per request fell in 20.

At 90,000 scheduled requests per second, paired p99.9 fell 9.8% with a fixed payload per socket and rose 22.0% with rotating payloads. Both runs spent over 75% of the slowest requests' elapsed time waiting for earlier responses on the same socket at this rate. The two mixes ran separately on a busy shared host. We cannot attribute the reversal to the payload order alone.

## Runtime experiment

The [default worker](../../src/runtime.rt) owns every connection it accepts. The [experimental patch](least.patch) keeps the same listener per worker. Before registering an accepted connection, it reserves space on the worker with the fewest active connections, preferring the accepting worker on ties. It protects counts with a mutex and moves a remote socket through the receiving worker's inbox. The receiver adopts pending sockets on an unfamiliar ready descriptor and during idle cleanup. Once assigned, a connection stays with its owner. The [builder](../balance_build.py) applies this patch only to a temporary source tree.

The candidate matched the native CLI on [14,922 HTTP responses](parity.json). The [ownership tests](../../tests/worker_balance.py) close every connection on one worker, hold partial requests open on the others and check replacement connections and existing responses. The candidate also closes sockets that never sent a first byte. These tests cover behaviors that a throughput run on persistent sockets leaves untested.

## Method

The [runner](../balance.py) starts a new four-worker Rason server on CPUs 2–5 for each trial. The [Rust client](../client/src/paced.rs) uses CPUs 8–13 and connects 256 persistent sockets. It sends the local TCP ports in connection order over a temporary Unix socket before warmup. The runner matches the ports to established server socket inodes and then to epoll registrations in Linux procfs. It checks for missing or duplicate owners. Each digit in the recorded `owners` string identifies the poller for that socket in increasing epoll descriptor order.

After the snapshot, the client schedules 300 ms of warmup followed by one second of measured arrivals. The two rates and two builds run in both orders over twelve rounds. Each trial checks every status and body and drains outstanding work. The CPU interval covers warmup, measurement, drain and client shutdown. It excludes connection setup, so it cannot establish the cost of handing off new connections under churn.

The [report](../balance_report.py) replays the arrival schedule using the socket assignments. For each trial it takes the largest worker count or share for each metric independently. A 25% share is even across four workers. Body bytes include the UTF-8 request and response bodies, excluding headers. Tail share counts requests at or above the trial's p99.9 cutoff including ties. The client counts these from measured request times. Server CPU is the sum of Linux schedstat CPU time over all four threads, divided by all completed requests including warmup. Thread CPU samples are sorted independently of poller IDs.

The first two numeric columns are medians across trials. Paired changes are medians of candidate-to-default ratios within rounds, minus one. These can differ in direction. Lower pairs count strict reductions. See [pacing measurements](../pacing/README.md#measurement) for the four elapsed-time intervals and the fraction of requests finishing past the end of the measurement window.

## Fixed payload per connection

[Raw trials](fixed.json) cycle through four [payloads](../posts.py) globally. Each socket repeats one case because 256 is divisible by four. At 30,000 requests per second the candidate's busiest worker by body bytes handled a median 31.85% of the bytes despite the equal socket counts.

2,880,000 measured responses in 48 trials. Host load ranged from 79.5 to 109.8.

### 30,000 scheduled requests per second

| Metric | Default | Least connections | Median paired change | Lower pairs |
|---|---:|---:|---:|---:|
| Most sockets | 70.50 | 64.00 | -9.2% | 12/12 |
| Peak request share (%) | 27.53 | 25.00 | -9.2% | 12/12 |
| Peak body byte share (%) | 30.15 | 31.85 | +8.1% | 2/12 |
| Peak tail share (%) | 45.00 | 33.33 | -7.9% | 7/12 |
| Peak CPU share (%) | 27.20 | 26.12 | -2.3% | 8/12 |
| Server CPU ns/request | 8,852.08 | 9,283.82 | +1.6% | 4/12 |
| p50 µs | 39.52 | 38.81 | -3.0% | 7/12 |
| p99 µs | 2,878.15 | 2,919.76 | -0.4% | 6/12 |
| p99.9 µs | 4,771.42 | 4,447.27 | -5.9% | 6/12 |
| From send p99.9 µs | 3,450.99 | 3,338.70 | +3.1% | 5/12 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| default | 360 | 47.1% | 0.0% | 29.0% | 23.9% |
| least | 360 | 18.5% | 1.1% | 42.4% | 38.0% |

| Build | Past end | Equal connection counts |
|---|---:|---:|
| default | 0.01% | 0/12 |
| least | 0.03% | 12/12 |

### 90,000 scheduled requests per second

| Metric | Default | Least connections | Median paired change | Lower pairs |
|---|---:|---:|---:|---:|
| Most sockets | 72.50 | 64.00 | -11.7% | 12/12 |
| Peak request share (%) | 28.32 | 25.00 | -11.7% | 12/12 |
| Peak body byte share (%) | 30.62 | 30.35 | -3.0% | 7/12 |
| Peak tail share (%) | 68.33 | 77.78 | +1.0% | 6/12 |
| Peak CPU share (%) | 27.99 | 25.41 | -7.4% | 12/12 |
| Server CPU ns/request | 6,489.23 | 6,449.02 | +1.2% | 4/12 |
| p50 µs | 11,730.53 | 6,346.55 | -25.0% | 8/12 |
| p99 µs | 31,830.19 | 28,426.40 | -7.4% | 7/12 |
| p99.9 µs | 40,851.45 | 37,600.54 | -9.8% | 7/12 |
| From send p99.9 µs | 12,576.68 | 11,241.63 | -12.9% | 8/12 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| default | 1,080 | 13.6% | 75.6% | 2.2% | 8.6% |
| least | 1,080 | 10.6% | 78.2% | 1.8% | 9.4% |

| Build | Past end | Equal connection counts |
|---|---:|---:|
| default | 1.90% | 0/12 |
| least | 1.11% | 12/12 |

## Rotating payloads

[Raw trials](rotating.json) shift the starting case by one after each pass over the 256 sockets. Each socket sees all four payloads every four passes. The total number of requests for each case stays the same. In this run the peak byte share fell in all 24 pairs.

2,880,000 measured responses in 48 trials. Host load ranged from 83.7 to 99.1.

### 30,000 scheduled requests per second

| Metric | Default | Least connections | Median paired change | Lower pairs |
|---|---:|---:|---:|---:|
| Most sockets | 73.50 | 64.00 | -12.9% | 12/12 |
| Peak request share (%) | 28.71 | 25.00 | -12.9% | 12/12 |
| Peak body byte share (%) | 28.70 | 25.06 | -12.5% | 12/12 |
| Peak tail share (%) | 38.33 | 43.33 | +0.0% | 5/12 |
| Peak CPU share (%) | 28.34 | 25.47 | -7.6% | 12/12 |
| Server CPU ns/request | 9,151.01 | 9,337.51 | -0.9% | 7/12 |
| p50 µs | 55.51 | 74.25 | +0.3% | 6/12 |
| p99 µs | 2,338.85 | 2,904.67 | +21.6% | 5/12 |
| p99.9 µs | 3,575.68 | 4,765.26 | +18.1% | 6/12 |
| From send p99.9 µs | 2,991.77 | 2,724.86 | +19.1% | 5/12 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| default | 360 | 40.5% | 0.0% | 28.3% | 31.2% |
| least | 360 | 25.7% | 0.0% | 33.3% | 41.0% |

| Build | Past end | Equal connection counts |
|---|---:|---:|
| default | 0.21% | 0/12 |
| least | 0.01% | 12/12 |

### 90,000 scheduled requests per second

| Metric | Default | Least connections | Median paired change | Lower pairs |
|---|---:|---:|---:|---:|
| Most sockets | 71.50 | 64.00 | -10.5% | 12/12 |
| Peak request share (%) | 27.93 | 25.00 | -10.5% | 12/12 |
| Peak body byte share (%) | 27.93 | 25.01 | -10.5% | 12/12 |
| Peak tail share (%) | 53.33 | 52.78 | +0.0% | 5/12 |
| Peak CPU share (%) | 27.56 | 25.32 | -7.2% | 11/12 |
| Server CPU ns/request | 6,477.10 | 6,723.84 | +0.8% | 5/12 |
| p50 µs | 3,899.79 | 2,776.40 | +3.5% | 6/12 |
| p99 µs | 29,971.30 | 35,698.77 | +31.9% | 5/12 |
| p99.9 µs | 35,653.37 | 43,177.80 | +22.0% | 5/12 |
| From send p99.9 µs | 12,246.01 | 13,513.13 | +15.7% | 4/12 |

| At or above p99.9 | Requests | Release | Busy socket | Dispatch | Response |
|---|---:|---:|---:|---:|---:|
| default | 1,080 | 13.0% | 76.3% | 1.3% | 9.4% |
| least | 1,080 | 11.1% | 79.2% | 1.1% | 8.6% |

| Build | Past end | Equal connection counts |
|---|---:|---:|
| default | 1.17% | 0/12 |
| least | 0.49% | 12/12 |

## Reproduce

Install the [test dependencies](../../README.md#tests), Git and Linux `taskset`. The runner reads the server's socket and epoll information under `/proc`. Adjust CPU numbers to the host using distinct physical cores. Temporary builds can have different digests.

```sh
out=$(mktemp -d)
make check rason-check
python3 -B bench/balance_build.py --out "$out"
AKASHI_TEST_BINARY="$out/akashi_cli" python3 tests/runtime.py Runtime
AKASHI_LEAST_CLI="$out/akashi_cli" python3 -B tests/worker_balance.py
python3 -B bench/depth.py "$out/rason_server"
make balance ARGS="--candidate $out/rason_server --out $out/fixed.json"
make balance ARGS="--candidate $out/rason_server --rotate-cases --out $out/rotating.json"
for file in "$out"/*.json; do python3 -B bench/balance_report.py "$file"; done
```
