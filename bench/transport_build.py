"""Build an experimental socket path for the Rason server and CLI in a disposable tree."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target


def build(patch, out):
    with tempfile.TemporaryDirectory(prefix="transport_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT) / "candidate"
        copy_cli(folder)
        subprocess.run(["git", "apply", "--directory", folder, patch], check=True)
        targets = ("cli:akashi_cli", rason_target(folder))
        subprocess.run([BAZEL, "build", *(f"//{folder}/{t}" for t in targets)], check=True)
        out.mkdir(parents=True, exist_ok=True)
        for target in targets:
            install(Path("bazel-bin") / folder / target.replace(":", "/"),
                    out / target.split(":")[1])


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--direct", action="store_true", help="call sendto directly with MSG_NOSIGNAL")
    options.add_argument("--borrowed", action="store_true", help="borrow worker buffers until a request or write stalls")
    args = parser.parse_args()
    patch = "borrowed" if args.borrowed else "shared"
    build("bench/writes/direct.patch" if args.direct else f"bench/transport/{patch}.patch", args.out)


if __name__ == "__main__":
    main()
