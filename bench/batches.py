"""Build isolated epoll event batch variants without editing the running server."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from fragments import BAZEL, ROOT

SIZES = (16, 128, 256)


def variant(source, size):
    batch = "const BATCH: usize = 64;"
    accept = "for _ in 0..BATCH {"
    if source.count(batch) != 1 or source.count(accept) != 1:
        raise ValueError("unexpected runtime batch settings")
    # The listener must still accept up to 64 connections per event.
    return source.replace(batch, f"const BATCH: usize = {size};").replace(accept, "for _ in 0..64 {")


def copy_cli(folder):
    folder.mkdir()
    shutil.copy("BUILD.bazel", folder)
    for tree in ("src", "proofs", "specs", "cli"):
        shutil.copytree(tree, folder / tree)
    cli = folder / "cli/BUILD.bazel"
    deps = cli.read_text()
    if deps.count('"//:akashi"') != 1:
        raise ValueError("unexpected CLI dependency")
    cli.write_text(deps.replace('"//:akashi"', f'"//{folder}:akashi"'))


def prepare(folder, size):
    copy_cli(folder)
    runtime = folder / "src/runtime.rt"
    runtime.write_text(variant(runtime.read_text(), size))


def install(binary, destination):
    # Bazel outputs are read-only. Replace the previous file only after a
    # complete copy, including when the old executable is still in use.
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / destination.name
        shutil.copy(binary, staged)
        staged.replace(destination)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="directory for the three candidate binaries")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="batch_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        builds = {size: root / f"events{size}" for size in SIZES}
        for size, folder in builds.items():
            prepare(folder, size)
        targets = [f"//{folder}/cli:akashi_cli" for folder in builds.values()]
        subprocess.run([BAZEL, "build", *targets], check=True)
        args.out.mkdir(parents=True, exist_ok=True)
        for size, folder in builds.items():
            install(Path("bazel-bin") / folder / "cli/akashi_cli", args.out / f"events{size}")


if __name__ == "__main__":
    main()
