"""Build the 9 KiB read experiment and two counter-only servers in temporary packages."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target
from read_budget_build import widen

BUDGETS = {"stock": 8192, "wide": 9216}
STOCK = "bazel-bin/examples/rason/rason_server"


def commands(folder, counted=False):
    return {name: [str(folder / f"count-{name}") if counted else
                   STOCK if name == "stock" else str(folder / name), "json"] for name in BUDGETS}


def prepare(folder, name, counted):
    copy_cli(folder)
    target = rason_target(folder)
    if counted:
        subprocess.run(["git", "apply", "--directory", folder, "bench/windows/count.patch"], check=True)
    runtime = folder / "src/runtime.rt"
    source = runtime.read_text()
    if counted:
        if source.count("; 9]") != 2:
            raise ValueError("unexpected counter layout")
        source = source.replace("; 9]", "; 33]")
    if name != "stock":
        source = widen(source, BUDGETS[name])
    runtime.write_text(source)
    return folder / target


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="socket_batch_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        targets = {}
        for counted in (False, True):
            for name in BUDGETS:
                if name == "stock" and not counted:
                    continue
                key = "count-" + name if counted else name
                targets[key] = prepare(root / key.replace("-", "_"), name, counted)
        subprocess.run([BAZEL, "build", "//examples/rason:rason_server",
                        *(f"//{target}" for target in targets.values())], check=True)
        for name, target in targets.items():
            install(Path("bazel-bin") / str(target).replace(":", "/"), destination / name)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", required=True, type=Path)
    build(parser.parse_args().bin)
