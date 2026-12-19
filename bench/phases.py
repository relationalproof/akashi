"""Join loopback client intervals with event, read, dispatch and write timestamps."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
import struct
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT, git
from cross import DRIVERS, RUST
from posts import executables, workload
from run import load_client


def instrument(source, *, paced=False, send=None):
    # Benchmark copies only. No instrumentation or per-request clock reads
    # in the public server. Reject runs that violate the one-read workload.
    def patch(old, new):
        nonlocal source
        if source.count(old) != 1:
            raise ValueError(f"missing or ambiguous probe site {old!r}")
        source = source.replace(old, new)

    patch("struct Client {", """fn stamp() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos() as u64
}

struct Client {
    port: u16,""")
    scratch = ", scratch: &mut Scratch" if "struct Scratch {" in source else ""
    borrowed = "let output = if writing" in source
    if send is not None and (not paced or scratch or send not in ("stream", "direct")):
        raise ValueError("send probes require a paced default worker")
    width = 11 if send else 7 if paced else 6
    wait = "wait, " if paced else ""
    signature = "fd: u32, service: &Service" + scratch
    patch(signature + ")", signature + (", wait: u64" if paced else "")
          + f", poll: u64, log: &mut Vec<[u64; {width}]>)")
    patch("let writing = self.sent < self.output.len();", """let writing = self.sent < self.output.len();
        assert!(!writing);
        let begin = stamp();
        let mut read = 0;""")
    patch("if n == 0 { return Ok(Activity::Close); }", """read = stamp();
            if n == 0 { return Ok(Activity::Close); }""")
    output = "scratch.output" if borrowed else "self.output"
    consume = f"&mut {output})?;"
    patch(consume, consume + f"\n            assert_eq!(used, n);\n            assert!(!{output}.is_empty());")
    write = "while self.sent < " + ("output" if borrowed else "self.output") + ".len() {"
    patch(write, "let decoded = stamp();\n        " + write)
    done = "if writing { self.output = Vec::new(); }" if borrowed else "self.output.clear();"
    suffix = "stamp()"
    if send:
        # One request and one full write per event. Reject retries instead of
        # misreporting the duration of only the final attempt.
        call = "let result = self.stream.write(bytes);\n            returned = stamp();"
        if send == "direct":
            call = """let rc = linux::sendto(fd, bytes, 0x4000, None, 0); // MSG_NOSIGNAL
            returned = stamp();
            let result = syscall(rc).map(|n| n as usize);"""
        patch(write, """let mut entered = 0u64;
        let mut returned = 0u64;
        """ + write)
        patch("match self.stream.write(&self.output[self.sent..]) {", """assert_eq!(entered, 0);
            let bytes = &self.output[self.sent..];
            entered = stamp();
            """ + call + """
            match result {""")
        suffix = "entered, returned, stamp(), stamp(), self.sent as u64"
    patch(done, f"log.push([self.port as u64, {wait}poll, begin, read, decoded, {suffix}]);\n        " + done)
    patch("let mut swept = Instant::now();", """let mut log = Vec::with_capacity(500000);
    let mut live = 0usize;
    let mut swept = Instant::now();""")
    if paced:
        patch("let count = linux::epoll_wait", "let wait = stamp();\n        let count = linux::epoll_wait")
    patch("if count == -4", "let poll = stamp();\n        if count == -4")
    patch("slots[key] = Some(Client {", """live += 1;
                    slots[key] = Some(Client {
                        port: stream.peer_addr()?.port(),""")
    call = "client.ready(ep, fd, service" + (", &mut scratch" if scratch else "")
    patch(call + ")", call + f", {wait}poll, &mut log)")
    patch("Ok(Activity::Close) | Err(_) => *slot = None,", """Ok(Activity::Close) => { *slot = None; live -= 1; }
                    Err(e) => return Err(e),""")
    patch("        // Timestamp successful", """        if live == 0 && !log.is_empty() {
            let mut bytes = Vec::with_capacity(log.len() * 48);
            for row in log {
                for value in row { bytes.extend_from_slice(&value.to_le_bytes()); }
            }
            io::stdout().write_all(&bytes)?;
            return Ok(());
        }
        // Timestamp successful""")
    patch("log.len() * 48", f"log.len() * {width * 8}")
    return source


def rason_target(folder):
    # Share exactly one instrumented Akashi library between the application
    # and its adapter. Only their two internal dependency paths change.
    for path in ("adapters/rason", "examples/rason"):
        dest = folder / path
        shutil.copytree(path, dest)
        config = dest / "BUILD.bazel"
        source = config.read_text()
        if source.count('"//:akashi"') != 1:
            raise ValueError("unexpected adapter dependency")
        config.write_text(source.replace('"//:akashi"', f'"//{folder}:akashi"')
                          .replace('"//adapters/rason:', f'"//{folder}/adapters/rason:'))
    return "examples/rason:rason_server"


def build(destination, rason=False):
    with tempfile.TemporaryDirectory(prefix="phase_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT) / "probe"
        copy_cli(folder)
        runtime = folder / "src/runtime.rt"
        runtime.write_text(instrument(runtime.read_text()))
        target = rason_target(folder) if rason else "cli:akashi_cli"
        subprocess.run([BAZEL, "build", f"//{folder}/{target}"], check=True)
        install(Path("bazel-bin") / folder / target.replace(":", "/"), destination)


STAGES = ("before_poll", "in_batch", "read", "dispatch", "write", "until_first", "receive")


def join(client, worker, clients):
    sockets = defaultdict(list)
    for port, *stamps in struct.iter_unpack("<6Q", worker):
        sockets[port].append(stamps)
    if len(sockets) != clients:
        raise ValueError("unexpected connection count")
    offset = 0
    for _ in range(clients):
        port, warm, count = struct.unpack_from("<3Q", client, offset)
        offset += 24
        events = sockets.pop(port, [])
        # The last request on each connection crosses the end of the window.
        if not count or len(events) != warm + count + 1:
            raise ValueError(("unmatched socket trace", port, warm, count, len(events)))
        for i in range(count):
            start, elapsed = struct.unpack_from("<2Q", client, offset + i * 16)
            first = struct.unpack_from("<Q", client, offset + count * 16 + i * 8)[0]
            poll, begin, read, decoded, wrote = events[warm + i]
            stop = start + elapsed
            if not start <= poll <= begin <= read <= decoded <= wrote or not decoded <= first <= stop or not elapsed:
                raise ValueError(("invalid timing order", start, events[warm + i], first, stop))
            # The client can observe a byte before the worker returns from
            # write(). End the write phase there to avoid double counting.
            end = min(wrote, first)
            yield (elapsed, wrote > first, poll - start, begin - poll, read - begin,
                   decoded - read, end - decoded, first - end, stop - first)
        offset += 24 * count
    if offset != len(client):
        raise ValueError("extra client trace bytes")


def summarize(rows):
    sums = {name: sum(r[i] for r in rows) for i, name in enumerate(STAGES, 2)}
    total = sum(r[0] for r in rows)
    if total != sum(sums.values()):
        raise ValueError("stage durations do not sum to request time")
    return dict(count=len(rows), total_ns=total, clipped=sum(r[1] for r in rows), stages_ns=sums)


def trial(exe, client, args):
    with subprocess.Popen(["taskset", "-c", args.cpu, exe, "json"], stdout=subprocess.PIPE) as p:
        try:
            cfg = dict(Port=int(p.stdout.readline()), Clients=args.clients, Trace=True, Phases=True, Meter=False, ReuseBody=False,
                       Cases=workload(), WarmMS=args.warm_ms, MeasureMS=args.measure_ms)
            spans = subprocess.check_output(["taskset", "-c", args.clients_cpu, client],
                                            input=json.dumps(cfg).encode(),
                                            timeout=15 + (args.warm_ms + args.measure_ms) / 1000)
            events = p.communicate(timeout=15)[0]
            if p.returncode:
                raise ValueError("worker failed")
        finally:
            if p.poll() is None:
                p.kill()
    return percentiles(join(spans, events, args.clients))


def percentiles(samples):
    rows = sorted(samples, key=lambda r: r[0])
    if not rows:
        raise ValueError("empty phase trace")
    p99 = rows[99 * len(rows) // 100][0]
    p999 = rows[999 * len(rows) // 1000][0]
    return dict(all=summarize(rows), tail=summarize([r for r in rows if r[0] >= p99]),
                tail999=summarize([r for r in rows if r[0] >= p999]),
                p50_us=rows[len(rows)//2][0]/1000, p99_us=p99/1000, p999_us=p999/1000)


def schedule(rounds, both):
    if rounds < 1 or (both and rounds % 2):
        raise ValueError("use positive rounds and an even count for paired clients")
    for i in range(rounds):
        for name in (DRIVERS if i % 2 == 0 else DRIVERS[::-1]) if both else ("Go",):
            yield i + 1, name


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=128)
    parser.add_argument("--cpu", default="5")
    parser.add_argument("--clients-cpu", default="8-13")
    parser.add_argument("--warm-ms", type=int, default=300)
    parser.add_argument("--measure-ms", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--both", action="store_true", help="alternate Go and Rust in each round")
    parser.add_argument("--rason", action="store_true", help="instrument the Rason example")
    parser.add_argument("--binary", type=Path, help="reuse an instrumented probe")
    parser.add_argument("--save", type=Path, help="save the instrumented probe for more trials")
    args = parser.parse_args()
    if min(args.clients, args.rounds, args.measure_ms) < 1 or args.warm_ms < 0:
        parser.error("invalid client count, trial count or duration")
    orders = list(schedule(args.rounds, args.both))
    with tempfile.TemporaryDirectory() as temp:
        exe = args.binary or Path(temp) / "probe"
        if not args.binary:
            build(exe, args.rason)
        if args.save:
            install(exe, args.save)
        report = dict(revision=git("rev-parse", "HEAD"), sha256=sha256(exe.read_bytes()).hexdigest(),
                      options=vars(args), trials=[])
        with load_client() as client:
            commands = {"Go": [client]}
            if args.both:
                commands["Rust"] = [RUST]
            report["clients_sha256"] = executables(commands)
            for number, name in orders:
                load = os.getloadavg()[0]
                row = trial(exe, commands[name][0], args)
                report["trials"].append(dict(round=number, client=name, load1=load, **row))
                print(number, name, row, flush=True)
            if report["clients_sha256"] != executables(commands) or report["sha256"] != sha256(exe.read_bytes()).hexdigest():
                raise ValueError("probe or client changed during the run")
        if args.out:
            args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
