"""Compare server work when every JSON request opens a new TCP connection."""
import argparse
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from costs import counters, stats
from posts import check, environment, executables, workload
from run import ROOT, server


def requests(port, count):
    cases = workload()
    for i in range(count):
        c = cases[i % len(cases)]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("POST", c["Path"], c["JSON"].encode(),
                         {"Content-Type": "application/json", "Connection": "close"})
            reply = conn.getresponse()
            if reply.status != c["Status"] or reply.read() != c["Body"].encode() or not reply.will_close:
                raise ValueError("unexpected closing response")
        finally:
            conn.close()


def schedule(rounds, count):
    if rounds <= 0 or rounds % 2 or count <= 0 or count % len(workload()):
        raise ValueError("expected paired rounds and complete POST case cycles")
    for i in range(rounds):
        for name in (("base", "accept") if i % 2 == 0 else ("accept", "base")):
            yield i+1, name


def main():
    os.chdir(ROOT)
    os.environ["LC_ALL"] = "C"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--accept", type=Path, default=Path("bazel-bin/examples/rason/rason_server"))
    parser.add_argument("--cpu", default="14")
    parser.add_argument("--client-cpu", default="9")
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--count", type=int, default=2048)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    commands = {"base": [str(args.base.resolve())], "accept": [str(args.accept.resolve())]}
    info = dict(**environment(), options=vars(args), sha256=executables(commands), trials=[])
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / "stat"
        for number, app in schedule(args.rounds, args.count):
            with server(["taskset", "-c", args.cpu, *commands[app], "json"], with_pid=True) as (port, pid):
                check(port, app, workload())
                requests(port, 32)
                load = os.getloadavg()[0]
                before = stats(pid)[str(pid)][0]
                subprocess.run(["perf", "stat", "-x,", "-e", "instructions:u,cycles:u", "-p", str(pid),
                                "--output", str(output), "--", "taskset", "-c", args.client_cpu,
                                sys.executable, "-B", __file__, "send", str(port), str(args.count)],
                               check=True, timeout=60)
                elapsed = stats(pid)[str(pid)][0] - before
                info["trials"].append(dict(round=number, app=app, cpu_ns=elapsed, load1=load,
                                           **counters(output.read_text())))
                print(number, app, elapsed, flush=True)
    if executables(commands) != info["sha256"]:
        raise ValueError("server executable changed")
    args.out.write_text(json.dumps(info, indent=2, default=str) + "\n")


if __name__ == "__main__":
    if sys.argv[1:2] == ["send"]:
        requests(int(sys.argv[2]), int(sys.argv[3]))
    else:
        main()
