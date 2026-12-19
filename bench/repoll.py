"""Build disposable Akashi binaries with bounded nonblocking epoll rechecks."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target


def variant(source, attempts):
    loop = "    while !stop.load(Ordering::Relaxed) {"
    wait = "        let count = linux::epoll_wait(ep, &mut events, BATCH as u32, 1000);"
    if source.count(loop) != 1 or source.count(wait) != 1 or not 1 <= attempts <= 64:
        raise ValueError("expected a single blocking worker loop and 1 to 64 attempts")
    # Never interpret empty checks as full idle cycles. Fall back to the
    # normal blocking wait and preserve the original EINTR and error paths.
    return source.replace(loop, "    let mut recheck = false;\n" + loop).replace(wait, f"""        let mut count = 0;
        if recheck {{
            for _ in 0..{attempts} {{
                count = linux::epoll_wait(ep, &mut events, BATCH as u32, 0);
                if count != 0 {{ break; }}
            }}
        }}
        if count == 0 {{
            count = linux::epoll_wait(ep, &mut events, BATCH as u32, 1000);
        }}
        recheck = count > 0;""")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempts", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="repoll_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT) / "candidate"
        copy_cli(folder)
        runtime = folder / "src/runtime.rt"
        runtime.write_text(variant(runtime.read_text(), args.attempts))
        targets = ("cli:akashi_cli", rason_target(folder))
        subprocess.run([BAZEL, "build", *(f"//{folder}/{t}" for t in targets)], check=True)
        args.out.mkdir(parents=True, exist_ok=True)
        for target in targets:
            install(Path("bazel-bin") / folder / target.replace(":", "/"),
                    args.out / target.split(":")[1])


if __name__ == "__main__":
    main()
