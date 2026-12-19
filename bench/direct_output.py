"""Measure warmed Rason requests with the same adapter and handler as the socket server."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from allocations import parse
from batches import install
from fragments import ROOT, build, git
from posts import executables
import typed

BASE = "a64c6cfd1d655ec87f5f2b5b8648575c19b5c0ff"


def driver(revision):
    def read(path):
        return git("show", f"{revision}:{path}") if revision else Path(path).read_text()

    adapter = read("adapters/rason/src/lib.rt")
    adapter = adapter[adapter.index("use akashi::"):adapter.index("#[cfg(test)]")].replace("use akashi::", "use crate::")
    example = read("examples/rason/src/main.rt")
    handler = example[example.index("use akashi_rason::"):example.index("fn main()")]
    route = next(line for line in example.splitlines() if "app.group(" in line)
    cases = typed.driver()
    return ("mod akashi_rason {\n" + adapter + "}\n" + handler
            + "fn main() {\n    let mut app = App::new();\n" + route
            + "\n    let service = app.compile();\n" + cases[cases.index("    let input:"):])


def timed(commands, cpu):
    samples = []
    for number in range(1, 7):
        for name in (("owned", "direct") if number % 2 else ("direct", "owned")):
            output = subprocess.check_output(["taskset", "-c", cpu, *commands[name]], text=True, timeout=60)
            cases = []
            for line in output.splitlines():
                head, body, total, elapsed, used, count = map(int, line.split())
                if head + body != total or count < 1 or used < 50_000_000:
                    raise ValueError("invalid timing sample")
                cases.append(dict(body_bytes=body, elapsed_ns=elapsed, cpu_ns=used, requests=count))
            if [r["body_bytes"] for r in cases] != typed.sizes():
                raise ValueError("unexpected POST cases")
            samples.append(dict(round=number, app=name, cases=cases))
            print(number, name, [round(r["cpu_ns"]/r["requests"]) for r in cases], flush=True)
    return samples


def after_send(text):
    # Keep the calibration intervals out of the response-only counts.
    intervals = text.split("METER marker 1\n")[1:]
    if len(intervals) != 4 * len(typed.sizes()):
        raise ValueError("missing measured intervals")
    response = []
    for i, interval in enumerate(intervals):
        sample, end, _ = interval.partition("METER marker 0\n")
        if not end or sample.count("BEGIN JSON SEND\n") != int(i % 4 != 0):
            raise ValueError("unexpected JSON send boundary")
        if i % 4:
            tail = sample.split("BEGIN JSON SEND\n")[1]
            response.append(dict(allocations=tail.count("METER alloc "), resizes=tail.count("METER resize ")))
    return response


def trace(binary, direct):
    script = Path("bench/allocations.gdb").read_text()
    if direct:
        marker = "set $active = 0\n"
        script = script.replace(marker, marker + Path("bench/direct-output/send.gdb").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "meter.gdb"
        path.write_text(script)
        return subprocess.check_output(["gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
                                        "-x", path, binary], text=True, timeout=90)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--baseline", default=BASE)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cpu", help="time optimized builds on one CPU instead of tracing the heap")
    args = parser.parse_args()
    args.bin.mkdir(parents=True, exist_ok=True)
    meter = "bench/measure.rt" if args.cpu else "bench/allocations.rt"
    commands = {}
    data = dict(baseline=args.baseline, revision=git("rev-parse", "HEAD"), results={})
    for name, revision in (("owned", args.baseline), ("direct", None)):
        with tempfile.TemporaryDirectory(prefix="output_", dir=ROOT) as temp:
            folder = Path(temp).relative_to(ROOT)
            source = folder / "driver.rt"
            source.write_text(driver(revision))
            exe = build(folder / "driver", revision, source, meter=Path(meter),
                        codegen="o3" if args.cpu else "baseline", extra_dep="@rason//:rason")
            install(exe, args.bin / name)
        commands[name] = [str((args.bin / name).resolve())]
        if args.cpu:
            continue
        text = trace(commands[name][0], name == "direct")
        data["results"][name] = parse(text, typed.sizes(), allow_empty=name == "direct")
        if name == "direct":
            data["after_send"] = after_send(text)
        print(name, data["results"][name], flush=True)
    data["sha256"] = executables(commands)
    if args.cpu:
        data.update(cpu=args.cpu, results=timed(commands, args.cpu))
    if executables(commands) != data["sha256"]:
        raise ValueError("probe executable changed")
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
