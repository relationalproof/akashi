// The main thread releases work at absolute deadlines, independently of responses.
// Each socket drains its FIFO, including work still pending at the end of the run.
use super::{Config, invalid, response, summarize};
use serde_json::json;
use std::io;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::AsyncWriteExt;
use tokio::net::TcpStream;
use tokio::sync::{Barrier, mpsc};

fn count(rate: u64, ms: u64) -> io::Result<usize> {
    let product = rate
        .checked_mul(ms)
        .ok_or_else(|| invalid("rate overflow"))?;
    if rate == 0 || product % 1000 != 0 || product / 1000 > 10_000_000 {
        return Err(invalid(
            "expected an integral number of arrivals up to 10 million per window",
        ));
    }
    Ok((product / 1000) as usize)
}

fn offset(index: usize, rate: u64) -> Duration {
    Duration::from_nanos(index as u64 * 1_000_000_000 / rate)
}

struct Arrival {
    due: Instant,
    index: usize,
    measured: bool,
}

struct Sample {
    due: Instant,
    sent: Instant,
    done: Instant,
}

pub(super) async fn run(cfg: Config, rate: u64) -> io::Result<()> {
    let warm = count(rate, cfg.warm_ms)?;
    let n = count(rate, cfg.measure_ms)?;
    if cfg.phases || n < cfg.clients {
        return Err(invalid(
            "paced mode requires a measured arrival per connection and no tracing",
        ));
    }
    let cases = Arc::new(
        cfg.cases
            .into_iter()
            .map(|c| (c.wire(cfg.port), c))
            .collect::<Vec<_>>(),
    );
    let ready = Arc::new(Barrier::new(cfg.clients + 1));
    let mut queues = Vec::new();
    let mut tasks = Vec::new();
    for _ in 0..cfg.clients {
        let mut stream = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, cfg.port)).await?;
        stream.set_nodelay(true)?;
        let (tx, mut rx) = mpsc::unbounded_channel::<Arrival>();
        queues.push(tx);
        let ready = ready.clone();
        let cases = cases.clone();
        tasks.push(tokio::spawn(async move {
            let mut buf = vec![0; 8192];
            let mut samples = Vec::with_capacity(n.div_ceil(cfg.clients));
            ready.wait().await;
            while let Some(item) = rx.recv().await {
                let (wire, case) = &cases[item.index % cases.len()];
                let sent = Instant::now();
                stream.write_all(wire.as_bytes()).await?;
                let (status, body) = response(&mut stream, &mut buf, || {}).await?;
                let done = Instant::now();
                if status != case.status || body != case.body.as_bytes() {
                    return Err(invalid("unexpected response status or body"));
                }
                if item.measured {
                    samples.push(Sample {
                        due: item.due,
                        sent,
                        done,
                    });
                }
            }
            Ok::<_, io::Error>(samples)
        }));
    }
    let mut release = Vec::with_capacity(n);
    ready.wait().await;
    let start = Instant::now();
    let end = start + offset(warm + n, rate);
    for index in 0..warm + n {
        let due = start + offset(index, rate);
        while Instant::now() < due {
            std::hint::spin_loop();
        }
        if index >= warm {
            release.push(due.elapsed().as_nanos() as u64);
        }
        if queues[index % cfg.clients]
            .send(Arrival {
                due,
                index,
                measured: index >= warm,
            })
            .is_err()
        {
            break;
        }
    }
    drop(queues);
    let mut samples = Vec::with_capacity(n);
    for task in tasks {
        samples.append(&mut task.await??);
    }
    if samples.len() != n {
        return Err(invalid("incomplete arrival schedule"));
    }
    let duration = Duration::from_millis(cfg.measure_ms);
    let times = |delta: fn(&Sample) -> Duration| {
        samples.iter().map(|s| delta(s).as_nanos() as u64).collect()
    };
    let mut result = summarize(times(|s| s.done - s.due), duration);
    // The scheduled count divided by the window is the offered rate, not throughput.
    result.as_object_mut().unwrap().remove("rps");
    let release = summarize(release, duration);
    let lag = summarize(times(|s| s.sent - s.due), duration);
    let wire = summarize(times(|s| s.done - s.sent), duration);
    for key in ["p50_us", "p99_us", "p999_us"] {
        result[format!("release_{key}")] = release[key].clone();
        result[format!("lag_{key}")] = lag[key].clone();
        result[format!("wire_{key}")] = wire[key].clone();
    }
    result["warm_count"] = json!(warm);
    result["past_end"] = json!(samples.iter().filter(|s| s.done >= end).count());
    let last = samples.iter().map(|s| s.done).max().unwrap();
    result["drain_us"] = json!(last.saturating_duration_since(end).as_secs_f64() * 1e6);
    result["threads"] = json!(tokio::runtime::Handle::current().metrics().num_workers());
    println!("{result}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn absolute_offsets_do_not_accumulate_roundoff() {
        assert_eq!(offset(1, 3), Duration::from_nanos(333_333_333));
        assert_eq!(offset(3, 3), Duration::from_secs(1));
        assert_eq!(offset(30000, 30000), Duration::from_secs(1));
    }

    #[test]
    fn whole_arrivals_and_bounded_queue() {
        assert_eq!(count(10000, 300).unwrap(), 3000);
        assert_eq!(count(10000, 0).unwrap(), 0);
        for (rate, ms) in [(0, 1000), (1, 500), (u64::MAX, 2), (10000001, 1000)] {
            assert!(count(rate, ms).is_err());
        }
    }
}
