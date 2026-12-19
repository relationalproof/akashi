// Closed-loop HTTP/1.1 bursts. Each connection sends the full batch before
// reading responses and checks FIFO order before starting the next batch.
use super::{Case, Config, frame, invalid};
use serde_json::json;
use std::io;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::{Barrier, watch};

async fn receive(
    reader: &mut (impl AsyncRead + Unpin),
    buf: &mut [u8],
    cases: &[Case],
    first: usize,
    depth: usize,
) -> io::Result<()> {
    let (mut start, mut used) = (0, 0);
    for i in 0..depth {
        let (status, head, end) = loop {
            if let Some(frame) = frame(&buf[start..used])? {
                break frame;
            }
            if used - start >= 8192 {
                return Err(invalid("response header too long"));
            }
            let n = reader.read(&mut buf[used..]).await?;
            if n == 0 {
                return Err(invalid("incomplete pipeline"));
            }
            used += n;
        };
        if used < start + end {
            reader.read_exact(&mut buf[used..start + end]).await?;
            used = start + end;
        }
        let case = &cases[(first + i) % cases.len()];
        if status != case.status || &buf[start + head..start + end] != case.body.as_bytes() {
            return Err(invalid("wrong or reordered pipeline response"));
        }
        start += end;
    }
    if used != start {
        return Err(invalid("unexpected bytes after batch"));
    }
    Ok(())
}

// Attribute the entire validated batch to its completion time. The last
// partial second and any drain are reported separately.
fn record(seconds: &mut [usize], elapsed: Duration, depth: usize) {
    if let Some(count) = seconds.get_mut(elapsed.as_secs() as usize) {
        *count += depth;
    }
}

pub(super) async fn run(cfg: Config, depth: usize) -> io::Result<()> {
    if !(1..=64).contains(&depth) || cfg.rate.is_some() || cfg.trace || cfg.warm_ms != 0 {
        return Err(invalid(
            "pipeline mode requires depth 1..64 and separate warmup",
        ));
    }
    let cases = Arc::new(cfg.cases);
    let wires: Arc<Vec<String>> = Arc::new(
        (0..cases.len())
            .map(|offset| {
                (0..depth)
                    .map(|i| cases[(offset + i) % cases.len()].wire(cfg.port))
                    .collect()
            })
            .collect(),
    );
    let ready = Arc::new(Barrier::new(cfg.clients + 1));
    let (gate, clock) = watch::channel(Instant::now());
    let duration = Duration::from_millis(cfg.measure_ms);
    let full = duration.as_secs() as usize;
    let mut tasks = Vec::new();
    for id in 0..cfg.clients {
        let mut stream = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, cfg.port)).await?;
        stream.set_nodelay(true)?;
        let (cases, wires, ready, mut clock) =
            (cases.clone(), wires.clone(), ready.clone(), clock.clone());
        tasks.push(tokio::spawn(async move {
            let mut buf = vec![0; 8192 * depth];
            let mut samples = Vec::new();
            let mut windows = vec![0; full];
            ready.wait().await;
            clock.changed().await.unwrap();
            let start = *clock.borrow();
            let end = start + duration;
            let mut first = id % cases.len();
            loop {
                let sent = Instant::now();
                stream.write_all(wires[first].as_bytes()).await?;
                receive(&mut stream, &mut buf, &cases, first, depth).await?;
                let done = Instant::now();
                record(&mut windows, done - start, depth);
                samples.push((done - sent).as_nanos() as u64);
                first = (first + depth) % cases.len();
                // Include the drain and finish a whole case cycle per socket.
                if done >= end && first == id % cases.len() {
                    return Ok::<_, io::Error>((samples, done, windows));
                }
            }
        }));
    }
    ready.wait().await;
    let start = Instant::now();
    gate.send(start).unwrap();
    let mut last = start;
    let mut low = usize::MAX;
    let mut high = 0;
    let mut samples = Vec::new();
    let mut seconds = vec![0; full];
    for task in tasks {
        let (mut times, done, windows) = task.await??;
        for (total, count) in seconds.iter_mut().zip(windows) {
            *total += count;
        }
        last = last.max(done);
        low = low.min(times.len());
        high = high.max(times.len());
        samples.append(&mut times);
    }
    samples.sort_unstable();
    let n = samples.len();
    let result = json!({"count": n*depth, "batches":n, "min_batches":low,"max_batches":high,
        "seconds": seconds, "outside_seconds": n*depth - seconds.iter().sum::<usize>(),
        "elapsed_ns": (last-start).as_nanos() as u64,
        "batch_p50_ns":samples[n/2], "batch_p99_ns":samples[99*n/100]});
    println!("{result}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn full_seconds_exclude_drain() {
        let mut counts = [0; 2];
        for ms in [0, 999, 1000, 2000, 2040] {
            record(&mut counts, Duration::from_millis(ms), 32);
        }
        assert_eq!(counts, [64, 32]);
    }

    fn case(body: &str) -> Case {
        Case {
            path: String::new(),
            payload: String::new(),
            status: 201,
            body: body.into(),
        }
    }

    fn reply(body: &str) -> String {
        format!(
            "HTTP/1.1 201 Created\r\nContent-Length: {}\r\n\r\n{body}",
            body.len()
        )
    }

    #[tokio::test]
    async fn fragmented_and_coalesced() {
        let cases = [case("one"), case("two")];
        let wire = reply("one") + &reply("two");
        for split in 0..=wire.len() {
            let (a, b) = wire.as_bytes().split_at(split);
            receive(&mut a.chain(b), &mut [0; 16384], &cases, 0, 2)
                .await
                .unwrap();
        }
    }

    #[tokio::test]
    async fn rejects_invalid_batches() {
        let cases = [case("one"), case("two")];
        for second in [
            String::new(),
            reply("one"),
            reply("two").replace("201", "400"),
            reply("two") + "extra",
            reply("two").replace("Content-", "Connection: close\r\nContent-"),
            reply("two").replace("Content-", "Content-Length: 3\r\nContent-"),
        ] {
            let wire = reply("one") + &second;
            assert!(
                receive(&mut wire.as_bytes(), &mut [0; 16384], &cases, 0, 2)
                    .await
                    .is_err()
            );
        }
    }
}
