"""A mutation counts only if the expected function fails its proof obligations."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BAZEL = os.environ.get("BAZEL", "../rattle/rattle/build/bazel")
ROUTER = [
    ("segments", "rest = tail;", "rest = value;"),
    ("earlier", "b.0 < a.0", "b.0 > a.0"),
    ("candidate", "path.split_at(group.0.len()).1", "path"),
    ("partition", "i >= prefix.len() || right(prefix, i, mask) == side", "right(prefix, i, mask) == side"),
    ("build", "Box::new(left), Box::new(right)", "Box::new(right), Box::new(left)"),
    ("search", "return search(high, path);", "return search(left, path);"),
    ("accepts", "!rest.is_empty() && segment(rest)", "segment(rest)"),
    ("lookup", "let start = if n < path.len() { n + 1 } else { n };", "let start = n;"),
    ("lookup", "if matches(path, prefix, kind) {", "if id != 3 && matches(path, prefix, kind) {"),
]

GRAMMAR = [
    ("unit", "x as u32 * 256", "x as u32 * 255"),
    ("scalar", "(first - 0xd800) * 1024", "(first - 0xd800) * 1023"),
    ("advance", "state == 3 && digit", "state == 2 && digit"),
    ("string_step", "if low { 5 }", "if low { 6 }"),
    ("step", "depth >= 64", "depth >= 63"),
    ("step", "stack[depth] = b']'", "stack[depth] = b'}'"),
    ("step", "return Some((last, 5))", "return Some((depth, 5))"),
    ("flush", "step(stack, depth, state, 0)", "step(stack, depth, state, 34)"),
    ("visit", "byte != 34 && byte != 92", "byte != 34 && byte != 91"),
    ("visit", "b < 32 || b == 34 || b == 92", "b < 32 || b == 34 || b == 91"),
    ("visit", "if mode == 99", "if mode == 98"),
]

PARSER = [
    ("method", "return Some(Method::Options);", "return Some(Method::Post);"),
    ("scan", "state == 4", "state == 3"),
    ("scan", "(None, state)", "(None, 0)"),
    ("request_line", "cut(target, b'?')", "cut(target, b'&')"),
    ("same_name", "lower(byte) != lower(*first)", "byte != lower(*first)"),
    ("headers", "end += 2;", "end += 1;"),
    ("apply", "host || value.is_empty()", "value.is_empty()"),
    ("apply", "decimal(trim(raw))", "decimal(raw)"),
    ("field", "!valid(name, true) || !valid(raw, false)", "!valid(name, true)"),
    ("decimal", "value * 10", "value * 9"),
    ("frame", "size > available - offset", "size >= available - offset"),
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
        for module, mutations in [("router", ROUTER), ("parser", PARSER), ("grammar", GRAMMAR)]:
            mutate(pkg / f"src/{module}.rt", mutations, build)


def mutate(source, mutations, build):
    original = source.read_text()
    for function, before, after in mutations:
        if original.count(before) != 1:
            raise ValueError(f"Missing mutation site: {before}")
        source.write_text(original.replace(before, after))
        result = subprocess.run(build, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        # The build case has an explicit AnTT proof, not an auto-generated goal.
        rejected = f"`{source.stem}-{function}` has goals" in result.stdout
        if function == "build":
            rejected = all(token in result.stdout for token in
                           ("proofs/Lib.antt", "`grind` found no proof", "run (router-Tree-make-Fork"))
        if not result.returncode or not rejected:
            raise RuntimeError(f"Unexpected verdict for {after}\n{result.stdout}")
        print(f"Rejected in {function}: {after}")
    source.write_text(original)


if __name__ == "__main__":
    main()
