"""Build two scheduling experiments in disposable copies of the runtime."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target

CANDIDATES = ("cap", "priority")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fair_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        builds = {"stock": Path(), **{name: root / name for name in CANDIDATES}}
        for name in CANDIDATES:
            folder = builds[name]
            copy_cli(folder)
            subprocess.run(["git", "apply", "--directory", folder, f"bench/fairness/{name}.patch"], check=True)
            rason_target(folder)
        targets = ("examples/rason:rason_server", "cli:akashi_cli")
        subprocess.run([BAZEL, "build", *(f"//{path / t}" for path in builds.values() for t in targets)], check=True)
        for name, path in builds.items():
            out = args.out / name
            out.mkdir(parents=True, exist_ok=True)
            for target in targets:
                install(Path("bazel-bin") / path / target.replace(":", "/"), out / target.split(":")[1])


if __name__ == "__main__":
    main()
