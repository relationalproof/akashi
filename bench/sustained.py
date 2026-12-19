"""Screen scheduled HTTP rates, then test the candidates for 30 seconds."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re

from cost_report import check_hashes
import paced
from pipeline import eligible, hashes
from placement import topology, validate_groups
from posts import environment, workload
from run import ROOT
from window_cross import APPS, CLIENTS, options, preflight, trial, validate_probes
from windows_report import audit_window

GRID = tuple(k * 1000 for k in (5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 90, 110, 130, 150, 180, 210, 240, 280, 320))
WARM = 1000
SCREEN = 5000
CONFIRM = 30000
STRESS = 400_000
P99_US = 10_000


def passes(row):
    half = sum(row["backlog"][1].values())
    end = row["past_end"]
    return (row["p99_us"] <= P99_US and 100 * end <= row["count"]
            and 200 * (end - half) <= row["count"])


def plan(probes):
    # Each decision uses both placements. Interleave the searches so one
    # server's entire result does not depend on a single short time interval.
    cells = [(app, d) for d in (1, 8) for app in eligible(probes, d)]
    bounds = {cell: [-1, len(GRID)] for cell in cells}
    yield "stress", "Akashi", 8, STRESS, SCREEN
    while any(hi - lo > 1 for lo, hi in bounds.values()):
        for cell in cells:
            lo, hi = bounds[cell]
            if hi - lo <= 1:
                continue
            mid = (lo + hi) // 2
            ok = yield "screen", *cell, GRID[mid], SCREEN
            if ok:
                bounds[cell][0] = mid
            else:
                bounds[cell][1] = mid
        cells.reverse()
    # 8 million measured samples stay within the client's 10 million limit.
    yield "stress", "Akashi", 8, STRESS, 20000
    for cell in cells:
        lo, _ = bounds[cell]
        if lo < 0:
            continue
        ok = yield "confirm", *cell, GRID[lo], CONFIRM
        if not ok and lo > 0:
            lower = max(r for r in GRID if 4*r <= 3*GRID[lo])
            yield "fallback", *cell, lower, CONFIRM
    # Every eligible server gets a long run, even when a short stall
    # prevented any screen from passing. Preserve every earlier miss.
    for cell in cells:
        if bounds[cell][0] < 0:
            yield "floor", *cell, GRID[0], CONFIRM


def settings(data, core, rate, ms):
    opts = options(dict(data, measure_ms=ms), core)
    opts["rates"] = [rate]
    paced.validate(opts, data["cores"])
    return opts


def replay(data, *, partial=False):
    validate_groups(data["groups"], data["cores"])
    validate_probes(data["probes"])
    check_hashes(data, (*APPS, "Rust", "script"))
    if (data["clients"] != CLIENTS or data["warm_ms"] != WARM or data["grid"] != list(GRID)
            or data["p99_us"] != P99_US or set(eligible(data["probes"], 1)) != set(APPS)):
        raise ValueError("unexpected sustained settings")
    schedule = plan(data["probes"])
    previous = 0
    for resume in data.get("resumes", []):
        if (type(resume["after"]) is not int or not previous < resume["after"] <= len(data["pairs"])
                or not re.fullmatch("[0-9a-f]{40}", resume["revision"])):
            raise ValueError("invalid checkpoint boundary")
        previous = resume["after"]
    step = next(schedule)
    cores = [core for core, _ in data["groups"]]
    for i, pair in enumerate(data["pairs"], 1):
        if step is None or (pair["phase"], pair["app"], pair["depth"], pair["rate"], pair["ms"]) != step:
            raise ValueError("unexpected sustained step")
        _, app, depth, rate, ms = step
        if [r["core"] for r in pair["rows"]] != cores:
            raise ValueError("expected both CPU placements")
        for row in pair["rows"]:
            if row["round"] != i or row["app"] != app:
                raise ValueError("unexpected trial")
            audit_window(row, settings(data, row["core"], rate, ms), rate, depth)
        try:
            step = schedule.send(all(map(passes, pair["rows"])))
        except StopIteration:
            step = None
    if not partial and step is not None:
        raise ValueError("incomplete sustained search")
    return step


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    data = dict(**environment(), groups=groups, cores=topology(groups), clients=CLIENTS,
                warm_ms=WARM, sha256=hashes(APPS), grid=list(GRID), p99_us=P99_US, pairs=[])
    validate_groups(groups, data["cores"])
    cases = workload()
    if args.out.exists():
        saved = json.loads(args.out.read_text())
        if any(saved[k] != v for k, v in data.items() if k not in ("revision", "pairs")):
            parser.error("output has incompatible settings or builds")
        if saved["pairs"] and replay(saved, partial=True) is not None:
            saved.setdefault("resumes", []).append(dict(after=len(saved["pairs"]), revision=data["revision"]))
        data = saved
    else:
        data["probes"] = preflight(groups[0][0], cases)
    with ThreadPoolExecutor(max_workers=2) as pool:
        while step := replay(data, partial=True):
            phase, app, depth, rate, ms = step
            i = len(data["pairs"]) + 1
            jobs = []
            for core, _ in groups:
                settings(data, core, rate, ms)
                key = i, core, rate, depth, app
                jobs.append(pool.submit(trial, dict(data, measure_ms=ms), key, cases))
            rows = [job.result() for job in jobs]
            data["pairs"].append(dict(phase=phase, app=app, depth=depth, rate=rate, ms=ms, rows=rows))
            replay(data, partial=True)
            if hashes(APPS) != data["sha256"]:
                raise ValueError("benchmark builds changed")
            tmp = args.out.with_name(args.out.name + ".tmp")
            tmp.write_text(json.dumps(data, indent=2) + "\n")
            tmp.replace(args.out)
            print(i, *step, [(round(r["p99_us"]/1000, 2), r["past_end"], passes(r)) for r in rows], flush=True)
    replay(data)


if __name__ == "__main__":
    main()
