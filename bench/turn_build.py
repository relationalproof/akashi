"""Build isolated HTTP callback budgets without changing Akashi's public worker."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import rason_target
from read_budget_build import widen

BUILDS = {"stock": (8192, 0), "wide": (9216, 0), "four": (9216, 4), "two": (9216, 2)}


def prepare(folder, name, instrument=None):
    size, budget = BUILDS[name]
    copy_cli(folder)
    if budget or instrument:
        subprocess.run(["git", "apply", "--directory", folder, "bench/turns/budget.patch"], check=True)
    runtime = folder / "src/runtime.rt"
    source = runtime.read_text()
    if size != 8192:
        source = widen(source, size)
    if budget or instrument:
        source = source.replace("const BUDGET: usize = 4;", f"const BUDGET: usize = {budget or 'usize::MAX'};")
    if instrument:
        source = instrument(source)
    runtime.write_text(source)
    return rason_target(folder)


def build(destination, instrument=None):
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="turns_", dir=ROOT) as temp:
        root = Path(temp).relative_to(ROOT)
        targets = {}
        for name, (_, budget) in BUILDS.items():
            folder = root / name
            if not instrument and name == "stock":
                targets[name] = Path("examples/rason:rason_server")
            else:
                targets[name] = folder / prepare(folder, name, instrument)
            if budget and not instrument:
                targets[name+"-cli"] = folder / "cli:akashi_cli"
        subprocess.run([BAZEL, "build", *(f"//{t}" for t in targets.values())], check=True)
        for key, target in targets.items():
            install(Path("bazel-bin") / str(target).replace(":", "/"), destination / key)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    build(parser.parse_args().bin)
