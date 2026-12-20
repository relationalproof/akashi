"""Measure how many scheduled requests one positive server read completes."""
import argparse
import json
from pathlib import Path
import select
import socket
import subprocess
import tempfile
from types import SimpleNamespace

from batches import copy_cli, install
from cost_report import check_hashes
from fragments import BAZEL, ROOT, git
import paced
from phases import rason_target
from pipeline import hashes, receive, request
from placement import topology
from posts import executables, workload
from run import server
from windows import CELLS, COMMANDS, settings
from windows_report import group


def build(destination):
    with tempfile.TemporaryDirectory(prefix="counts_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT) / "probe"
        copy_cli(folder)
        target = rason_target(folder)
        subprocess.run(["git", "apply", "--directory", folder, "bench/windows/count.patch"], check=True)
        subprocess.run([BAZEL, "build", f"//{folder}/{target}"], check=True)
        install(Path("bazel-bin") / folder / target.replace(":", "/"), destination)


def response_sizes():
    sizes = []
    with server([*COMMANDS["Akashi"], "json"]) as port:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock, sock.makefile("rb") as source:
            for case in workload():
                sock.sendall(request(port, case))
                sizes.append(receive(source, case))
    return sizes


def count_exchange(binary, core, name, exchange):
    with subprocess.Popen(["taskset", "-c", core, binary, "json"], stdout=subprocess.PIPE, text=True) as p:
        try:
            if not select.select([p.stdout], [], [], 10)[0]:
                raise TimeoutError("counter server did not start")
            port = int(p.stdout.readline())
            count = exchange(port)
            output = p.communicate(timeout=10)[0]
            if p.returncode != 0:
                raise ValueError("invalid counter run")
        finally:
            if p.poll() is None:
                p.kill()
    clients, writes, incoming, outgoing, *reads = map(int, output.split())
    return dict(core=core, app=name, clients=clients, port=port, writes=writes,
                incoming=incoming, outgoing=outgoing, reads=reads, count=count)


def count_window(binary, core, name, rate, args, depth):
    def exchange(port):
        result = paced.load(port, name, rate, args, workload(), window=depth)
        if result["window"] != depth or result["rotate_cases"]:
            raise ValueError("invalid counter window")
        return result["count"] + result["warm_count"]

    return count_exchange(binary, core, name, exchange)


def observe(binary, timing, core, name):
    args = SimpleNamespace(**settings(timing, core, name))
    return count_window(binary, core, name, timing["rate"], args, CELLS[name][1])


def schedule(timing):
    for name in CELLS:
        if name != "repeat":
            for core, _ in timing["groups"]:
                yield core, name


def render(timing, probe):
    check_hashes(probe, ("probe", "Rust"))
    if (probe["sha256"]["Rust"] != timing["sha256"]["Rust"]
            or probe["sha256"]["probe"] in timing["sha256"].values()
            or any(timing[k] != probe[k] for k in ("groups", "rate", "warm_ms", "measure_ms"))):
        raise ValueError("mismatched probe settings")
    observations = probe["observations"]
    if [(r["core"], r["app"]) for r in observations] != list(schedule(timing)):
        raise ValueError("missing counter observations")
    n = timing["rate"] * (timing["warm_ms"] + timing["measure_ms"]) // 1000
    cases = workload()
    sizes = probe["response_sizes"]
    if len(sizes) != len(cases) or any(type(v) is not int or v <= 0 for v in sizes):
        raise ValueError("unexpected response sizes")
    lines = ["| Sockets × depth | CPU | Requests/read | Requests/write | Requests in multi-request reads |",
             "|---|---:|---:|---:|---:|"]
    for row in observations:
        clients, depth = CELLS[row["app"]]
        reads, writes = row["reads"], row["writes"]
        if (row["clients"] != clients or row["count"] != n
                or len(reads) != 9 or any(type(v) is not int or v < 0 for v in reads)
                or any(reads[depth+1:]) or sum(i*v for i, v in enumerate(reads)) != n
                or not 1 <= row["port"] <= 65535 or sum(reads) > row["incoming"]
                or type(writes) is not int or not sum(reads[1:]) <= writes <= row["outgoing"]
                or row["incoming"] != n // 4 * sum(len(request(row["port"], c)) for c in cases)
                or row["outgoing"] != n // 4 * sum(sizes)):
            raise ValueError("inconsistent socket counts or bytes")
        lines.append(f'| {row["app"]} | {row["core"]} | {n/sum(reads):.2f} | {n/writes:.2f} | {1-reads[1]/n:.1%} |')
    return "\n".join(lines)


def measure(binary, timing):
    command = {"probe": [str(binary.resolve())]}
    probe = {k: timing[k] for k in ("groups", "rate", "warm_ms", "measure_ms")}
    probe.update(sha256=hashes(command), revision=git("rev-parse", "HEAD"), response_sizes=response_sizes(),
                 observations=[observe(binary.resolve(), timing, *pair) for pair in schedule(timing)])
    if hashes(command) != probe["sha256"]:
        raise ValueError("probe or client changed")
    print(render(timing, probe))
    return probe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timing", type=Path, required=True, nargs="+")
    parser.add_argument("--out", type=Path, required=True, nargs="+")
    parser.add_argument("--bin", type=Path, required=True)
    args = parser.parse_args()
    if len(args.timing) != len(args.out):
        parser.error("expected one output per timed run")
    args.bin.mkdir(parents=True, exist_ok=True)
    binary = args.bin / "window_probe"
    build(binary)
    for path, out in zip(args.timing, args.out):
        timing = json.loads(path.read_text())
        group(timing)
        if topology(timing["groups"]) != timing["cores"] or executables(COMMANDS) != timing["sha256"]:
            raise ValueError("CPU topology or benchmark builds changed")
        probe = measure(binary, timing)
        out.write_text(json.dumps(probe, indent=2) + "\n")


if __name__ == "__main__":
    main()
