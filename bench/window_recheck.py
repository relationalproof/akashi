"""Try the actual paced client on servers that missed a batch preflight."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from pipeline import eligible, hashes
from placement import topology
from posts import workload
from run import ROOT
from window_cross import APPS, CELLS, audit, options, trial
from windows_report import audit_window

DRAIN_SECONDS = 10


def excluded(data):
    for rate, depth in CELLS:
        for app in APPS:
            if app not in eligible(data["probes"], depth):
                for core, _ in data["groups"]:
                    yield core, rate, depth, app


def attempt(data, core, rate, depth, app):
    row = dict(core=core, rate=rate, depth=depth, app=app)
    try:
        sample = trial(data, (0, core, rate, depth, app), workload(),
                       drain_timeout=DRAIN_SECONDS, stderr=subprocess.PIPE)
    except subprocess.TimeoutExpired:
        return dict(row, outcome="timeout")
    except subprocess.CalledProcessError as err:
        return dict(row, outcome="client error", exit_code=err.returncode, stderr=(err.stderr or "").strip())
    return dict(row, outcome="completed", sample=sample)


def render(data, checks):
    if (checks["sha256"] != data["sha256"] or checks["drain_seconds"] != DRAIN_SECONDS
            or any(checks[k] != data[k] for k in ("groups", "warm_ms", "measure_ms", "clients"))):
        raise ValueError("mismatched recheck")
    rows = checks["attempts"]
    if [(r["core"], r["rate"], r["depth"], r["app"]) for r in rows] != list(excluded(data)):
        raise ValueError("unexpected recheck order")
    lines = ["| Server | CPU | Scheduled/s | Depth | Paced client result |", "|---|---:|---:|---:|---|"]
    for r in rows:
        outcome = r["outcome"]
        if (outcome == "completed") != ("sample" in r) or (outcome == "client error") != ("exit_code" in r):
            raise ValueError("invalid recheck evidence")
        if outcome == "completed":
            sample = r["sample"]
            if sample["app"] != r["app"] or sample["core"] != r["core"] or sample["round"] != 0:
                raise ValueError("wrong recheck server")
            audit_window(sample, options(data, r["core"]), r["rate"], r["depth"])
        elif outcome == "client error" and r["exit_code"] != 0:
            outcome += f' ({r["exit_code"]})'
        elif outcome != "timeout":
            raise ValueError("invalid recheck outcome")
        lines.append(f'| {r["app"]} | {r["core"]} | {r["rate"]:,} | {r["depth"]} | {outcome} |')
    return "\n".join(lines)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.file.read_text())
    audit(data)
    if hashes(APPS) != data["sha256"] or topology(data["groups"]) != data["cores"]:
        raise ValueError("expected matching binaries and CPU groups")
    result = {k: data[k] for k in ("sha256", "groups", "clients", "warm_ms", "measure_ms")}
    result.update(drain_seconds=DRAIN_SECONDS, attempts=[])
    for key in excluded(data):
        row = attempt(data, *key)
        print(*key, row["outcome"], flush=True)
        result["attempts"].append(row)
    if hashes(APPS) != data["sha256"]:
        raise ValueError("benchmark builds changed")
    print(render(data, result))
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
