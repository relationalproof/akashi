"""Build two disposable, single-worker HTTP probes. Leave timing builds intact."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from batches import copy_cli, install
from fragments import BAZEL, ROOT
from phases import instrument, rason_target


def replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"unexpected probe site {old}")
    return source.replace(old, new)


def akashi(folder, out):
    copy_cli(folder)
    runtime = folder / "src/runtime.rt"
    source = instrument(runtime.read_text(), paced=True, send="stream")
    source = replace(source, "fn stamp()", """use std::sync::atomic::AtomicU64;
pub(crate) static ROUTE: AtomicU64 = AtomicU64::new(0);
pub(crate) static JSON: AtomicU64 = AtomicU64::new(0);
pub(crate) static ENCODED: AtomicU64 = AtomicU64::new(0);
pub(crate) fn stamp()""")
    source = replace(source, "wait, poll, begin, read, decoded, entered, returned, stamp(), stamp(), self.sent as u64",
                     """begin, read, ROUTE.load(Ordering::Relaxed),
            JSON.load(Ordering::Relaxed), ENCODED.load(Ordering::Relaxed), entered, returned""")
    source = replace(source, "assert_eq!(used, n);", "assert_eq!(used, n); assert_eq!(n, 1152);")
    runtime.write_text(source.replace("[u64; 11]", "[u64; 8]").replace("log.len() * 88", "log.len() * 64"))
    app = folder / "src/app.rt"
    source = replace(app.read_text(), "let hit = router::grouped", """use crate::runtime::{stamp, ROUTE, JSON, ENCODED};
        ROUTE.store(stamp(), std::sync::atomic::Ordering::Relaxed);
        let hit = router::grouped""")
    app.write_text(replace(source, "return send(&context, JsonOutput(wire)).0;", """
                JSON.store(stamp(), std::sync::atomic::Ordering::Relaxed);
                let reply = send(&context, JsonOutput(wire)).0;
                ENCODED.store(stamp(), std::sync::atomic::Ordering::Relaxed);
                return reply;"""))
    target = rason_target(folder)
    subprocess.run([BAZEL, "build", f"//{folder}/{target}"], check=True)
    install(Path("bazel-bin") / folder / target.replace(":", "/"), out / "Akashi")


def ohkami(folder, out):
    cargo = os.environ.get("CARGO", "cargo")
    source = Path("bench/rust")
    meta = subprocess.check_output([cargo, "metadata", "--locked", "--offline", "--format-version=1",
                                    "--filter-platform", "x86_64-unknown-linux-gnu",
                                    "--manifest-path", source / "Cargo.toml"])
    dependency, = (p for p in json.loads(meta)["packages"] if p["name"] == "ohkami")
    crate = folder / "ohkami"
    shutil.copytree(Path(dependency["manifest_path"]).parent, crate)
    app = folder / "app"
    shutil.copytree(source / "src", app / "src")
    shutil.copy(source / "Cargo.lock", app)
    manifest = app / "Cargo.toml"
    manifest.write_text((source / "Cargo.toml").read_text() + '\n[patch.crates-io]\nohkami = { path = "../ohkami" }\n')
    lib = crate / "src/lib.rs"
    lib.write_text(lib.read_text() + "\n#[doc(hidden)] pub mod probe;\n")
    shutil.copy("bench/duel_probe.rs", crate / "src/probe.rs")
    # Record the successful read poll only. An async read can start waiting
    # well before the client sends. Require a single full read and write.
    conn = crate / "src/session/connection.rs"
    tokio, futures = conn.read_text().split('#[cfg(feature = "__io_futures__")]')
    text = replace(tokio, "Self::Tcp(stream) => std::pin::Pin::new(stream).poll_read(cx, buf),",
                   """Self::Tcp(stream) => {
                    let n = buf.filled().len();
                    let start = crate::probe::stamp();
                    let result = std::pin::Pin::new(stream).poll_read(cx, buf);
                    let end = crate::probe::stamp();
                    if buf.filled().len() != n {
                        assert_eq!(buf.filled().len() - n, 1152);
                        crate::probe::read(start, end);
                    }
                    result
                },""")
    conn.write_text(replace(text, "Self::Tcp(stream) => std::pin::Pin::new(stream).poll_write(cx, buf),",
                            """Self::Tcp(stream) => {
                    crate::probe::mark(6);
                    let result = std::pin::Pin::new(stream).poll_write(cx, buf);
                    crate::probe::mark(7);
                    assert!(matches!(result, std::task::Poll::Ready(Ok(n)) if n == buf.len()));
                    result
                },""") + '#[cfg(feature = "__io_futures__")]' + futures)
    session = crate / "src/session/mod.rs"
    text = replace(session.read_text(), "let mut req = Request::uninit", """let Connection::Tcp(stream) = &self.connection;
        let port = stream.peer_addr().unwrap().port();
        let mut req = Request::uninit""")
    text = replace(text, "let res = match catch_unwind", "crate::probe::mark(3);\n                        let res = match catch_unwind")
    text = replace(text, "if !upgrade.is_none()", "crate::probe::save(port);\n                        if !upgrade.is_none()")
    session.write_text(replace(text, "        match upgrade {", "        crate::probe::close();\n        match upgrade {"))
    handler = app / "src/bin/akashi-ohkami.rs"
    text = replace(handler.read_text(), "let body = Json", "ohkami::probe::mark(4);\n    let body = Json")
    text = replace(text, "match create_post", "let reply = match create_post")
    handler.write_text(replace(text, "    }\n}", "    };\n    ohkami::probe::mark(5);\n    reply\n}"))
    subprocess.run([cargo, "build", "--release", "--offline", "--manifest-path", manifest,
                    "--target-dir", out / "target", "--bin", "akashi-ohkami"], check=True)
    install(out / "target/release/akashi-ohkami", out / "Ohkami")


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    args = parser.parse_args()
    args.bin.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="duel_", dir=ROOT) as tmp:
        akashi(Path(tmp).relative_to(ROOT) / "probe", args.bin)
        ohkami(Path(tmp), args.bin.resolve())
