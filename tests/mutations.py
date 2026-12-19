"""A mutation counts only if the expected function fails its proof obligations."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BAZEL = os.environ.get("BAZEL", "../rattle/rattle/build/bazel")
MUTATIONS = [
    ("accepts", "!rest.is_empty() && segment(rest)", "segment(rest)"),
    ("lookup", "let start = if n < path.len() { n + 1 } else { n };", "let start = n;"),
    ("lookup", "if matches(path, prefix, kind) {", "if id != 3 && matches(path, prefix, kind) {"),
]


def main():
    os.chdir(ROOT)
    with tempfile.TemporaryDirectory(prefix="mutation_", dir=ROOT) as scratch:
        pkg = Path(scratch)
        for folder in ("proofs", "specs", "src"):
            shutil.copytree(folder, pkg / folder)
        shutil.copy("BUILD.bazel", pkg)
        build = [BAZEL, "build", f"//{pkg.name}:akashi"]
        subprocess.run(build, check=True)
        source = pkg / "src/router.rt"
        original = source.read_text()
        for function, before, after in MUTATIONS:
            if original.count(before) != 1:
                raise ValueError(f"Missing mutation site: {before}")
            source.write_text(original.replace(before, after))
            result = subprocess.run(build, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if not result.returncode or f"`router-{function}` has goals" not in result.stdout:
                raise RuntimeError(f"Unexpected verdict for {after}\n{result.stdout}")
            print(f"Rejected in {function}: {after}")


if __name__ == "__main__":
    main()
