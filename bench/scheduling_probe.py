"""Count epoll batch sizes and stable partitions in a separate single-worker build."""
import argparse
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
from types import SimpleNamespace

from batches import install
from fairness import configuration
from fairness_build import prepare
from fragments import BAZEL, ROOT, git
from pipeline import hashes, load_batches
from placement import topology
from posts import workload


def instrument(source):
    def insert(before, code):
        nonlocal source
        if source.count(before) != 1:
            raise ValueError(f"expected one probe site for {before}")
        source = source.replace(before, code + before)

    insert("    let mut swept", """    let mut live = 0usize;
    let mut opened = 0usize;
    let mut polls = [0usize; BATCH + 1];
    let mut deferred = [0usize; BATCH + 1];
    let mut changed = [0usize; BATCH + 1];
""")
    insert("        let mut pending", "        let mut reordered = false;\n")
    # Only a non-deferred event after a deferred one changes service order.
    insert("                key\n            } else {", "                if pending > 0 { reordered = true; }\n")
    insert("                    slots[key] = Some(Client {", """                    live += 1;
                    opened += 1;
""")
    close = "Ok(Activity::Close) | Err(_) => *slot = None,"
    if source.count(close) != 1:
        raise ValueError("unexpected client close site")
    source = source.replace(close, """Ok(Activity::Close) => { live -= 1; *slot = None; }
                    Err(e) => return Err(e),""")
    insert("        // Timestamp successful", """        polls[count] += 1;
        deferred[count] += pending;
        if reordered { changed[count] += 1; }
        if live == 0 && opened > 0 {
            println!("{opened}");
            for n in 0..polls.len() {
                if polls[n] > 0 {
                    println!("{} {} {} {}", n, polls[n], deferred[n], changed[n]);
                }
            }
            return Ok(());
        }
""")
    return source


def build(destination):
    with tempfile.TemporaryDirectory(prefix="polls_", dir=ROOT) as temp:
        folder = Path(temp).relative_to(ROOT) / "probe"
        target = prepare(folder, "adaptive")
        runtime = folder / "src/runtime.rt"
        runtime.write_text(instrument(runtime.read_text()))
        subprocess.run([BAZEL, "build", f"//{folder}/{target}"], check=True)
        install(Path("bazel-bin") / folder / target.replace(":", "/"), destination)


def observe(command, core, pool, singles, bursts):
    opts = SimpleNamespace(clients=singles+bursts, clients_cpu=pool)
    with subprocess.Popen(["taskset", "-c", core, *command], stdout=subprocess.PIPE, text=True) as process:
        try:
            if not select.select([process.stdout], [], [], 10)[0]:
                raise TimeoutError("probe did not start")
            port = int(process.stdout.readline())
            sample = load_batches(port, 32, opts, workload(), 1000, singles=singles)
            lines = process.communicate(timeout=10)[0].splitlines()
            if process.returncode != 0 or not lines or int(lines[0]) != opts.clients:
                raise ValueError("incomplete probe")
        finally:
            if process.poll() is None:
                process.kill()
    return dict(core=core, singles=singles, bursts=bursts, count=sample["count"],
                histogram=[list(map(int, line.split())) for line in lines[1:]])


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--timing", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    timing = json.loads(args.timing.read_text())
    groups = timing["groups"]
    if not timing.get("adaptive") or timing["cores"] != topology(groups):
        raise ValueError("expected matching adaptive scheduling trials")
    args.bin.mkdir(parents=True, exist_ok=True)
    binary = args.bin / "poll_probe"
    build(binary)
    command = [str(binary.resolve()), "json"]
    ids = hashes({"probe": command})
    if ids["Rust"] != timing["sha256"]["Rust"] or ids["probe"] in timing["sha256"].values():
        raise ValueError("expected the same client and a separate probe")
    data = dict(revision=git("rev-parse", "HEAD"), groups=groups, sha256=ids, observations=[])
    for a, b in configuration(True)[1]:
        for core, pool in groups:
            row = observe(command, core, pool, a, b)
            data["observations"].append(row)
            print(core, a, b, row["count"], flush=True)
    if ids != hashes({"probe": command}):
        raise ValueError("probe or client changed")
    args.out.write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
