// Closed-loop HTTP/1.1 bursts. Each connection sends the full batch before
// reading responses and checks FIFO order before starting the next batch.
mod mixed;
#[cfg(target_os = "linux")]
pub(super) mod native;
#[cfg(target_os = "linux")]
mod placement;
#[cfg(target_os = "linux")]
mod receive_probe;

use super::{Case, Config, frame, invalid};
use serde_json::json;
use std::io;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::{Barrier, watch};

// All three I/O drivers advance the same framing and FIFO checks on each read.
#[derive(Default)]
struct Replies {
    offset: usize,
    checked: usize,
}

impl Replies {
    fn complete(
        &mut self,
        bytes: &[u8],
        cases: &[Case],
        first: usize,
        depth: usize,
    ) -> io::Result<bool> {
        while self.checked < depth {
            let remaining = &bytes[self.offset..];
            let Some((status, head, end)) = frame(remaining)? else {
                if remaining.len() >= 8192 {
                    return Err(invalid("response header too long"));
                }
                return Ok(false);
            };
            if remaining.len() < end {
                return Ok(false);
            }
            let case = &cases[(first + self.checked) % cases.len()];
            if status != case.status || &remaining[head..end] != case.body.as_bytes() {
                return Err(invalid("wrong or reordered pipeline response"));
            }
            self.offset += end;
            self.checked += 1;
        }
        if self.offset != bytes.len() {
            return Err(invalid("unexpected bytes after batch"));
        }
        Ok(true)
    }
}

async fn receive(
    reader: &mut (impl AsyncRead + Unpin),
    buf: &mut [u8],
    cases: &[Case],
    first: usize,
    depth: usize,
) -> io::Result<()> {
    let mut replies = Replies::default();
    let mut used = 0;
    loop {
        let n = reader.read(&mut buf[used..]).await?;
        if n == 0 {
            return Err(invalid("incomplete pipeline"));
        }
        used += n;
        if replies.complete(&buf[..used], cases, first, depth)? {
            return Ok(());
        }
    }
}

// Attribute the entire validated batch to its completion time. The last
// partial second and any drain are reported separately.
fn record(seconds: &mut [usize], elapsed: Duration, depth: usize) {
    if let Some(count) = seconds.get_mut(elapsed.as_secs() as usize) {
        *count += depth;
    }
}

// The first burst after four singles tests a cold budget. The second
// burst tests reuse. Finish every six-step cycle before draining.
const CYCLE: [usize; 6] = [32, 32, 1, 1, 1, 1];

// Closed-loop latency belongs to one connection class. Mixing samples
// would weight the two kinds of sockets by how often each can run.
#[derive(Default)]
struct Cohort {
    samples: Vec<u64>,
    batches: Vec<usize>,
}

impl Cohort {
    fn add(&mut self, mut times: Vec<u64>) {
        self.batches.push(times.len());
        self.samples.append(&mut times);
    }

    fn summary(mut self, width: usize) -> serde_json::Value {
        let n = self.samples.len();
        if n == 0 {
            return serde_json::Value::Null;
        }
        self.samples.sort_unstable();
        serde_json::json!({
            "depth":width, "count":n*width, "socket_batches":self.batches,
            "p50_ns":self.samples[n/2], "p99_ns":self.samples[99*n/100],
            "p999_ns":self.samples[999*n/1000], "max_ns":self.samples[n-1]
        })
    }
}

fn requests(cases: &[Case], port: u16, depth: usize) -> (Arc<Vec<String>>, Arc<Vec<String>>) {
    let wires: Arc<Vec<String>> = Arc::new(
        (0..cases.len())
            .map(|offset| {
                (0..depth)
                    .map(|i| cases[(offset + i) % cases.len()].wire(port))
                    .collect()
            })
            .collect(),
    );
    let singles: Arc<Vec<String>> = Arc::new(cases.iter().map(|c| c.wire(port)).collect());
    (singles, wires)
}

pub(super) async fn run(cfg: Config, depth: usize) -> io::Result<()> {
    if !(1..=64).contains(&depth)
        || cfg.rate.is_some()
        || (cfg.trace && cfg.batch_percent.is_none())
        || cfg.warm_ms != 0
    {
        return Err(invalid(
            "pipeline mode requires depth 1..64 and separate warmup",
        ));
    }
    let cases = Arc::new(cfg.cases);
    let (singles, wires) = requests(&cases, cfg.port, depth);
    if let Some(percent) = cfg.batch_percent {
        if cfg.trace {
            return mixed::run::<true>(
                cfg.port,
                cfg.clients,
                cfg.measure_ms,
                depth,
                percent,
                cfg.receive_trace,
                cfg.pin_workers,
                cases,
                singles,
                wires,
            )
            .await;
        }
        return mixed::run::<false>(
            cfg.port,
            cfg.clients,
            cfg.measure_ms,
            depth,
            percent,
            false,
            cfg.pin_workers,
            cases,
            singles,
            wires,
        )
        .await;
    }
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
        let singles = singles.clone();
        let width = if id < cfg.pipeline_singles.unwrap_or(0) {
            1
        } else {
            depth
        };
        tasks.push(tokio::spawn(async move {
            let mut buf = vec![0; 8192 * width];
            let mut samples = Vec::new();
            let mut windows = vec![0; full];
            ready.wait().await;
            clock.changed().await.unwrap();
            let start = *clock.borrow();
            let end = start + duration;
            let mut first = id % cases.len();
            let mut phase = 0;
            loop {
                let width = if cfg.pipeline_cycle {
                    CYCLE[phase]
                } else {
                    width
                };
                let wire = if width == 1 {
                    &singles[first]
                } else {
                    &wires[first]
                };
                let sent = Instant::now();
                stream.write_all(wire.as_bytes()).await?;
                receive(&mut stream, &mut buf, &cases, first, width).await?;
                let done = Instant::now();
                record(&mut windows, done - start, width);
                samples.push((done - sent).as_nanos() as u64);
                first = (first + width) % cases.len();
                if cfg.pipeline_cycle {
                    phase = (phase + 1) % CYCLE.len();
                }
                // Include the drain and finish a whole case cycle per socket.
                if done >= end && phase == 0 && first == id % cases.len() {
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
    let mut cohorts = [Cohort::default(), Cohort::default()];
    for (id, task) in tasks.into_iter().enumerate() {
        let (mut times, done, windows) = task.await??;
        for (total, count) in seconds.iter_mut().zip(windows) {
            *total += count;
        }
        last = last.max(done);
        if let Some(split) = cfg.pipeline_singles {
            cohorts[usize::from(id >= split)].add(times);
            continue;
        }
        low = low.min(times.len());
        high = high.max(times.len());
        samples.append(&mut times);
    }
    if cfg.pipeline_singles.is_some() {
        let [single, burst] = cohorts;
        let count = single.samples.len() + burst.samples.len() * depth;
        let result = json!({
            "count":count, "seconds":seconds, "outside_seconds":count-seconds.iter().sum::<usize>(),
            "elapsed_ns":(last-start).as_nanos() as u64,
            "single":single.summary(1), "burst":burst.summary(depth)
        });
        println!("{result}");
        return Ok(());
    }
    let n = samples.len();
    if cfg.pipeline_cycle {
        let cycles = n / CYCLE.len();
        let count = cycles * CYCLE.iter().sum::<usize>();
        let mut p99 = Vec::new();
        for i in 0..CYCLE.len() {
            let mut step: Vec<_> = samples[i..].iter().copied().step_by(CYCLE.len()).collect();
            step.sort_unstable();
            p99.push(step[99 * cycles / 100]);
        }
        let result = json!({"count":count, "cycles":cycles, "widths":CYCLE, "step_p99_ns":p99,
            "min_cycles":low/CYCLE.len(), "max_cycles":high/CYCLE.len(),
            "seconds":seconds, "outside_seconds":count-seconds.iter().sum::<usize>(),
            "elapsed_ns": (last-start).as_nanos() as u64});
        println!("{result}");
        return Ok(());
    }
    samples.sort_unstable();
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
    fn cohort_tail_and_per_connection_progress() {
        let mut group = Cohort::default();
        assert!(Cohort::default().summary(32).is_null());
        group.add((1..=995).rev().collect());
        group.add((996..=1000).collect());
        let summary = group.summary(32);
        assert_eq!(summary["count"], 32000);
        assert_eq!(summary["socket_batches"], json!([995, 5]));
        assert_eq!(summary["p50_ns"], 501);
        assert_eq!(summary["p99_ns"], 991);
        assert_eq!(summary["p999_ns"], 1000);
    }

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
