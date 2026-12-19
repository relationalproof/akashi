"""Build disposable Rason servers with epoll, read, dispatch and write timestamps."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import instrument, rason_target

BUILDS = ("default", "shared", "borrowed")
SEND = ("stream", "direct")


def prepare(folder, name):
    copy_cli(folder)
    if name in BUILDS[1:]:
        subprocess.run(["git", "apply", "--directory", folder, f"bench/transport/{name}.patch"], check=True)
    runtime = folder / "src/runtime.rt"
    runtime.write_text(instrument(runtime.read_text(), paced=True, send=name if name in SEND else None))
    return rason_target(folder)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--writes", action="store_true", help="bracket TcpStream.write and direct sendto")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="timeline_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        targets = {name: prepare(root / name, name) for name in (SEND if args.writes else BUILDS)}
        subprocess.run([BAZEL, "build", *(f"//{root}/{k}/{v}" for k, v in targets.items())], check=True)
        args.out.mkdir(parents=True, exist_ok=True)
        for name, target in targets.items():
            install(Path("bazel-bin") / root / name / target.replace(":", "/"), args.out / name)


if __name__ == "__main__":
    main()
