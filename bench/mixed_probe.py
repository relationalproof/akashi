"""Check positive read and write counts for each mixed traffic share."""
import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

from cost_report import check_hashes
from fragments import git
from mixed import CLIENTS, DEPTH, MEASURE_MS, SHARES, audit, audit_mix, cases
from pipeline import hashes, load_batches
from placement import topology
from run import ROOT
from socket_batch_build import BUDGETS, commands
from socket_batch_probe import LARGE
from windows_probe import count_exchange, response_sizes


def schedule(groups):
    for i, percent in enumerate(SHARES):
        for j, (core, _) in enumerate(groups):
            names = tuple(BUDGETS)
            for name in names if (i+j) % 2 == 0 else names[::-1]:
                yield percent, core, name


def observe(groups, step, binary):
    share, core, name = step
    opts = SimpleNamespace(clients=CLIENTS, clients_cpu=dict(groups)[core])

    def exchange(port):
        result = load_batches(port, DEPTH, opts, cases(), MEASURE_MS, batch_percent=share)
        audit_mix(result, share)
        return result["count"]

    return dict(percent=share, **count_exchange(binary, core, name, exchange))


def render(data, probe):
    audit(data)
    check_hashes(probe, (*BUDGETS, "Rust"))
    size = probe["response_bytes"]
    if (data["groups"] != probe["groups"] or data["sha256"]["Rust"] != probe["sha256"]["Rust"]
            or any(probe["sha256"][name] in data["sha256"].values() for name in BUDGETS)
            or type(size) is not int or size <= 0 or probe["measure_ms"] != MEASURE_MS):
        raise ValueError("inconsistent counter settings")
    rows = probe["observations"]
    if [(r["percent"], r["core"], r["app"]) for r in rows] != list(schedule(data["groups"])):
        raise ValueError("unexpected mixed counter order")
    for r in rows:
        n, percent, reads, writes = r["count"], r["percent"], r["reads"], r["writes"]
        if (type(n) is not int or n <= 0 or r["clients"] != CLIENTS or not 10000 <= r["port"] <= 65535
                or n*percent % (100*DEPTH) or r["incoming"] != n*1152 or r["outgoing"] != n*size
                or len(reads) != 33 or any(type(v) is not int or v < 0 for v in reads)
                or any(reads[DEPTH+1:]) or sum(i*v for i, v in enumerate(reads)) != n
                or not sum(reads) <= n*1152 <= sum(reads)*BUDGETS[r["app"]]
                or type(writes) is not int or not sum(reads[1:]) <= writes <= n*size):
            raise ValueError("inconsistent mixed call totals")
        # Each single waits for its own reply. An 8 KiB read cannot
        # complete eight full requests starting with an empty buffer.
        batches = n * percent // (100 * DEPTH)
        singles = n - batches*DEPTH
        if (reads[1] < singles or sum(reads[2:]) > batches*(DEPTH//2)
                or sum(reads) < singles + batches * (2 if r["app"] == "stock" else 1)):
            raise ValueError("impossible single or batch reads")
    lines = [f'{sum(r["count"] for r in rows):,} checked replies in {len(rows)} separate counter runs.', "",
             "| Batched | 8 KiB reads/1k | 9 KiB reads/1k | 8 KiB writes/1k | 9 KiB writes/1k |",
             "|---:|---:|---:|---:|---:|"]
    for share in sorted(SHARES):
        values = []
        for metric in (lambda r: sum(r["reads"]), lambda r: r["writes"]):
            for name in BUDGETS:
                group = [r for r in rows if r["app"] == name and r["percent"] == share]
                values.append(1000 * sum(map(metric, group)) / sum(r["count"] for r in group))
        lines.append(f"| {share}% | " + " | ".join(f"{v:,.2f}" for v in values) + " |")
    return "\n".join(lines)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.timing.read_text())
    audit(data)
    groups = data["groups"]
    if (topology(groups) != data["cores"] or os.uname().release != data["kernel"]
            or hashes(commands(args.bin.resolve())) != data["sha256"]):
        raise ValueError("use the same builds and CPU groups")
    apps = commands(args.bin.resolve(), counted=True)
    probe = dict(groups=groups, revision=git("rev-parse", "HEAD"), sha256=hashes(apps),
                 measure_ms=MEASURE_MS, response_bytes=response_sizes()[LARGE], observations=[])
    for step in schedule(groups):
        row = observe(groups, step, apps[step[-1]][0])
        print(*step, row["count"], sum(row["reads"]), row["writes"], flush=True)
        probe["observations"].append(row)
    if hashes(apps) != probe["sha256"]:
        raise ValueError("counter binaries changed")
    print(render(data, probe))
    args.out.write_text(json.dumps(probe, indent=2)+"\n")


if __name__ == "__main__":
    main()
