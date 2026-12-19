"""Compare the current decoder with a Git baseline using identical read boundaries."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile

import typed

ECHO_SIZES = [17, 460, 1036, 87]
ROOT = Path(__file__).resolve().parents[1]
BASE = "f938a456f4c6dc773692a81efbc82401f43cb985"  # v0.1.0-poc.1
BAZEL = os.environ.get("BAZEL", "../rattle/rattle/build/bazel")
# The original decoder had no connection state.
ADAPTER = """
struct Decoder;
impl Decoder {
    fn new() -> Self { Decoder }
    fn consume(&mut self, service: &Service, bytes: &[u8], out: &mut Vec<u8>)
        -> std::io::Result<(usize, bool)>
    {
        http::consume(service, bytes, out)
    }
}
"""


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def build(folder, baseline, driver, *, meter=Path("bench/measure.rt"), field=False,
          codegen="o3", extra_dep=None, patch=None):
    # Keep the decoder private by compiling the driver in a disposable crate.
    folder.mkdir()
    trees = ["src", "specs", "proofs"]
    if baseline:
        paths = git("ls-tree", "-r", "--name-only", baseline, "--", *trees).splitlines()
    else:
        paths = [str(p) for tree in trees for p in Path(tree).rglob("*") if p.is_file()]
    for path in paths:
        dest = folder / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        content = subprocess.check_output(["git", "show", f"{baseline}:{path}"]) if baseline else Path(path).read_bytes()
        dest.write_bytes(content)
    if patch:
        subprocess.run(["git", "apply", "--directory", folder, patch], check=True)
    deps = ["@rattle//library/std"]
    if extra_dep:
        deps.append(extra_dep)
    (folder / "BUILD.bazel").write_text(
        'load("@rattle//bazel:rules.bzl", "rattle_binary")\n'
        f'rattle_binary(name = "akashi", const_eval = True, {codegen} = True, deps = {json.dumps(deps)})\n'
    )
    main = folder / "src/main.rt"
    (folder / "src/lib.rt").rename(main)
    with main.open("a") as src:
        src.write(ADAPTER if baseline == BASE else "\nuse http::Decoder;\n")
        src.write(meter.read_text())
        if driver and driver.name == "codec.rt":
            src.write(Path("bench/field.rt" if field else "bench/echo.rt").read_text())
        src.write(driver.read_text() if driver else typed.driver())
    subprocess.run([BAZEL, "build", f"//{folder}:akashi"], check=True)
    return Path("bazel-bin") / folder / "akashi"


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--typed", action="store_true", help="measure the four validated POST cases")
    parser.add_argument("--codec", action="store_true", help="measure JSON echo with complete requests")
    parser.add_argument("--field", action="store_true", help="compare JSON field lookup with full decoding at HEAD")
    parser.add_argument("--baseline-field", action="store_true", help="use json_field on both sides of a revision comparison")
    parser.add_argument("--baseline", help="local Git revision with a compatible decoder")
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.typed and (args.codec or args.field or args.baseline_field):
        parser.error("--typed selects its own POST handler")
    if args.baseline_field:
        if not args.baseline:
            parser.error("--baseline-field needs a baseline revision with json_field")
        args.field = True
    if args.field:
        args.codec = True
        args.baseline = args.baseline or "HEAD"
        args.out = args.out or Path("bench/field.json")
    workload = "typed" if args.typed else "codec" if args.codec else "fragments"
    driver = None if args.typed else Path(f"bench/{workload}.rt")
    if args.typed and args.baseline is None:
        args.baseline = "089f440"
    if args.baseline is None:
        args.baseline = "59838364a217672e89fbbc8e367f9041626def8a" if args.codec else BASE
    if args.out is None:
        args.out = Path(f"bench/{workload}.json")
    if args.rounds < 2 or args.rounds % 2:
        parser.error("use an even number of rounds to balance the order")
    baseline = git("rev-parse", "--verify", "--end-of-options", args.baseline + "^{commit}")
    label = "preview" if baseline == BASE else "baseline"
    results = {}
    with tempfile.TemporaryDirectory(prefix="fragment_", dir=".") as temp:
        folder = Path(temp).relative_to(ROOT)
        commands = [
            (label, build(folder / label, baseline, driver, field=args.baseline_field)),
            ("current", build(folder / "current", None, driver, field=args.field)),
        ]
        for i in range(args.rounds):
            for key, exe in commands:
                output = subprocess.check_output(["taskset", "-c", args.cpu, exe], text=True, timeout=30)
                for line in output.splitlines():
                    head, body, step, elapsed, cpu, count = map(int, line.split())
                    case = results.setdefault((head, body, step), {label: [], "current": []})
                    case[key].append(dict(elapsed_ns=elapsed, cpu_ns=cpu, requests=count))
            commands.reverse()
    if args.codec or args.typed:
        if [body for _, body, _ in results] != (typed.sizes() if args.typed else ECHO_SIZES):
            raise ValueError("unexpected JSON echo cases")
    elif len(results) != 3:
        raise ValueError("expected three matching input shapes")
    rows = []
    for (head, body, step), trials in results.items():
        medians = {}
        cpu_medians = {}
        for key, samples in trials.items():
            if len(samples) != args.rounds:
                raise ValueError("incomplete trials")
            medians[key] = statistics.median(s["elapsed_ns"] / s["requests"] for s in samples)
            cpu_medians[key] = statistics.median(s["cpu_ns"] / s["requests"] for s in samples)
        print(head, body, step, medians, cpu_medians)
        rows.append(dict(head_bytes=head, body_bytes=body, step=step, median_ns=medians, median_cpu_ns=cpu_medians, trials=trials))
    dirty = bool(git("status", "--porcelain", "--", "src", "proofs", "specs"))
    report = dict(workload=workload, field=args.field, baseline_field=args.baseline_field,
                  current=git("rev-parse", "HEAD"), modified=dirty,
                  cpu=args.cpu, rounds=args.rounds, results=rows)
    report[label] = baseline
    args.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
