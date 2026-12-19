"""Build a disposable least-connections Rason server and socket test CLI."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="balance_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT) / "candidate"
        copy_cli(folder)
        subprocess.run(["git", "apply", "--directory", folder, "bench/balance/least.patch"], check=True)
        targets = ("cli:akashi_cli", rason_target(folder))
        subprocess.run([BAZEL, "build", *(f"//{folder}/{t}" for t in targets)], check=True)
        args.out.mkdir(parents=True, exist_ok=True)
        for target in targets:
            install(Path("bazel-bin") / folder / target.replace(":", "/"),
                    args.out / target.split(":")[1])


if __name__ == "__main__":
    main()
