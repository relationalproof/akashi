# Profiling JSON requests

The main improvement in this run was lower CPU time per request. Under load on this shared host, the throughput and p99 results were much less consistent.

## HTTP with 16 connections

The [driver](profile.py) alternates the previous and current binaries on CPU 5. Each trial starts a fresh single-worker server and checks the same [JSON requests](posts.py) used in the framework comparison. The client runs on CPUs 8–13. After 300 ms of warmup, a new client measures one second of traffic. Each connection carries one outstanding request at a time.

The driver reads the server thread's Linux `/proc/<pid>/schedstat` counters before and after the measured client. CPU time includes server-side connection setup and teardown during that interval. Dividing by completed requests estimates the CPU cost per request. Runnable wait is the total time the server was ready to run but waiting for a CPU. It excludes time asleep waiting for I/O. This aggregate counter cannot attribute a delay to a particular request.

| Comparison | Build | CPU µs/request | Runnable wait ms/trial | Requests/s | p50 µs | p99 µs |
|---|---|---:|---:|---:|---:|---:|
| [Six rounds](profile-json.json) | Baseline | 5.20 | 160.9 | 85,229 | 102.9 | 2,107.7 |
| Six rounds | JSON changes | 4.83 | 164.0 | 83,453 | 98.5 | 2,178.7 |
| [Ten rounds](profile.json) | Baseline | 5.46 | 136.3 | 85,781 | 113.0 | 1,926.3 |
| Ten rounds | JSON and HTTP changes | 4.92 | 154.8 | 86,362 | 105.5 | 1,816.4 |

Each row shows medians. Both comparisons use [5983836](https://github.com/relationalproof/akashi/commit/5983836) as the baseline. The first compares [9a13bac](https://github.com/relationalproof/akashi/commit/9a13bac) after bulk string scanning and borrowing JSON literals. The second includes the Unicode decoder and direct HTTP header output from [20dc8f7](https://github.com/relationalproof/akashi/commit/20dc8f7). The host load changed between comparisons, so compare rows within each pair.

The final build used less CPU per request in nine of ten paired rounds. Its median was 9.8% lower. Median throughput increased 0.7%. Median p99 fell 5.7%, but only four paired rounds had lower p99. The server's runnable wait ranged from 55 to 232 ms per trial. Trials with more runnable wait tended to have higher p99. These data do not establish a consistent tail latency improvement.

## JSON echo without sockets

The [echo workload](codec.rt) passes a complete HTTP request to the in-process decoder, looks up the title and returns it as JSON. It checks the complete wire response on every iteration. It includes HTTP parsing, routing, JSON recognition, decoding, string escaping, and response formatting. It excludes network I/O and typed validation.

The [CPU and elapsed time trials](codec.json) alternate two O3 builds for ten rounds. The driver increases the iteration count until each sample consumes at least 50 ms of thread CPU time. The table shows median nanoseconds per request. Body sizes include the JSON envelope.

| Body | Baseline CPU | Current CPU | Baseline elapsed | Current elapsed |
|---|---:|---:|---:|---:|
| Short string, 17 bytes | 539 | 428 | 541 | 437 |
| Unicode and escapes, 460 bytes | 3,098 | 2,535 | 3,161 | 2,568 |
| 1 KiB ASCII title, 1,036 bytes | 3,991 | 2,133 | 4,017 | 2,161 |

The [initial elapsed-time run](codec-wall.json) used a 50 ms wall-clock threshold. The escaped case took 11% longer by median in that run. In the follow-up, the new code used less thread CPU in nine of ten paired rounds for that case. The 1 KiB ASCII case improved in all pairs of both runs. Only the follow-up measured CPU time directly.

## Reproduce

Run the following from the repository root with the baseline commit available locally. The in-process comparison builds temporary copies automatically. For the socket comparison, put a baseline worktree beside this repository so it shares the same sibling Rattle checkout.

```sh
make fragments ARGS="--codec --rounds 10 --out /tmp/akashi-codec.json"
git worktree add --detach ../akashi-baseline 5983836
make -C ../akashi-baseline build
make profile ARGS="--rounds 10 --baseline ../akashi-baseline/bazel-bin/cli/akashi_cli --out /tmp/akashi-profile.json"
git worktree remove ../akashi-baseline
```

Use `make profile` alone for the current binary. Adjust `--cpu` and `--clients-cpu` for the host. The driver requires Linux scheduler counters. Measure on a quiet host before drawing conclusions about tail latency.
