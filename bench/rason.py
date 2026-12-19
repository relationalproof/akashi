"""Compare the typed CLI route with optional Rason adapters in a disposable crate."""
import argparse
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
import subprocess
import tempfile

from allocations import parse as parse_heap
from fragments import ROOT, build, git
from paired import compare
from posts import workload
import typed

MODES = ("typed", "direct", "guarded")


def cases():
    rows = workload()
    extra = json.dumps(dict(title="First post", metadata=[dict(id=n, active=True) for n in range(32)]))
    return [*rows, dict(rows[0], JSON=extra)]


def driver():
    source = typed.driver(cases())
    source = source.replace("let service = api.compile();", """let service = api.compile();
    check_modes(&service, std::env::args().nth(1).unwrap() == "direct");""")
    route = next(line for line in source.splitlines() if "api.group(" in line)
    register = '''    match std::env::args().nth(1).unwrap().as_str() {
        "typed" => { %s }
        "direct" => api.group("/v1", |v| v.post("/users/:id/posts/:post_id", direct)),
        "guarded" => api.group("/v1", |v| v.post("/users/:id/posts/:post_id", guarded)),
        _ => panic!("unknown decoder"),
    }''' % route.strip()
    return Path("bench/rason.rt").read_text() + "\n" + source.replace(route, register)


def snapshot(checkout, revision, dest):
    # Keep both probes reproducible even if the working tree changes mid-build.
    repo = ["git", "-C", str(checkout)]
    files = subprocess.check_output([*repo, "ls-tree", "-rz", "--name-only", revision,
                                     "--", "src", "proofs", "specs"])
    for name in files.decode().split("\0")[:-1]:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(subprocess.check_output([*repo, "show", f"{revision}:{name}"]))


def compile_probe(root, checkout, revision, heap=False):
    lib = root / "rason"
    lib.mkdir()
    snapshot(checkout, revision, lib)
    (lib / "BUILD.bazel").write_text(
        'load("@rattle//bazel:rules.bzl", "rattle_library")\n'
        'rattle_library(name = "rason", visibility = ["//visibility:public"], deps = ["@rattle//library/std"])\n')
    main = root / "driver.rt"
    main.write_text(driver())
    meter = Path("bench/allocations.rt" if heap else "bench/measure.rt")
    return build(root / "driver", None, main, meter=meter, codegen="baseline" if heap else "o3",
                 extra_dep=f"//{lib}:rason")


def schedule(rounds):
    orders = list(permutations(MODES))
    if rounds <= 0 or rounds % len(orders):
        raise ValueError("use a positive multiple of six rounds")
    for i in range(rounds):
        for mode in orders[i % len(orders)]:
            yield i + 1, mode


def parse(output):
    samples = []
    for line in output.splitlines():
        head, body, step, elapsed, cpu, count = map(int, line.split())
        samples.append(dict(head=head, body=body, step=step, elapsed_ns=elapsed, cpu_ns=cpu, count=count))
    return samples


def validate(data):
    expected = list(schedule(data["rounds"]))
    if [(r["round"], r["mode"]) for r in data["trials"]] != expected:
        raise ValueError("invalid decoder rotation")
    bodies = [len(c["JSON"].encode()) for c in cases()]
    for trial in data["trials"]:
        if [s["body"] for s in trial["samples"]] != bodies:
            raise ValueError("incomplete decoder workload")
        for sample in trial["samples"]:
            if sample["head"] < 1 or sample["step"] != sample["head"] + sample["body"]:
                raise ValueError("expected a complete request")
            if sample["count"] < 1 or sample["cpu_ns"] < 50_000_000 or sample["elapsed_ns"] < 1:
                raise ValueError("invalid decoder timing")


def render_heap(data):
    if data["codegen"] != "baseline" or set(data["heap"]) != set(MODES):
        raise ValueError("missing or incompatible heap probe")
    lines = ["| Adapter | Body bytes | Allocations | Resizes | Requested bytes |",
             "|---|---:|---:|---:|---:|"]
    for mode in MODES:
        samples = data["heap"][mode]
        if [s["body_bytes"] for s in samples] != [len(c["JSON"].encode()) for c in cases()]:
            raise ValueError("unexpected allocation workload")
        for row in samples:
            sizes = row["allocations"] + row["resizes"]
            if not sizes or min(sizes) <= 0 or sum(sizes) != row["requested_bytes"]:
                raise ValueError("invalid allocation totals")
            lines.append(f'| {mode} | {row["body_bytes"]:,} | {len(row["allocations"])} '
                         f'| {len(row["resizes"])} | {row["requested_bytes"]:,} |')
    return "\n".join(lines)


def render(data):
    if "heap" in data:
        return render_heap(data)
    validate(data)
    lines = ["| Adapter and input | Akashi ns | Adapter ns | Median paired change | Faster pairs |",
             "|---|---:|---:|---:|---:|"]
    for mode in MODES[1:]:
        for idx, case in enumerate(cases()):
            def timings(name):
                rows = [t["samples"][idx] for t in data["trials"] if t["mode"] == name]
                return [row["cpu_ns"] / row["count"] for row in rows]
            label = f'{mode}, {len(case["JSON"].encode()):,} bytes'
            lines.append(compare(label, timings("typed"), timings(mode), data["rounds"]))
    return "\n".join(lines)


def measure(exe, cpu, rounds, revision):
    data = dict(akashi=git("rev-parse", "HEAD"), rason=revision, cpu=cpu, rounds=rounds,
                sha256=sha256(exe.read_bytes()).hexdigest(), trials=[])
    for num, mode in schedule(rounds):
        output = subprocess.check_output(["taskset", "-c", cpu, exe, mode], timeout=60, text=True)
        data["trials"].append(dict(round=num, mode=mode, samples=parse(output)))
        print(num, mode, flush=True)
    return data


def heap_probe(exe, revision):
    samples = {}
    for mode in MODES:
        command = ["gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
                   "-x", "bench/allocations.gdb", "--args", str(exe), mode]
        raw = subprocess.check_output(command, text=True, timeout=60)
        samples[mode] = parse_heap(raw, [len(c["JSON"].encode()) for c in cases()])
    return dict(akashi=git("rev-parse", "HEAD"), rason=revision, codegen="baseline",
                sha256=sha256(exe.read_bytes()).hexdigest(), heap=samples)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path)
    parser.add_argument("--revision", default="HEAD", help="Rason commit to benchmark (default HEAD)")
    parser.add_argument("--heap", action="store_true")
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.report:
        print(render(json.loads(args.report.read_text())))
        return
    if not args.checkout or not args.out:
        parser.error("specify --checkout and --out or use --report")
    list(schedule(args.rounds))
    checkout = args.checkout.resolve()
    revision = git("-C", str(checkout), "rev-parse", "--verify", "--end-of-options",
                   args.revision + "^{commit}")
    if git("status", "--porcelain", "--", "src", "specs", "proofs", "cli/src"):
        parser.error(f"uncommitted sources in {ROOT}")
    with tempfile.TemporaryDirectory(prefix="probe_", dir=ROOT) as temp:
        exe = compile_probe(Path(temp).relative_to(ROOT), checkout, revision, args.heap)
        data = heap_probe(exe, revision) if args.heap else measure(exe, args.cpu, args.rounds, revision)
    print(render(data))
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
