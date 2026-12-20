"""Record callback CPU or a wall-clock epoll timeline in disposable servers."""
import argparse
import os
from pathlib import Path

from fragments import ROOT
from turn_build import build


def instrument(source, *, timeline=False, receive=False):
    timeline = timeline or receive
    def patch(old, new):
        nonlocal source
        if source.count(old) != 1:
            raise ValueError(f"missing or ambiguous callback site: {old}")
        source = source.replace(old, new)

    if timeline:
        patch("struct Client {", """fn stamp() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos() as u64
}

struct Client {
    id: usize,""")
    else:
        cpu = Path("bench/measure.rt").read_text().split("fn cpu_ns()", 1)[1].split("fn measure(", 1)[0]
        patch("struct Client {", "fn cpu_ns()" + cpu + "struct Client {\n    id: usize,")
    patch("    let mut swept", """    let mut opened = 0usize;
    let mut live = 0usize;
    let mut poll = 0u64;
    let mut log: Vec<[u64; 8]> = Vec::with_capacity(500000);
    let mut swept""")
    patch("slots[key] = Some(Client {", """live += 1;
                    opened += 1;
                    slots[key] = Some(Client {
                        id: opened - 1,""")
    if timeline:
        patch("let mut poll = 0u64;", "")
        patch("id: opened - 1,", "id: stream.peer_addr()?.port() as usize,")
        patch("let count = linux::epoll_wait", "let wait = stamp();\n        let count = linux::epoll_wait")
        patch("if count == -4", "let returned = stamp();\n        if count == -4")
        patch("let result = client.ready", "let start = stamp();\n                let result = client.ready")
        patch("                match result {", """                let end = stamp();
                let more = matches!(&result, Ok(Activity::More(_)));
                log.push([client.id as u64, wait, returned, start, end,
                    offset as u64, requests as u64, more as u64]);
                match result {""")
    else:
        patch("        if count == -4", """        let returned = Instant::now();
        poll += 1;
        if count == -4""")
        patch("                let result = client.ready", """                let start = Instant::now();
                let before = cpu_ns();
                let result = client.ready""")
        patch("                match result {", """                let cpu = cpu_ns() - before;
                let elapsed = start.elapsed().as_nanos() as u64;
                let more = matches!(&result, Ok(Activity::More(_)));
                log.push([poll, client.id as u64, offset as u64, requests as u64,
                    start.duration_since(returned).as_nanos() as u64, elapsed, cpu, more as u64]);
                match result {""")
    patch("Ok(Activity::Close) | Err(_) => *slot = None,", """Ok(Activity::Close) => { live -= 1; *slot = None; }
                    Err(e) => return Err(e),""")
    patch("        // Timestamp successful", """        if live == 0 && opened > 0 {
            let mut bytes = Vec::with_capacity(log.len() * 64 + 8);
            bytes.extend_from_slice(&(opened as u64).to_le_bytes());
            for row in log {
                for value in row { bytes.extend_from_slice(&value.to_le_bytes()); }
            }
            io::stdout().write_all(&bytes)?;
            return Ok(());
        }
        // Timestamp successful""")
    if receive:
        # The write can happen before or after the client first parks.
        # Record the first attempt even if it has to be retried.
        patch("id: usize,", "id: usize,\n    write_start: u64,")
        patch("id: stream.peer_addr()?.port() as usize,", "id: stream.peer_addr()?.port() as usize, write_start: 0,")
        patch("let start = stamp();", "client.write_start = 0;\n                let start = stamp();")
        patch("match self.stream.write", """if self.write_start == 0 { self.write_start = stamp(); }
            match self.stream.write""")
        patch("Vec<[u64; 8]>", "Vec<[u64; 9]>")
        patch("more as u64]);", "more as u64, client.write_start]);")
        patch("log.len() * 64", "log.len() * 72")
    return source


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--timeline", action="store_true", help="record epoll times and TCP peer ports")
    parser.add_argument("--receive", action="store_true", help="include first write attempt on each callback")
    args = parser.parse_args()
    build(args.bin, lambda source: instrument(source, timeline=args.timeline, receive=args.receive))
