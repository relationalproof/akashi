"""Join fixed-rate client timestamps, epoll batches and worker context switches."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from cross import RUST
import paced
from paced_report import audit, audit_tail
from placement import cpu_list, topology
from posts import environment, executables, workload
from run import ROOT
from tail import switches
from timeline_build import BUILDS


def capture(binary, rate, args, trace):
    # No preflight connection here. The single-worker probe dumps its log and
    # exits when the last socket closes. The client validates every response.
    with subprocess.Popen(["taskset", "-c", args.cpu, binary, "json"], stdout=subprocess.PIPE) as worker:
        try:
            config = dict(Port=int(worker.stdout.readline()), Rate=rate, Clients=args.clients,
                          WarmMS=args.warm_ms, MeasureMS=args.measure_ms, Cases=workload(),
                          Meter=False, ReuseBody=False, Trace=True, Phases=True)
            command = ["perf", "record", "-q", "-m", "64", "--switch-events", "-e", "dummy:u",
                       "--clockid", "realtime", "-p", str(worker.pid), "-o", trace, "--",
                       "taskset", "-c", args.clients_cpu, RUST]
            threads = len(cpu_list(args.clients_cpu)) - 1
            raw = subprocess.check_output(command, input=json.dumps(config).encode(),
                                          timeout=15 + (args.warm_ms + args.measure_ms) / 1000,
                                          env=dict(os.environ, TOKIO_WORKER_THREADS=str(threads)))
            records = worker.communicate(timeout=10)[0]
            if worker.returncode:
                raise ValueError("worker failed")
        finally:
            if worker.poll() is None:
                worker.kill()
    events = subprocess.check_output(["perf", "script", "-i", trace, "--show-switch-events",
                                      "--show-lost-events", "--ns"], text=True)
    return json.loads(raw), records, list(switches(events))


def schedule(rounds, rates):
    names = dict(zip(paced.TRIO, BUILDS))
    for i, rate, label in paced.schedule(rounds, rates, True, intermediate=True):
        yield i, rate, names[label]


def record(args):
    commands = {name: [str((args.bin / name).resolve())] for name in BUILDS}
    commands["Rust"] = [RUST]
    hashes = executables(commands)
    if len(set(hashes.values())) != len(commands):
        raise ValueError("expected distinct builds")
    cores = topology([(args.cpu, args.clients_cpu)])
    paced.validate(vars(args), cores)
    if len(cpu_list(args.cpu)) != 1:
        raise ValueError("pin the worker to one CPU")
    data = dict(**environment(), options=vars(args), cores=cores, sha256=hashes, trials=[])
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        for i, rate, name in schedule(args.rounds, args.rates):
            load = os.getloadavg()[0]
            sample, worker, events = capture(commands[name][0], rate, args, Path(tmp) / "perf.data")
            traces = sample.pop("timeline")
            row = dict(round=i, app=name, rate=rate, load1=load, **sample)
            audit(row, vars(args))
            audit_tail(row, vars(args))
            path = args.out / f"{i}-{rate}-{name}"
            path.with_suffix(".bin").write_bytes(worker)
            path.with_suffix(".json").write_text(json.dumps([traces, events], separators=(",", ":")))
            data["trials"].append(row)
            print(i, rate, name, row["p999_us"], row["clock_ns"], flush=True)
    if executables(commands) != hashes:
        raise ValueError("build changed during capture")
    (args.out / "manifest.json").write_text(json.dumps(data, default=str))


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", default="14")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--clients", type=int, default=256)
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--rates", type=int, nargs=2, default=[10000, 30000])
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new scratch directory for raw timelines")
    record(parser.parse_args())
