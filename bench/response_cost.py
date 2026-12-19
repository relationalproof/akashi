"""Isolate JSON object creation, custom header construction and HTTP output."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from batches import install
from fragments import ROOT, build, git
from paired import rotation
from posts import executables, workload

VARIANTS = ("original", "length", "punctuation", "current")
STAGES = ("json", "header", "wire", "combined")
ROUNDS = 8


def driver(source):
    # Borrow prepared responses for the wire-only loop. Leave the body,
    # header and status encoding code unchanged in the disposable crate.
    start = source.index("fn write_response(")
    writer = source[start:source.index("#[test]", start)].replace("response: Response,", "response: &Response,")
    lines = ["use std::io::{self, Write};", writer, Path("bench/response_cost.rt").read_text(),
             "fn main() {", "    costs(&["]
    for case in workload():
        status = case["Status"]
        line = "201 Created\r\nX-Route: user-post" if status == 201 else "400 Bad Request"
        body = case["Body"].encode()
        expected = (f"HTTP/1.1 {line}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n").encode() + body
        fields = ", ".join(f'("{k}", {json.dumps(v, ensure_ascii=False)})'
                           for k, v in json.loads(case["Body"]).items())
        lines.append(f"        ({status}, &[{fields}], &{list(expected)}),")
    return "\n".join([*lines, "    ]);", "}"])


def compile_cost(folder, revision, punctuation):
    source = git("show", f"{revision}:src/http.rt") if revision else Path("src/http.rt").read_text()
    path = folder.parent / "output.rt"
    path.write_text(driver(source))
    patch = "bench/response/punctuation.patch" if punctuation else None
    return build(folder, revision, path, patch=patch)


def schedule():
    for i, order in enumerate(rotation(VARIANTS) * (ROUNDS // len(VARIANTS)), 1):
        for name in order:
            yield i, name


def compare(folder, cpu):
    commands = {name: [str((folder/name).resolve())] for name in VARIANTS}
    data = dict(cpu=cpu, sha256=executables(commands), trials=[])
    for number, name in schedule():
        lines = subprocess.check_output(["taskset", "-c", cpu, *commands[name]], text=True, timeout=20)
        row = dict(round=number, app=name)
        for line in lines.splitlines():
            stage, elapsed, count = line.split()
            row[stage] = dict(cpu_ns=int(elapsed), count=int(count))
        if list(row)[2:] != list(STAGES):
            raise ValueError("unexpected response measurements")
        data["trials"].append(row)
        print(number, name, row["combined"], flush=True)
    if data["sha256"] != executables(commands):
        raise ValueError("response executable changed")
    return data


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--revision")
    parser.add_argument("--punctuation", action="store_true", help="apply the JSON delimiter experiment")
    parser.add_argument("--compare", type=Path, help="measure all four executables in this folder")
    parser.add_argument("--cpu", default="14")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.compare:
        if args.revision or args.punctuation:
            parser.error("--compare requires prebuilt executables")
        args.out.write_text(json.dumps(compare(args.compare, args.cpu), indent=2) + "\n")
        return
    with tempfile.TemporaryDirectory(prefix="output_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT)
        binary = compile_cost(folder / "cost", args.revision, args.punctuation)
        install(binary, args.out)


if __name__ == "__main__":
    main()
