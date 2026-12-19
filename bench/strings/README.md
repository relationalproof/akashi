# JSON string scanning and length validation

The [poc.7 baseline](https://github.com/relationalproof/akashi/commit/ca43a35) checked the string parser's mode on every byte. On long strings without escapes, that mode stays constant until the closing quote. The [new loop](../../src/grammar.rt) stays in string mode until it reaches a control byte, quote, backslash, or the end of input. The outer loop handles the stopping byte, including malformed input and escape sequences. The [invariants](../../proofs/Invariants.antt) prove termination and the same Boolean result against the [unchanged grammar](../../specs/Json.antt). Decoding and field selection still rely on differential tests.

[Typed text validation](../../src/validation.rt) also skips some work. A valid UTF-8 string of *n* bytes has at least ⌈*n*/4⌉ and at most *n* Unicode scalar values. If those bounds settle a field's length check, the validator can accept or reject it immediately. Otherwise it counts the scalars. Tests compare these decisions with an unconditional count, including emoji, combining marks, empty strings and inclusive limits.

## In-process echo

Each run compares poc.7 with [e44efaf](https://github.com/relationalproof/akashi/commit/e44efaf). Both sides of each comparison use the same handler. These [requests](../codec.rt) include HTTP decoding, routing, JSON parsing, output escaping and byte-for-byte response checks. They exclude sockets and typed field validation. Each sample runs for at least 50 ms of thread CPU time on CPU 5. The two binaries alternate order over ten rounds.

The tables show separate medians for each build. The percentage is the median change within pairs, so it can differ from the ratio of the first two numbers. Other workloads ran on this host. Compare builds within each table. The two handler runs took place at different times.

### Full document

The [full handler](../echo.rt) builds a tree, then looks up the title. The 1 KiB ASCII title improved in all ten [pairs](full.json). Neither the short title nor the nested document showed a consistent gain.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 17 bytes, CPU ns | 224.87 | 223.66 | +1.2% | 4/10 |
| 460 bytes, CPU ns | 1,097.51 | 1,045.64 | -4.2% | 9/10 |
| 1036 bytes, CPU ns | 974.13 | 669.52 | -27.2% | 10/10 |
| 87 bytes, CPU ns | 407.67 | 422.51 | +2.6% | 4/10 |

### Single field

The [selective handler](../field.rt) calls `json_field("title")` on both revisions. This comparison measures changes to that API since poc.7. The [raw pairs](field.json) show lower median CPU time across the four inputs. The 87-byte request has a nested title and unrelated arrays around the requested field.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 17 bytes, CPU ns | 392.02 | 238.49 | -14.6% | 10/10 |
| 460 bytes, CPU ns | 2,096.24 | 1,619.32 | -10.9% | 8/10 |
| 1036 bytes, CPU ns | 1,773.10 | 1,136.56 | -24.9% | 9/10 |
| 87 bytes, CPU ns | 473.63 | 446.74 | -5.1% | 8/10 |

## Typed HTTP POST

The [profile](profile.json) uses one worker on CPU 5, 16 persistent connections, and a Go client on CPUs 8–13. Each trial starts a fresh process, checks responses, warms up for 300 ms, then measures one second of the [four validated POST cases](../posts.py). The [profiler](../profile.py) records server thread CPU time, runnable wait, throughput, and client latency. The three builds occupy each position four times across twelve rounds.

- **Baseline** is [poc.7](https://github.com/relationalproof/akashi/commit/ca43a35).
- **Bounds** is [7bb1e6f](https://github.com/relationalproof/akashi/commit/7bb1e6f) with only the length check changed.
- **Current** also has the [string loop](https://github.com/relationalproof/akashi/commit/08e9c9c).

Both sets of paired changes use poc.7 as the baseline.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| current CPU µs/request | 4.84 | 4.70 | -1.8% | 10/12 |
| current Requests/s | 88,995.00 | 84,220.00 | -2.1% | 5/12 |
| current p50 µs | 93.32 | 93.31 | +1.7% | 5/12 |
| current p99 µs | 2,095.97 | 2,306.95 | -5.8% | 7/12 |
| bounds CPU µs/request | 4.84 | 4.87 | +0.4% | 6/12 |
| bounds Requests/s | 88,995.00 | 83,121.50 | -2.5% | 4/12 |
| bounds p50 µs | 93.32 | 96.51 | +2.4% | 4/12 |
| bounds p99 µs | 2,095.97 | 2,232.89 | +2.2% | 5/12 |

The combined build used less server CPU per request in ten of twelve pairs. The bounds-only measurements were split six to six. Throughput improved in five pairs for the combined build. Its paired p99 change was −5.8%, but its separate median p99 was higher (2,306.95 vs. 2,095.97 µs). Seven pairs favored the new build. The one-minute load average ranged from 45.4 to 70.8, and server runnable wait ranged from 93 to 357 ms per trial. These results do not establish a consistent latency or throughput gain.

## Reproduce

Run from a clean checkout of `e44efaf` with the baseline revisions available locally and the sibling Rattle checkout in place.

```sh
make fragments ARGS="--codec --baseline ca43a35 --rounds 10 --out /tmp/full.json"
make fragments ARGS="--baseline-field --baseline ca43a35 --rounds 10 --out /tmp/field.json"
python3 -B bench/paired.py /tmp/full.json
python3 -B bench/paired.py /tmp/field.json
git worktree add --detach ../akashi-poc7 ca43a35
git worktree add --detach ../akashi-bounds 7bb1e6f
make -C ../akashi-poc7 build
make -C ../akashi-bounds build
make profile ARGS="--baseline ../akashi-poc7/bazel-bin/cli/akashi_cli --variant bounds=../akashi-bounds/bazel-bin/cli/akashi_cli --rounds 12 --out /tmp/profile.json"
python3 -B bench/paired.py /tmp/profile.json
git worktree remove ../akashi-poc7
git worktree remove ../akashi-bounds
```
