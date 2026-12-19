# JSON stack storage and single-field lookup

Use `body_json()` for several fields. For a handler that only reads a top-level title, `json_field("title")` can avoid building unrelated arrays and objects. On the nested input below it reduced heap allocations from six to one and used less CPU in eight of ten pairs. On the 1 KiB title alone, it used **more** CPU in seven of ten pairs.

Both paths validate the entire JSON document. The selector checks UTF-8 even in skipped strings and returns the first matching decoded key. The typed POST endpoint still uses the full decoder and rejects duplicate declared fields.

## Heap requests per echo

| Request body | poc.6 full | Fixed stack, full | Fixed stack, field | Full bytes requested with fixed stack | Field bytes requested |
|---|---:|---:|---:|---:|---:|
| 17 bytes, short title | 3 | 2 | 1 | 242 | 18 |
| 460 bytes, escaped Unicode | 4 | 3 | 2 | 1,863 | 1,639 |
| 1,036 bytes, ASCII | 3 | 2 | 1 | 1,261 | 1,037 |
| 87 bytes, nested siblings | — | 6 | 1 | 946 | 18 |

The first three numeric columns count allocation calls. The escaped case also has a resize to 794 bytes in every build. Byte totals sum the requested allocation and resize sizes. Peak memory can differ. The [probe](../allocations.rt) warms the reusable HTTP output buffer, checks a known allocation, resize and free, then requires three identical traces per input with balanced allocations and frees. The [GDB script](../allocations.gdb) targets the Linux x86-64 Rattle heap.

The [stack traces](heap.json) show the 8-byte initial allocation for the delimiter vector disappearing. The [field traces](field-heap.json) show the selector also avoids the 224-byte outer object allocation. In the nested case the selector skips the entire metadata object, including a different title and a tags array, and the items array after the requested title. The remaining 18 bytes hold the encoded response body.

## Fixed stack compared with poc.6

[1c21e2d](https://github.com/relationalproof/akashi/commit/1c21e2d) replaces the dynamic delimiter stack in [b4f6326](https://github.com/relationalproof/akashi/commit/b4f6326) with a 64-byte array. The [proof](../../proofs/Invariants.antt) relates its active prefix to the unchanged [list grammar](../../specs/Json.antt). Both versions build the full JSON tree.

The first three rows measure [in-process echo](codec.json). The remaining rows measure [typed HTTP POST](profile.json) on 16 loopback connections with one worker, 300 ms of warmup and one second of measurement per trial. Throughput and p99 both got worse in seven pairs. This run provides no evidence of an overall HTTP speedup.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 17 bytes, CPU ns | 386.39 | 392.56 | +0.9% | 3/10 |
| 460 bytes, CPU ns | 2,150.70 | 2,194.80 | +0.3% | 5/10 |
| 1036 bytes, CPU ns | 1,767.13 | 1,430.88 | -18.2% | 9/10 |
| CPU µs/request | 4.56 | 4.53 | +0.2% | 5/10 |
| Requests/s | 104,288.00 | 102,889.00 | -2.1% | 3/10 |
| p50 µs | 97.32 | 98.45 | +2.2% | 2/10 |
| p99 µs | 1,503.52 | 1,513.14 | +7.4% | 3/10 |

## Selecting one field

Both binaries in the [final run](field-codec.json) use [91f2148](https://github.com/relationalproof/akashi/commit/91f2148). The [baseline handler](../echo.rt) builds the tree and looks up the title. The [other handler](../field.rt) builds only that value. Both produce the same response for each input. This comparison excludes sockets and typed validation.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 17 bytes, CPU ns | 324.61 | 318.88 | +0.4% | 5/10 |
| 460 bytes, CPU ns | 1,643.74 | 1,685.19 | +7.5% | 2/10 |
| 1036 bytes, CPU ns | 1,331.61 | 1,551.13 | +27.2% | 3/10 |
| 87 bytes, CPU ns | 788.83 | 494.67 | -28.9% | 8/10 |

An [earlier run](field-precheck.json) at [b15c7c8](https://github.com/relationalproof/akashi/commit/b15c7c8) validated the entire input as UTF-8 before scanning. It had the [same heap counts](field-precheck-heap.json) for the three single-title inputs. Checking skipped strings individually removed redundant work on selected strings, but the two runs do not establish a CPU improvement from that change.

| Metric | Baseline | Current | Median paired change | Improved pairs |
|---|---:|---:|---:|---:|
| 17 bytes, CPU ns | 268.38 | 267.88 | -7.1% | 7/10 |
| 460 bytes, CPU ns | 1,459.16 | 1,696.77 | +11.7% | 2/10 |
| 1036 bytes, CPU ns | 1,276.79 | 1,595.59 | +22.3% | 3/10 |

## Reading and reproducing the results

Each table shows medians by build and the median of the ten within-round percentage changes. These statistics can differ. The binaries alternate order on CPU 5 on a shared host. Compare within a run. The [in-process timer](../measure.rt) measures at least 50 ms of thread CPU time per sample, including HTTP parsing, dispatch, JSON decoding, response formatting and a byte-for-byte response check. The heap probe runs separately.

For the field comparison, run these commands from a clean checkout of `91f2148`. By default `--field` builds the full handler from HEAD and the selective handler from the working tree.

```sh
make allocations ARGS="--field --out /tmp/field-heap.json"
make fragments ARGS="--field --rounds 10 --out /tmp/field-codec.json"
python3 -B bench/paired.py /tmp/field-codec.json
```

Use `b15c7c8` for the earlier three-case comparison. For the original stack comparison, run from `1c21e2d` with the same sibling Rattle checkout for both trees.

```sh
make allocations ARGS="--baseline b4f6326 --out /tmp/heap.json"
make fragments ARGS="--codec --baseline b4f6326 --rounds 10 --out /tmp/codec.json"
git worktree add --detach ../akashi-poc6 b4f6326
make -C ../akashi-poc6 build
make profile ARGS="--baseline ../akashi-poc6/bazel-bin/cli/akashi_cli --rounds 10 --out /tmp/profile.json"
python3 -B bench/paired.py /tmp/codec.json /tmp/profile.json
git worktree remove ../akashi-poc6
```
