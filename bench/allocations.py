"""Count heap calls on complete JSON echo requests without a timing probe."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

import typed
from fragments import ECHO_SIZES, ROOT, build, git


def parse(text, sizes=ECHO_SIZES, *, allow_empty=False):
    cases = []
    samples = []
    active = None
    for line in text.splitlines():
        if line.startswith("METER "):
            _, operation, value = line.split()
            value = int(value)
            if operation == "marker":
                if value == 1 and active is None:
                    active = []
                elif value == 0 and active is not None:
                    samples.append(active)
                    active = None
                else:
                    raise ValueError("unmatched allocation markers")
            elif active is None or operation not in ("alloc", "resize", "free"):
                raise ValueError(line)
            else:
                active.append((operation, value))
        elif line[:1].isdigit() and len(line.split()) == 6 and all(v.isdigit() for v in line.split()):
            head, body, size, initial, grown, repeats = map(int, line.split())
            if (initial, grown, repeats) != (37, 101, 3):
                raise ValueError("unexpected allocation probe")
            if head + body != size or len(samples) != 4 or active is not None:
                raise ValueError("expected calibration and three complete requests")
            if samples[0] != [("alloc", 37), ("resize", 101), ("free", 101)]:
                raise ValueError(("allocator calibration failed", samples[0]))
            sample = samples[1]
            if sample != samples[2] or sample != samples[3]:
                raise ValueError("inconsistent heap events")
            allocated = [size for op, size in sample if op == "alloc"]
            resized = [size for op, size in sample if op == "resize"]
            if (not allocated and (not allow_empty or sample)) or len(allocated) != sum(op == "free" for op, _ in sample):
                raise ValueError(("unbalanced heap events", sample))
            cases.append(dict(body_bytes=body, allocations=allocated, resizes=resized,
                              requested_bytes=sum(allocated) + sum(resized)))
            samples = []
    if active is not None or samples or [r["body_bytes"] for r in cases] != sizes:
        raise ValueError("incomplete JSON cases")
    return cases


def measure(folder, baseline, field=False, post=False, codegen="o3"):
    exe = build(folder, baseline, None if post else Path("bench/codec.rt"),
                meter=Path("bench/allocations.rt"), field=field, codegen=codegen)
    command = ["gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
               "-x", "bench/allocations.gdb", exe]
    return parse(subprocess.check_output(command, text=True, timeout=30), typed.sizes() if post else ECHO_SIZES)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline")
    parser.add_argument("--typed", action="store_true", help="measure the four validated POST cases")
    parser.add_argument("--field", action="store_true", help="compare JSON field lookup with full decoding at HEAD")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.typed and args.field:
        parser.error("--typed selects its own POST handler")
    if args.typed and args.baseline is None:
        args.baseline = "089f440"
    if args.baseline is None:
        args.baseline = "HEAD" if args.field else "f2d39c3"
    baseline = git("rev-parse", "--verify", "--end-of-options", args.baseline + "^{commit}")
    # O3 inlines header string deallocations when dropping a vector.
    # Keep the GDB entry points visible for both typed builds.
    codegen = "baseline" if args.typed else "o3"
    with tempfile.TemporaryDirectory(prefix="fragment_", dir=".") as temp:
        folder = Path(temp).relative_to(ROOT)
        results = {name: measure(folder / name, revision, field=args.field and name == "current", post=args.typed,
                                 codegen=codegen)
                   for name, revision in (("baseline", baseline), ("current", None))}
    report = dict(baseline=baseline, typed=args.typed, field=args.field, codegen=codegen,
                  current=git("rev-parse", "HEAD"),
                  modified=bool(git("status", "--porcelain", "--", "src", "proofs", "specs")),
                  results=results)
    output = json.dumps(report, indent=2)
    print(output)
    if args.out:
        args.out.write_text(output + "\n")


if __name__ == "__main__":
    main()
