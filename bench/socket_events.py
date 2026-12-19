"""Count system calls and heap entries in untimed bursts on warmed TCP sockets."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from costs import PEERS
from posts import COMMANDS, executables, workload
from run import ROOT


def probe(app, binary, clients, repeats, *, cold=False):
    if cold and not 1 <= clients <= 64:
        raise ValueError("cold probe must fit in one accept batch")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        cfg = dict(app=app, cold=cold, clients=clients, repeats=repeats, cases=workload())
        (root / "config").write_text(json.dumps(cfg))
        subprocess.run(["gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off",
                        "-iex", "set disable-randomization off", "-x", str(ROOT / "bench/socket_gdb.py"),
                        str(Path(binary).resolve())], cwd=root, stdout=subprocess.DEVNULL, check=True, timeout=120)
        return json.loads((root / "events").read_text())


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.clients <= 256 or args.repeats < 1:
        parser.error("expected 1 to 256 connections and positive repeat count")
    commands = {app: COMMANDS[app] for app in ("Akashi", *PEERS)}
    hashes = executables(commands)
    trials = {}
    for app, command in commands.items():
        trials[app] = probe(app, command[0], args.clients, args.repeats)
        print(app, trials[app][0], flush=True)
    if hashes != executables(commands):
        raise ValueError("server changed during probe")
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  sha256=hashes, clients=args.clients, repeats=args.repeats, trials=trials)
    args.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
