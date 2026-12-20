"""Run balanced per-connection HTTP work budgets against both uncapped servers."""
import argparse
import os
from pathlib import Path

from mixed import audit_trials, collect
from paired import rotation
from run import ROOT
from turn_build import BUILDS

SHARES = (0, 95, 75, 100, 90)
SIZES = {name: size for name, (size, _) in BUILDS.items()}


def schedule(groups):
    orders = rotation(tuple(BUILDS))
    for i in range(len(orders)):
        for j in range(len(SHARES)):
            pos = (i*2 + j) % len(SHARES)
            names = orders[(i+pos) % len(orders)]
            for core, _ in groups if (i+j) % 2 == 0 else groups[::-1]:
                for name in names if core == groups[0][0] else names[::-1]:
                    yield i+1, core, SHARES[pos], name


def commands(folder):
    return {name: [str(folder.resolve()/name), "json"] for name in BUILDS}


def audit(data, *, partial=False):
    audit_trials(data, schedule, SIZES, partial=partial)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", nargs=2, action="append", metavar=("SERVER", "CLIENTS"))
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    groups = args.group or [["14", "8-13"], ["6", "0-5"]]
    collect(groups, commands(args.bin), args.out, schedule, SIZES)
