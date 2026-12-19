"""Compare the current decoder with the first preview using identical read boundaries."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile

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


def build(folder, baseline):
    # Keep the decoder private by compiling the driver in a disposable crate.
    folder.mkdir()
    trees = ["src", "specs", "proofs"]
    if baseline:
        paths = git("ls-tree", "-r", "--name-only", BASE, "--", *trees).splitlines()
    else:
        paths = [str(p) for tree in trees for p in Path(tree).rglob("*") if p.is_file()]
    for path in paths:
        dest = folder / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        content = subprocess.check_output(["git", "show", f"{BASE}:{path}"]) if baseline else Path(path).read_bytes()
        dest.write_bytes(content)
    (folder / "BUILD.bazel").write_text(
        'load("@rattle//bazel:rules.bzl", "rattle_binary")\n'
        'rattle_binary(name = "akashi", const_eval = True, o3 = True, deps = ["@rattle//library/std"])\n'
    )
    main = folder / "src/main.rt"
    (folder / "src/lib.rt").rename(main)
    with main.open("a") as src:
        src.write(ADAPTER if baseline else "\nuse http::Decoder;\n")
        src.write(Path("bench/fragments.rt").read_text())
    subprocess.run([BAZEL, "build", f"//{folder}:akashi"], check=True)
    return Path("bazel-bin") / folder / "akashi"


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--out", type=Path, default=Path("bench/fragments.json"))
    args = parser.parse_args()
    if args.rounds < 2 or args.rounds % 2:
        parser.error("use an even number of rounds to balance the order")
    results = {}
    with tempfile.TemporaryDirectory(prefix="fragment_", dir=".") as temp:
        commands = [(key, build(Path(temp).relative_to(ROOT) / key, key == "preview")) for key in ("preview", "current")]
        for i in range(args.rounds):
            for key, exe in commands:
                output = subprocess.check_output(["taskset", "-c", args.cpu, exe], text=True, timeout=30)
                for line in output.splitlines():
                    head, body, step, elapsed, count = map(int, line.split())
                    case = results.setdefault((head, body, step), {"preview": [], "current": []})
                    case[key].append(dict(elapsed_ns=elapsed, requests=count))
            commands.reverse()
    if len(results) != 3:
        raise ValueError("expected three matching input shapes")
    rows = []
    for (head, body, step), trials in results.items():
        medians = {}
        for key, samples in trials.items():
            if len(samples) != args.rounds:
                raise ValueError("incomplete trials")
            medians[key] = statistics.median(s["elapsed_ns"] / s["requests"] for s in samples)
        print(head, body, step, medians)
        rows.append(dict(head_bytes=head, body_bytes=body, step=step, median_ns=medians, trials=trials))
    dirty = bool(git("status", "--porcelain", "--", "src", "proofs", "specs"))
    report = dict(preview=BASE, current=git("rev-parse", "HEAD"), modified=dirty,
                  cpu=args.cpu, rounds=args.rounds, results=rows)
    args.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
