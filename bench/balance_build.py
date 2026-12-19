"""Build a disposable least-connections Rason server and socket test CLI."""
import argparse
import os
from pathlib import Path

from fragments import ROOT
from transport_build import build


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    build("bench/balance/least.patch", args.out)


if __name__ == "__main__":
    main()
