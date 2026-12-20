"""Alternate ordinary and timestamped reads on the same mixed workload."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import tempfile

from fragments import git
from mixed import audit_mix
from pipeline import hashes
from placement import topology, validate_groups
from run import ROOT
from tail import switches
from turn_wait import SHARE
from turn_wait_trace import capture, schedule
from turns import commands


def pairs(groups):
    for index, (number, core, name) in enumerate(schedule(groups)):
        for enabled in (False, True) if index % 2 else (True, False):
            yield number, core, name, enabled


def thread_switches(text, *, workers_only=False):
    grouped = defaultdict(list)
    for line in text.splitlines():
        if "PERF_RECORD_LOST" in line:
            raise ValueError("lost client switch events")
        if "PERF_RECORD_SWITCH " not in line:
            continue
        match = re.search(r"(\d+)\s+\[[-\d]+\]\s+\d+\.\d+: PERF_RECORD_SWITCH ", line)
        if not match:
            raise ValueError("missing perf thread ID")
        if not workers_only or line[:match.start()].strip() == "tokio-rt-worker":
            grouped[int(match[1])].append(line)
    return {tid: list(switches("\n".join(lines))) for tid, lines in grouped.items()}


def record(folder, out, groups):
    cores = topology(groups)
    validate_groups(groups, cores)
    apps = commands(folder)
    out.mkdir(parents=True)
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, cores=cores,
                kernel=os.uname().release, sha256=hashes(apps), trials=[])
    with tempfile.TemporaryDirectory() as tmp:
        for i, (number, core, name, enabled) in enumerate(pairs(groups)):
            load = os.getloadavg()[0]
            client, records, text = capture(apps[name][0], core, dict(groups)[core],
                                            Path(tmp)/"perf.data", receive=enabled)
            audit_mix(client, SHARE)
            if ("reads" in client) != enabled or "PERF_RECORD_LOST" in text:
                raise ValueError("missing client reads or lost perf data")
            marks = client.pop("timeline"), client.pop("reads", None)
            (out / f"{i}.bin").write_bytes(records)
            (out / f"{i}.json").write_text(json.dumps(marks, separators=(",", ":")))
            (out / f"{i}.perf").write_text(text)
            data["trials"].append(dict(round=number, core=core, app=name, enabled=enabled,
                                       load1=load, client=client))
            print(i+1, number, core, name, enabled, client["single"]["count"], flush=True)
    if data["sha256"] != hashes(apps):
        raise ValueError("probe binaries changed")
    (out / "manifest.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    args = parser.parse_args()
    record(args.bin, args.out, args.group or [["14", "8-13"], ["6", "0-5"]])
