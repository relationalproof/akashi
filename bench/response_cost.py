"""Isolate JSON object creation, custom header construction and HTTP output."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from batches import install
from fragments import ROOT, build, git
from posts import workload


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


def compile_cost(folder, revision):
    source = git("show", f"{revision}:src/http.rt") if revision else Path("src/http.rt").read_text()
    path = folder.parent / "output.rt"
    path.write_text(driver(source))
    return build(folder, revision, path)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--revision")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="output_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT)
        binary = compile_cost(folder / "cost", args.revision)
        install(binary, args.out)


if __name__ == "__main__":
    main()
