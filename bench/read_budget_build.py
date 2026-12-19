"""Build private and worker-borrowed input buffers at two read budgets."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target

BUILDS = ("private8", "private16", "borrowed8", "borrowed16")


def widen(source):
    # Only the socket loop changes. The HTTP decoder still scans at most
    # 8 KiB of headers and caps the complete request at 72 KiB.
    anchor = "const BATCH: usize = 64;"
    if source.count(anchor) != 1 or source.count("http::LIMIT") != 3:
        raise ValueError("unexpected read budget sites")
    return source.replace("http::LIMIT", "READ_BUDGET").replace(
        anchor, anchor + "\nconst READ_BUDGET: usize = 16384;")


def prepare(folder, name):
    copy_cli(folder)
    if name.startswith("borrowed"):
        subprocess.run(["git", "apply", "--directory", folder, "bench/transport/borrowed.patch"], check=True)
    if name.endswith("16"):
        runtime = folder / "src/runtime.rt"
        runtime.write_text(widen(runtime.read_text()))
    return ("cli:akashi_cli", rason_target(folder))


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="budget_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        targets = {name: prepare(root / name, name) for name in BUILDS[1:]}
        targets[BUILDS[0]] = ("cli:akashi_cli", "examples/rason:rason_server")
        paths = {name: Path() if name == BUILDS[0] else root / name for name in BUILDS}
        labels = [f"//{(paths[name] / target).as_posix()}" for name in BUILDS for target in targets[name]]
        subprocess.run([BAZEL, "build", *labels], check=True)
        for name in BUILDS:
            out = args.out / name
            out.mkdir(parents=True, exist_ok=True)
            for target in targets[name]:
                install(Path("bazel-bin") / paths[name] / target.replace(":", "/"), out / target.split(":")[1])


if __name__ == "__main__":
    main()
