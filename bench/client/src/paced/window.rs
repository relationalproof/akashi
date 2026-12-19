// One FIFO per socket. A completion returns one credit immediately, without
// waiting for the rest of a batch or delaying a request to fill a batch.
use super::{Arrival, Sample, case_index};
use crate::{Case, frame, invalid};
use std::collections::VecDeque;
use std::io;
use std::time::Instant;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::mpsc::UnboundedReceiver;

struct Pending {
    arrival: Arrival,
    case: usize,
    available: Instant,
    sent: Instant,
}

pub(super) async fn drain(
    mut stream: TcpStream,
    mut rx: UnboundedReceiver<Arrival>,
    cases: &[(String, Case)],
    clients: usize,
    rotate: bool,
    depth: usize,
    samples: &mut Vec<Sample>,
) -> io::Result<Vec<usize>> {
    let mut pending = VecDeque::with_capacity(depth);
    let mut occupancy = vec![0; depth];
    // The k-th request needs the completion of k - depth, even if it
    // arrived during warmup. Earlier requests get an initial free slot.
    let mut credits = VecDeque::from(vec![None; depth]);
    let mut buf = vec![0; 8192];
    let mut used = 0;
    let mut open = true;
    while open || !pending.is_empty() {
        tokio::select! {
            // Prefer a due write when both operations are ready. Reading
            // becomes mandatory once every slot has been used.
            biased;
            item = rx.recv(), if open && !credits.is_empty() => {
                let Some(arrival) = item else {
                    open = false;
                    continue;
                };
                let case = case_index(arrival.index, clients, cases.len(), rotate);
                let available = credits.pop_front().unwrap()
                    .map_or(arrival.released, |done: Instant| done.max(arrival.released));
                if arrival.measured {
                    occupancy[pending.len()] += 1;
                }
                let sent = Instant::now();
                stream.write_all(cases[case].0.as_bytes()).await?;
                pending.push_back(Pending { arrival, case, available, sent });
            }
            n = stream.read(&mut buf[used..]), if !pending.is_empty() => {
                let n = n?;
                if n == 0 {
                    return Err(invalid("incomplete paced pipeline"));
                }
                used += n;
                let mut start = 0;
                while start < used {
                    if pending.is_empty() {
                        return Err(invalid("unexpected bytes after paced pipeline"));
                    }
                    let Some((status, head, end)) = frame(&buf[start..used])? else { break };
                    if start + end > used {
                        break;
                    }
                    let done = Instant::now();
                    let p = pending.pop_front().unwrap();
                    let expected = &cases[p.case].1;
                    if status != expected.status || &buf[start+head..start+end] != expected.body.as_bytes() {
                        return Err(invalid("wrong or reordered paced response"));
                    }
                    credits.push_back(Some(done));
                    if p.arrival.measured {
                        samples.push(Sample { due: p.arrival.due, released: p.arrival.released,
                                              available: p.available, sent: p.sent, done });
                    }
                    start += end;
                }
                buf.copy_within(start..used, 0);
                used -= start;
                if used == buf.len() {
                    return Err(invalid("paced response header too long"));
                }
            }
        }
    }
    Ok(occupancy)
}
