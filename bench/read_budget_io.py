"""Check socket call counts and retained RSS separately from load tests."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from adaptive_io import observe
from paired import rotation
from pipeline import DEPTHS, hashes
from pipeline_io import COUNT, trace
from read_budget import commands
from read_budget_build import builds
from run import ROOT
from transport import snapshot


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--timing", type=Path, required=True)
    parser.add_argument("--strace", default="strace")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    args.cpu, args.clients = timing["groups"][0][0], 1024
    names = builds(timing.get("adaptive", False))
    servers = commands(args.bin, names)
    ids = hashes(servers)
    if ids != timing["sha256"]:
        raise ValueError("timed executables changed")
    version = subprocess.check_output([args.strace, "-V"], text=True).splitlines()[0]
    data = dict(strace=version, sha256=ids, requests=COUNT, servers={}, cpu=args.cpu,
                clients=args.clients, depth=32, snapshots=[])
    for name, command in servers.items():
        data["servers"][name] = trace(command, DEPTHS, args.strace)
        print(name, data["servers"][name]["32"], flush=True)
    if "adaptive" in names:
        data["transitions"] = observe(servers["adaptive"], args.strace)
    for number, order in enumerate(rotation(names), 1):
        for app in order:
            row = snapshot(servers[app][0], args, pipeline_depth=data["depth"])
            data["snapshots"].append(dict(round=number, app=app, **row))
            print(number, app, row, flush=True)
    if hashes(servers) != ids:
        raise ValueError("executables changed during measurements")
    args.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
