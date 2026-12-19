// The main thread releases work at absolute deadlines, independently of responses.
// Each socket drains its FIFO, including work still pending at the end of the run.
mod window;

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

fn case_index(slot: usize, clients: usize, cases: usize, rotate: bool) -> usize {
    let shift = if rotate { slot / clients } else { 0 };
    (slot + shift) % cases
}

struct Arrival {
    released: Instant,
    due: Instant,
    index: usize,
    measured: bool,
}

struct Sample {
    released: Instant,
    available: Instant,
    due: Instant,
    sent: Instant,
    done: Instant,
}

// Reconstruct the queue after the drain so sampling cannot delay releases.
// The snapshot immediately before each boundary covers measured slots only.
fn backlog(samples: &[Sample], start: Instant, duration: Duration) -> serde_json::Value {
    let snapshots: Vec<_> = (1..=4)
        .map(|quarter| {
            let boundary = start + (duration / 4) * quarter;
            let (mut unreleased, mut queued, mut in_flight) = (0, 0, 0);
            for s in samples {
                if s.due >= boundary || s.done < boundary {
                    continue;
                }
                if s.released >= boundary {
                    unreleased += 1;
                } else if s.sent >= boundary {
                    queued += 1;
                } else {
                    in_flight += 1;
                }
            }
            json!({"unreleased": unreleased, "queued": queued, "in_flight": in_flight})
        })
        .collect();
    json!(snapshots)
}

// Use the same order statistic as summarize. Keep the individual components of
// each selected request together, including every tie at the cutoff.
fn tail(samples: &[Sample]) -> serde_json::Value {
    let mut durations: Vec<_> = samples.iter().map(|s| s.done - s.due).collect();
    let rank = durations.len() * 999 / 1000;
    let cutoff = *durations.select_nth_unstable(rank).1;
    let mut stages = [0_u64; 4];
    let mut count = 0;
    let mut total = 0;
    for s in samples.iter().filter(|s| s.done - s.due >= cutoff) {
        count += 1;
        total += (s.done - s.due).as_nanos() as u64;
        let marks = [s.due, s.released, s.available, s.sent, s.done];
        for (sum, pair) in stages.iter_mut().zip(marks.windows(2)) {
            *sum += (pair[1] - pair[0]).as_nanos() as u64;
        }
    }
    json!({"count": count, "cutoff_ns": cutoff.as_nanos() as u64, "total_ns": total,
           "release_ns": stages[0], "busy_ns": stages[1], "dispatch_ns": stages[2], "response_ns": stages[3]})
}

// Tokio creates its I/O workers before entering main. They inherit the launch
// mask. Change only the main thread, then read back every mask before warmup.
fn affinity(pacer: Option<usize>) -> io::Result<serde_json::Value> {
    let pid = std::process::id().to_string();
    if let Some(cpu) = pacer {
        let status = std::process::Command::new("taskset")
            .args(["-pc", &cpu.to_string(), &pid])
            .stdout(std::process::Stdio::null())
            .status()?;
        if !status.success() {
            return Err(invalid("cannot set pacer affinity"));
        }
    }
    let mut main = None;
    let mut workers = Vec::new();
    for task in std::fs::read_dir("/proc/self/task")? {
        let task = task?;
        let status = std::fs::read_to_string(task.path().join("status"))?;
        let mask = status
            .lines()
            .find_map(|s| s.strip_prefix("Cpus_allowed_list:"))
            .ok_or_else(|| invalid("missing CPU affinity"))?
            .trim()
            .to_owned();
        if task.file_name() == pid.as_str() {
            main = Some(mask);
        } else {
            workers.push(mask);
        }
    }
    let main = main.ok_or_else(|| invalid("missing pacer thread"))?;
    if let Some(cpu) = pacer
        && main != cpu.to_string()
    {
        return Err(invalid("unexpected pacer CPU"));
    }
    Ok(json!({"pacer": main, "workers": workers}))
}

// Keep the connection snapshot outside warmup and timing. A short-lived local
// control socket carries ports in arrival order. The driver returns one worker
// index per socket, allowing tail attribution after all responses have drained.
fn owners(path: &str, ports: &[u16]) -> io::Result<Vec<usize>> {
    use std::net::Shutdown;
    use std::os::unix::net::UnixStream;
    let socket = UnixStream::connect(path)?;
    socket.set_read_timeout(Some(Duration::from_secs(10)))?;
    serde_json::to_writer(&socket, ports)?;
    socket.shutdown(Shutdown::Write)?;
    let ids: Vec<usize> = serde_json::from_reader(socket)?;
    if ids.len() != ports.len() || ids.iter().any(|&i| i >= 64) {
        return Err(invalid("invalid worker map"));
    }
    Ok(ids)
}

// Bracket CLOCK_REALTIME with Instant reads. Keep the narrowest bracket so
// descheduling during calibration does not shift the whole worker trace.
fn anchor() -> (Instant, u64, Duration) {
    (0..16)
        .map(|_| {
            let before = Instant::now();
            let wall = super::realtime_ns();
            let span = before.elapsed();
            (before + span / 2, wall, span)
        })
        .min_by_key(|v| v.2)
        .unwrap()
}

pub(super) async fn run(cfg: Config, rate: u64) -> io::Result<()> {
    let warm = count(rate, cfg.warm_ms)?;
    let n = count(rate, cfg.measure_ms)?;
    if cfg.rotate_cases && !cfg.clients.is_multiple_of(cfg.cases.len()) {
        return Err(invalid("rotate whole case cycles across sockets"));
    }
    if n < cfg.clients {
        return Err(invalid(
            "paced mode requires a measured arrival per connection",
        ));
    }
    let cases = Arc::new(
        cfg.cases
            .into_iter()
            .map(|c| (c.wire(cfg.port), c))
            .collect::<Vec<_>>(),
    );
    let ready = Arc::new(Barrier::new(cfg.clients + 1));
    let mut ports = Vec::new();
    let mut queues = Vec::new();
    let mut tasks = Vec::new();
    for _ in 0..cfg.clients {
        let mut stream = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, cfg.port)).await?;
        stream.set_nodelay(true)?;
        if cfg.socket_map.is_some() || cfg.phases {
            ports.push(stream.local_addr()?.port());
        }
        let (tx, mut rx) = mpsc::unbounded_channel::<Arrival>();
        queues.push(tx);
        let ready = ready.clone();
        let cases = cases.clone();
        tasks.push(tokio::spawn(async move {
            let mut samples = Vec::with_capacity(n.div_ceil(cfg.clients));
            if let Some(depth) = cfg.window {
                ready.wait().await;
                let occupancy = window::drain(
                    stream,
                    rx,
                    &cases,
                    cfg.clients,
                    cfg.rotate_cases,
                    depth,
                    &mut samples,
                )
                .await?;
                return Ok((samples, occupancy));
            }
            let mut buf = vec![0; 8192];
            let mut previous = Instant::now();
            ready.wait().await;
            while let Some(item) = rx.recv().await {
                let (wire, case) =
                    &cases[case_index(item.index, cfg.clients, cases.len(), cfg.rotate_cases)];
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
                        released: item.released,
                        available: previous.max(item.released),
                        sent,
                        done,
                    });
                }
                previous = done;
            }
            Ok::<_, io::Error>((samples, Vec::new()))
        }));
    }
    let mut release = Vec::with_capacity(n);
    ready.wait().await;
    let mapping = cfg
        .socket_map
        .map(|path| owners(&path, &ports))
        .transpose()?;
    let masks = affinity(cfg.pacer_cpu)?;
    let clock = cfg.phases.then(anchor);
    let start = Instant::now();
    let end = start + offset(warm + n, rate);
    for index in 0..warm + n {
        let due = start + offset(index, rate);
        while Instant::now() < due {
            std::hint::spin_loop();
        }
        let released = Instant::now();
        if index >= warm {
            release.push((released - due).as_nanos() as u64);
        }
        if queues[index % cfg.clients]
            .send(Arrival {
                due,
                released,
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
    let mut ends = Vec::new();
    let mut occupancy = vec![0_usize; cfg.window.unwrap_or(0)];
    for task in tasks {
        let (mut rows, counts) = task.await??;
        samples.append(&mut rows);
        for (total, count) in occupancy.iter_mut().zip(counts) {
            *total += count;
        }
        if mapping.is_some() || cfg.phases {
            ends.push(samples.len());
        }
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
    if let Some(depth) = cfg.window {
        result["window"] = json!(depth);
        result["send_occupancy"] = json!(occupancy);
        result["rotate_cases"] = json!(cfg.rotate_cases);
    }
    result["affinity"] = masks;
    result["tail999"] = tail(&samples);
    if let Some((origin, wall, span)) = clock {
        let stamp = |t: Instant| wall + (t - origin).as_nanos() as u64;
        let (end, actual, last_span) = anchor();
        result["clock_ns"] = json!([
            span.as_nanos(),
            last_span.as_nanos(),
            stamp(end).abs_diff(actual)
        ]);
        // Socket order and FIFO order are preserved when draining the tasks.
        // Serialize only after every response has passed validation.
        let mut start = 0;
        let mut traces = Vec::with_capacity(cfg.clients);
        for (port, &end) in ports.iter().zip(&ends) {
            let rows = samples[start..end]
                .iter()
                .map(|s| [s.due, s.released, s.available, s.sent, s.done].map(stamp))
                .collect::<Vec<_>>();
            traces.push((port, rows));
            start = end;
        }
        result["timeline"] = json!(traces);
    }
    if let Some(ids) = mapping {
        let cutoff = Duration::from_nanos(result["tail999"]["cutoff_ns"].as_u64().unwrap());
        let mut by_worker = [0_usize; 64];
        let mut start = 0;
        for (id, end) in ids.into_iter().zip(ends) {
            by_worker[id] += samples[start..end]
                .iter()
                .filter(|s| s.done - s.due >= cutoff)
                .count();
            start = end;
        }
        result["tail_by_worker"] = json!(&by_worker[..]);
    }
    result["warm_count"] = json!(warm);
    result["backlog"] = backlog(&samples, end - duration, duration);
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
    fn backlog_uses_half_open_windows_and_keeps_overdue_work() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        let samples = [
            Sample {
                due: start,
                released: at(1),
                available: at(1),
                sent: at(2),
                done: at(3),
            },
            Sample {
                due: at(1),
                released: at(1),
                available: at(3),
                sent: at(3),
                done: at(4),
            },
        ];
        assert_eq!(
            backlog(&samples, start, Duration::from_millis(4)),
            json!([
                {"unreleased": 1, "queued": 0, "in_flight": 0},
                {"unreleased": 0, "queued": 2, "in_flight": 0},
                {"unreleased": 0, "queued": 1, "in_flight": 1},
                {"unreleased": 0, "queued": 0, "in_flight": 1}
            ])
        );
    }

    #[test]
    fn rotate_payloads_without_changing_the_mix() {
        for socket in 0..256 {
            let mut seen = [false; 4];
            for cycle in 0..4 {
                let slot = cycle * 256 + socket;
                assert_eq!(case_index(slot, 256, 4, false), socket % 4);
                seen[case_index(slot, 256, 4, true)] = true;
            }
            assert!(seen.into_iter().all(|v| v));
        }
    }

    #[test]
    fn absolute_offsets_do_not_accumulate_roundoff() {
        assert_eq!(offset(1, 3), Duration::from_nanos(333_333_333));
        assert_eq!(offset(3, 3), Duration::from_secs(1));
        assert_eq!(offset(30000, 30000), Duration::from_secs(1));
    }

    #[test]
    fn tail_keeps_ties_and_sums_each_interval() {
        let due = Instant::now();
        let at = |ns| due + Duration::from_nanos(ns);
        let samples: Vec<_> = (0..1000)
            .map(|i| Sample {
                due,
                released: at(2),
                available: at(5),
                sent: at(9),
                done: at(if i < 2 { 14 } else { 10 }),
            })
            .collect();
        assert_eq!(
            tail(&samples),
            json!({"count": 2, "cutoff_ns": 14, "total_ns": 28,
            "release_ns": 4, "busy_ns": 6, "dispatch_ns": 8, "response_ns": 10})
        );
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
