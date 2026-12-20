// Choose the fraction of logical requests sent in full writes. Every socket
// completes whole periods, including the part after the measurement deadline.
use super::{Case, Cohort, receive, record};
use crate::realtime_ns;
use std::io;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::AsyncWriteExt;
use tokio::net::TcpStream;
use tokio::sync::{Barrier, watch};

pub(super) fn period(percent: usize, depth: usize) -> Vec<bool> {
    let full = percent;
    let total = full + (100 - percent) * depth;
    let mut credit = 0;
    let mut cycle = Vec::new();
    loop {
        credit += full;
        cycle.push(credit >= total);
        credit %= total;
        if credit == 0 {
            return cycle;
        }
    }
}

pub(super) struct Summary {
    seconds: Vec<usize>,
    last: Instant,
    cohorts: [Cohort; 2],
}

impl Summary {
    pub(super) fn new(start: Instant, full: usize) -> Self {
        Self {
            seconds: vec![0; full],
            last: start,
            cohorts: Default::default(),
        }
    }

    pub(super) fn add(&mut self, samples: [Vec<u64>; 2], windows: Vec<usize>, done: Instant) {
        for (class, times) in self.cohorts.iter_mut().zip(samples) {
            class.add(times);
        }
        for (total, n) in self.seconds.iter_mut().zip(windows) {
            *total += n;
        }
        self.last = self.last.max(done);
    }

    pub(super) fn finish(self, start: Instant, percent: usize, depth: usize) -> serde_json::Value {
        let [single, batch] = self.cohorts;
        let count = single.samples.len() + batch.samples.len() * depth;
        let seconds = self.seconds;
        serde_json::json!({
            "percent":percent, "count":count, "seconds":seconds,
            "outside_seconds":count-seconds.iter().sum::<usize>(),
            "elapsed_ns":(self.last-start).as_nanos() as u64,
            "single":single.summary(1), "batch":batch.summary(depth)
        })
    }
}

pub(super) async fn run<const TRACE: bool>(
    port: u16,
    clients: usize,
    measure_ms: u64,
    depth: usize,
    percent: usize,
    receive_trace: bool,
    pin_workers: Option<bool>,
    cases: Arc<Vec<Case>>,
    singles: Arc<Vec<String>>,
    batches: Arc<Vec<String>>,
) -> io::Result<()> {
    let cycle = period(percent, depth);
    let ready = Arc::new(Barrier::new(clients + 1));
    let (gate, clock) = watch::channel(Instant::now());
    let duration = Duration::from_millis(measure_ms);
    let full_seconds = duration.as_secs() as usize;
    let mut tasks = Vec::new();
    for id in 0..clients {
        let mut stream = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, port)).await?;
        stream.set_nodelay(true)?;
        #[cfg(target_os = "linux")]
        if receive_trace {
            super::receive_probe::enable(&stream)?;
        }
        let (cases, singles, batches) = (cases.clone(), singles.clone(), batches.clone());
        let (ready, mut clock) = (ready.clone(), clock.clone());
        let mut cycle = cycle.clone();
        let shift = id * cycle.len() / clients;
        cycle.rotate_left(shift);
        tasks.push(tokio::spawn(async move {
            let mut buf = vec![0; 8192 * depth];
            let local = if TRACE {
                stream.local_addr()?.port()
            } else {
                0
            };
            let mut spans = Vec::new();
            let mut reads: Vec<[u64; 7]> = Vec::new();
            let mut samples = [Vec::new(), Vec::new()];
            let mut windows = vec![0; full_seconds];
            let mut first = id % cases.len();
            ready.wait().await;
            clock
                .changed()
                .await
                .map_err(|_| crate::invalid("load gate closed"))?;
            let start = *clock.borrow();
            let end = start + duration;
            let mut done = start;
            while done < end {
                for &batch in &cycle {
                    let (width, wire) = if batch {
                        (depth, &batches[first])
                    } else {
                        (1, &singles[first])
                    };
                    let sent = Instant::now();
                    let begin = if TRACE && !batch { realtime_ns() } else { 0 };
                    stream.write_all(wire.as_bytes()).await?;
                    if TRACE && receive_trace && !batch {
                        #[cfg(target_os = "linux")]
                        {
                            let mut reader = super::receive_probe::Reader::new(&stream);
                            receive(&mut reader, &mut buf, &cases, first, width).await?;
                            spans.push([begin, realtime_ns()]);
                            reads.push(reader.marks());
                        }
                    } else {
                        receive(&mut stream, &mut buf, &cases, first, width).await?;
                        if TRACE && !batch {
                            spans.push([begin, realtime_ns()]);
                        }
                    }
                    done = Instant::now();
                    record(&mut windows, done - start, width);
                    samples[usize::from(batch)].push((done - sent).as_nanos() as u64);
                    first = (first + width) % cases.len();
                }
            }
            Ok::<_, io::Error>((samples, windows, done, local, spans, reads))
        }));
    }
    ready.wait().await;
    #[cfg(target_os = "linux")]
    let workers = pin_workers.map(super::placement::prepare).transpose()?;
    let start = Instant::now();
    gate.send(start).unwrap();
    let mut summary = Summary::new(start, full_seconds);
    let mut timeline = Vec::new();
    let mut receipts = Vec::new();
    for task in tasks {
        let (samples, windows, done, port, spans, reads) = task.await??;
        if receive_trace {
            receipts.push((port, reads));
        }
        if TRACE {
            timeline.push((port, spans));
        }
        summary.add(samples, windows, done);
    }
    #[cfg(target_os = "linux")]
    let placement = workers.map(super::placement::finish).transpose()?;
    let mut result = summary.finish(start, percent, depth);
    #[cfg(target_os = "linux")]
    if let Some(placement) = placement {
        result["placement"] = placement;
    }
    if TRACE {
        result["timeline"] = serde_json::to_value(timeline)?;
    }
    if receive_trace {
        result["reads"] = serde_json::to_value(receipts)?;
    }
    println!("{result}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::period;

    #[test]
    fn all_shares_are_exact_and_evenly_spaced() {
        for depth in [2, 8, 32, 64] {
            for percent in 0..=100 {
                let cycle = period(percent, depth);
                let batches = cycle.iter().filter(|&&full| full).count();
                let requests = batches * depth + cycle.len() - batches;
                assert_eq!(100 * batches * depth, percent * requests);
                let mut sent = 0;
                for (i, &full) in cycle.iter().enumerate() {
                    sent += usize::from(full);
                    assert_eq!(sent, (i + 1) * batches / cycle.len());
                }
            }
        }
        assert_eq!(period(0, 8), [false]);
        assert_eq!(period(100, 8), [true]);
        assert_eq!(
            period(50, 8),
            [false, false, false, false, false, false, false, false, true]
        );
    }
}
