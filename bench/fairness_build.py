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
ADAPTIVE = ("adaptive", "priority")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--adaptive", action="store_true", help="replace the read cap with a ready-count threshold")
    args = parser.parse_args()
    candidates = ADAPTIVE if args.adaptive else CANDIDATES
    with tempfile.TemporaryDirectory(prefix="fair_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        builds = {"stock": Path(), **{name: root / name for name in candidates}}
        for name in candidates:
            folder = builds[name]
            copy_cli(folder)
            base = "priority" if name == "adaptive" else name
            apply = ["git", "apply", "--directory", folder]
            subprocess.run([*apply, f"bench/fairness/{base}.patch"], check=True)
            if name == "adaptive":
                subprocess.run([*apply, "bench/adaptive-scheduling/threshold.patch"], check=True)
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
