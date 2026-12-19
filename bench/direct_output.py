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
from posts import executables, workload
import typed

BASE = "a64c6cfd1d655ec87f5f2b5b8648575c19b5c0ff"
TWO_PASS = "d74fb6d05490ad5f57bf87fd53b33ae022ad3f19"


def backfill_cases():
    cases = workload()
    empty = json.dumps(dict(user="42", post="7", title=""), separators=(",", ":"))
    for boundary, escape in ((100, "\n"), (1000, "\0")):
        # The raw object falls one byte below the next decimal width.
        title = "x" * (boundary - len(empty) - 2) + escape
        body = json.dumps(dict(user="42", post="7", title=title), separators=(",", ":"))
        cases.append(dict(cases[0], JSON=json.dumps(dict(title=title)), Body=body))
    return cases


def driver(revision, inputs=None):
    def read(path):
        return git("show", f"{revision}:{path}") if revision else Path(path).read_text()

    adapter = read("adapters/rason/src/lib.rt")
    adapter = adapter[adapter.index("use akashi::"):adapter.index("#[cfg(test)]")].replace("use akashi::", "use crate::")
    example = read("examples/rason/src/main.rt")
    handler = example[example.index("use akashi_rason::"):example.index("fn main()")]
    route = next(line for line in example.splitlines() if "app.group(" in line)
    cases = typed.driver(inputs)
    return ("mod akashi_rason {\n" + adapter + "}\n" + handler
            + "fn main() {\n    let mut app = App::new();\n" + route
            + "\n    let service = app.compile();\n" + cases[cases.index("    let input:"):])


def timed(commands, cpu, sizes):
    names = tuple(commands)
    samples = []
    for number in range(1, 7):
        for name in (names if number % 2 else names[::-1]):
            output = subprocess.check_output(["taskset", "-c", cpu, *commands[name]], text=True, timeout=60)
            cases = []
            for line in output.splitlines():
                head, body, total, elapsed, used, count = map(int, line.split())
                if head + body != total or count < 1 or used < 50_000_000:
                    raise ValueError("invalid timing sample")
                cases.append(dict(body_bytes=body, elapsed_ns=elapsed, cpu_ns=used, requests=count))
            if [r["body_bytes"] for r in cases] != sizes:
                raise ValueError("unexpected POST cases")
            samples.append(dict(round=number, app=name, cases=cases))
            print(number, name, [round(r["cpu_ns"]/r["requests"]) for r in cases], flush=True)
    return samples


def replay(previous, folder, cpu):
    """Repeat the exact optimized pair on another CPU without rebuilding."""
    keys = set(previous["sha256"])
    if keys == {"two-pass", "single-pass"}:
        names, cases = ("two-pass", "single-pass"), backfill_cases()
    elif keys == {"owned", "direct"}:
        names, cases = ("owned", "direct"), workload()
    else:
        raise ValueError("unexpected probe names")
    commands = {name: [str((folder / name).resolve())] for name in names}
    if not previous.get("cpu") or executables(commands) != previous["sha256"]:
        raise ValueError("expected the original timed executables")
    results = timed(commands, cpu, [len(case["JSON"].encode()) for case in cases])
    if executables(commands) != previous["sha256"]:
        raise ValueError("probe executable changed")
    return dict(previous, cpu=cpu, results=results)


def after_send(text, cases=4):
    # Keep the calibration intervals out of the response-only counts.
    intervals = text.split("METER marker 1\n")[1:]
    if len(intervals) != 4 * cases:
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
    parser.add_argument("--baseline")
    parser.add_argument("--backfill", action="store_true",
                        help="compare two direct writers and exercise decimal length growth")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cpu", help="time optimized builds on one CPU instead of tracing the heap")
    parser.add_argument("--replay", type=Path, help="reuse binaries matching an earlier CPU result file")
    args = parser.parse_args()
    if args.replay:
        if not args.cpu or args.baseline or args.backfill:
            parser.error("--replay requires --cpu and inherits its baseline and cases")
        data = replay(json.loads(args.replay.read_text()), args.bin, args.cpu)
        args.out.write_text(json.dumps(data, indent=2) + "\n")
        return
    args.bin.mkdir(parents=True, exist_ok=True)
    meter = "bench/measure.rt" if args.cpu else "bench/allocations.rt"
    commands = {}
    base = args.baseline or (TWO_PASS if args.backfill else BASE)
    baseline = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}")
    inputs = backfill_cases() if args.backfill else workload()
    sizes = [len(case["JSON"].encode()) for case in inputs]
    names = ("two-pass", "single-pass") if args.backfill else ("owned", "direct")
    data = dict(baseline=baseline, revision=git("rev-parse", "HEAD"), results={})
    for name, revision in ((names[0], baseline), (names[1], None)):
        with tempfile.TemporaryDirectory(prefix="output_", dir=ROOT) as temp:
            folder = Path(temp).relative_to(ROOT)
            source = folder / "driver.rt"
            source.write_text(driver(revision, inputs))
            exe = build(folder / "driver", revision, source, meter=Path(meter),
                        codegen="o3" if args.cpu else "baseline", extra_dep="@rason//:rason")
            install(exe, args.bin / name)
        commands[name] = [str((args.bin / name).resolve())]
        if args.cpu:
            continue
        text = trace(commands[name][0], name == names[1])
        data["results"][name] = parse(text, sizes, allow_empty=name != "owned")
        if name == names[1]:
            data["after_send"] = after_send(text, len(inputs))
        print(name, data["results"][name], flush=True)
    data["sha256"] = executables(commands)
    if args.cpu:
        data.update(cpu=args.cpu, results=timed(commands, args.cpu, sizes))
    if executables(commands) != data["sha256"]:
        raise ValueError("probe executable changed")
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
