"""Profile single-worker JSON latency and Linux scheduler time over matched trials."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import statistics
from types import SimpleNamespace

from paired import rotation
from posts import check, workload
from run import APPS, ROOT, load_client, measure, server


def trial(exe, client, args, cases, reuse=False):
    with server(["taskset", "-c", args.cpu, exe, "json"], with_pid=True) as (port, pid):
        stats = Path(f"/proc/{pid}/schedstat")
        check(port, exe, cases)
        config = SimpleNamespace(warm_ms=0, measure_ms=args.warm_ms, clients_cpu=args.clients_cpu, reuse_body=reuse)
        # Use a separate warmup so scheduler counters bracket only the measured client.
        measure(client, config, port, cases, args.clients)
        config.measure_ms = args.measure_ms
        config.meter = args.compare_reader
        before = list(map(int, stats.read_text().split()))
        result = measure(client, config, port, cases, args.clients)
        cpu, wait, slices = [n - b for n, b in zip(map(int, stats.read_text().split()), before)]
        if args.compare_reader:
            result["client_bytes_per_request"] = result["client_bytes"] / result["count"]
            result["client_allocs_per_request"] = result["client_allocs"] / result["count"]
            result["reuse_body"] = reuse
        return dict(**result, cpu_ns=cpu, waiting_ns=wait, slices=slices,
                    cpu_us_per_request=cpu / result["count"] / 1000, waiting_ms=wait / 1e6)


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, default=Path(APPS["Akashi"][0]))
    parser.add_argument("--compare-reader", action="store_true", help="alternate Go response readers on one server build")
    parser.add_argument("--baseline", type=Path, help="saved akashi_cli with the json workload")
    parser.add_argument("--variant", action="append", default=[], metavar="NAME=PATH",
                        help="additional JSON server, repeat to compare multiple builds")
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=16)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if min(args.rounds, args.warm_ms, args.measure_ms, args.clients) <= 0:
        parser.error("all counts and durations must be positive")
    binaries = {"current": args.binary.resolve()}
    if args.compare_reader:
        if args.baseline or args.variant:
            parser.error("--compare-reader uses one server executable")
        binaries["baseline"] = binaries["current"]
    if args.baseline:
        binaries["baseline"] = args.baseline.resolve()
    if args.variant and not args.baseline:
        parser.error("use --baseline with --variant for paired results")
    for value in args.variant:
        label, _, path = value.partition("=")
        if not label or label in binaries or not path:
            parser.error("expected a unique variant name and binary path")
        binaries[label] = Path(path).resolve()
    if args.rounds % len(binaries):
        parser.error("use a multiple of the binary count for balanced comparisons")
    digests = {label: sha256(exe.read_bytes()).hexdigest() for label, exe in binaries.items()}
    cases = workload()
    rows = []
    orders = rotation(list(binaries))
    with load_client() as client:
        for i in range(args.rounds):
            for label in orders[i % len(orders)]:
                load = os.getloadavg()[0]
                row = trial(binaries[label], client, args, cases, args.compare_reader and label == "current")
                rows.append(dict(round=i + 1, binary=label, load1=load, **row))
                print(f'{i + 1} {label} {row["rps"]:.0f} req/s, p99 {row["p99_us"]:.1f} us, '
                      f'CPU {row["cpu_us_per_request"]:.2f} us/request, runnable wait {row["waiting_ms"]:.1f} ms',
                      flush=True)
    metrics = ("rps", "p50_us", "p99_us", "p999_us", "cpu_us_per_request", "waiting_ms")
    if args.compare_reader:
        metrics += ("client_bytes_per_request", "client_allocs_per_request", "client_gc")
    medians = {label: {k: statistics.median(r[k] for r in rows if r["binary"] == label)
                       for k in metrics} for label in binaries}
    print(json.dumps(medians, indent=2))
    if args.out:
        report = dict(options=vars(args), sha256=digests, trials=rows, medians=medians)
        args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
