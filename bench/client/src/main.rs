// Independent client for the fixed, length-delimited JSON POST workload.
mod paced;
mod pipeline;

use serde::Deserialize;
use serde_json::json;
use std::io::{self, Error, ErrorKind, Write};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::{Barrier, watch};

#[derive(Deserialize)]
#[serde(rename_all = "PascalCase", deny_unknown_fields)]
struct Config {
    port: u16,
    clients: usize,
    cases: Vec<Case>,
    #[serde(rename = "WarmMS")]
    warm_ms: u64,
    #[serde(rename = "MeasureMS")]
    measure_ms: u64,
    meter: bool,
    reuse_body: bool,
    #[serde(default)]
    trace: bool,
    #[serde(default)]
    receive_trace: bool,
    #[serde(default)]
    phases: bool,
    #[serde(default)]
    rate: Option<u64>,
    #[serde(default)]
    pipeline: Option<usize>,
    #[serde(default)]
    window: Option<usize>,
    #[serde(default)]
    pipeline_cycle: bool,
    #[serde(default)]
    pipeline_singles: Option<usize>,
    #[serde(default)]
    batch_percent: Option<usize>,
    #[serde(default)]
    driver: Option<String>,
    #[serde(default)]
    pin_workers: Option<bool>,
    #[serde(default)]
    pacer_cpu: Option<usize>,
    #[serde(default)]
    socket_map: Option<String>,
    #[serde(default)]
    rotate_cases: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "PascalCase")]
struct Case {
    path: String,
    #[serde(rename = "JSON")]
    payload: String,
    status: u16,
    body: String,
}

impl Case {
    fn wire(&self, port: u16) -> String {
        format!(
            "POST {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
            self.path,
            port,
            self.payload.len(),
            self.payload
        )
    }
}

fn invalid(reason: &'static str) -> Error {
    Error::new(ErrorKind::InvalidData, reason)
}

// One outstanding request. A response cannot contain bytes from a later one.
async fn response<'a>(
    reader: &mut (impl AsyncRead + Unpin),
    buf: &'a mut [u8],
    mut first_read: impl FnMut(),
) -> io::Result<(u16, &'a [u8])> {
    let mut used = 0;
    let (status, head, end) = loop {
        if used == buf.len() {
            return Err(invalid("response header too long"));
        }
        let n = reader.read(&mut buf[used..]).await?;
        if n == 0 {
            return Err(ErrorKind::UnexpectedEof.into());
        }
        if used == 0 {
            first_read();
        }
        used += n;
        if let Some((status, head, end)) = frame(&buf[..used])? {
            if used > end || end > buf.len() {
                return Err(invalid("bad frame length"));
            }
            break (status, head, end);
        }
    };
    reader.read_exact(&mut buf[used..end]).await?;
    Ok((status, &buf[head..end]))
}

// Parse exactly one header block. The caller may already have read part
// of a later response. Offsets are relative to this frame.
fn frame(bytes: &[u8]) -> io::Result<Option<(u16, usize, usize)>> {
    let mut fields = [httparse::EMPTY_HEADER; 32];
    let mut msg = httparse::Response::new(&mut fields);
    let httparse::Status::Complete(head) = msg.parse(bytes).map_err(invalid_http)? else {
        return Ok(None);
    };
    if msg.version != Some(1) {
        return Err(invalid("expected HTTP/1.1"));
    }
    let mut length = None;
    for h in msg.headers.iter() {
        if h.name.eq_ignore_ascii_case("Content-Length") {
            if length.is_some() || !h.value.iter().all(u8::is_ascii_digit) {
                return Err(invalid("ambiguous content length"));
            }
            length = std::str::from_utf8(h.value)
                .ok()
                .and_then(|s| s.parse::<usize>().ok());
            if length.is_none() {
                return Err(invalid("invalid content length"));
            }
        }
        if h.name.eq_ignore_ascii_case("Transfer-Encoding")
            || (h.name.eq_ignore_ascii_case("Connection")
                && h.value
                    .split(|b| *b == b',')
                    .any(|v| v.trim_ascii().eq_ignore_ascii_case(b"close")))
        {
            return Err(invalid("expected persistent, length-delimited response"));
        }
    }
    let end = length
        .and_then(|len| head.checked_add(len))
        .filter(|&end| end <= 8192)
        .ok_or_else(|| invalid("bad frame length"))?;
    Ok(Some((
        msg.code.ok_or_else(|| invalid("missing status"))?,
        head,
        end,
    )))
}

fn invalid_http(err: httparse::Error) -> Error {
    Error::new(ErrorKind::InvalidData, err)
}

fn summarize(mut samples: Vec<u64>, duration: Duration) -> serde_json::Value {
    samples.sort_unstable();
    let n = samples.len();
    let us = |index: usize| samples[index] as f64 / 1000.0;
    json!({
        "count": n, "rps": n as f64 / duration.as_secs_f64(),
        "p50_us": us(n/2), "p99_us": us(99*n/100), "p999_us": us(999*n/1000),
    })
}

fn realtime_ns() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos() as u64
}

#[derive(Default)]
struct Trace {
    port: u16,
    warm: u64,
    spans: Vec<(u64, u64, u64)>,
}

impl Trace {
    // Match bench/load.go: socket header, request intervals, first observations.
    fn write(&self, out: &mut impl Write) -> io::Result<()> {
        for value in [u64::from(self.port), self.warm, self.spans.len() as u64] {
            out.write_all(&value.to_le_bytes())?;
        }
        for &(start, _, end) in &self.spans {
            out.write_all(&start.to_le_bytes())?;
            out.write_all(&(end - start).to_le_bytes())?;
        }
        for &(_, first, _) in &self.spans {
            out.write_all(&first.to_le_bytes())?;
        }
        Ok(())
    }
}

fn main() -> io::Result<()> {
    let cfg: Config = serde_json::from_reader(io::stdin().lock())?;
    if cfg.clients == 0
        || cfg.measure_ms == 0
        || cfg.cases.is_empty()
        || (cfg.pipeline_cycle && (cfg.pipeline != Some(32) || cfg.cases.len() != 4))
        || cfg.batch_percent.is_some_and(|p| {
            p > 100
                || !matches!(cfg.pipeline, Some(2..=64))
                || cfg.pipeline_cycle
                || cfg.pipeline_singles.is_some()
        })
        || cfg.pipeline_singles.is_some_and(|n| {
            n == 0
                || n > cfg.clients
                || cfg.pipeline != Some(32)
                || cfg.pipeline_cycle
                || cfg.cases.len() != 4
        })
        || cfg.window.is_some_and(|depth| {
            !(1..=64).contains(&depth) || cfg.rate.is_none() || cfg.pipeline.is_some()
        })
        || cfg.meter
        || cfg.reuse_body
        || (cfg.receive_trace
            && (!cfg!(target_os = "linux") || !cfg.trace || cfg.batch_percent.is_none()))
        || (cfg.pin_workers.is_some()
            && (!cfg!(target_os = "linux") || cfg.batch_percent.is_none() || cfg.driver.is_some()))
        || cfg.phases != cfg.trace
        || ((cfg.pacer_cpu.is_some() || cfg.socket_map.is_some() || cfg.rotate_cases)
            && cfg.rate.is_none())
    {
        return Err(invalid("unsupported benchmark configuration"));
    }
    if let Some(driver) = cfg.driver.as_deref() {
        #[cfg(target_os = "linux")]
        if let (Some(depth), Some(percent)) = (cfg.pipeline, cfg.batch_percent)
            && matches!(driver, "blocking" | "epoll")
            && !cfg.trace
            && cfg.rate.is_none()
            && cfg.warm_ms == 0
        {
            let epoll = driver == "epoll";
            return pipeline::native::run(cfg, depth, percent, epoll);
        }
        return Err(invalid("unsupported benchmark configuration"));
    }
    run_async(cfg)
}

#[tokio::main]
async fn run_async(cfg: Config) -> io::Result<()> {
    if let Some(depth) = cfg.pipeline {
        pipeline::run(cfg, depth).await
    } else if let Some(rate) = cfg.rate {
        paced::run(cfg, rate).await
    } else if cfg.phases {
        run::<true>(cfg).await
    } else {
        run::<false>(cfg).await
    }
}

// Keep phase timestamps and serialization out of the normal load loop.
async fn run<const PHASES: bool>(cfg: Config) -> io::Result<()> {
    let cases = Arc::new(
        cfg.cases
            .into_iter()
            .map(|c| (c.wire(cfg.port), c))
            .collect::<Vec<_>>(),
    );
    let duration = Duration::from_millis(cfg.measure_ms);
    let ready = Arc::new(Barrier::new(cfg.clients + 1));
    let (gate, clock) = watch::channel(Instant::now());
    let mut tasks = Vec::new();
    for worker in 0..cfg.clients {
        let mut stream = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, cfg.port)).await?;
        stream.set_nodelay(true)?;
        let cases = cases.clone();
        let ready = ready.clone();
        let mut clock = clock.clone();
        let capacity = 200000 / cfg.clients * cfg.measure_ms as usize / 1000;
        tasks.push(tokio::spawn(async move {
            let mut buf = vec![0; 8192];
            let mut samples = Vec::new();
            let mut trace = Trace::default();
            if PHASES {
                trace.port = stream.local_addr()?.port();
                trace.spans.reserve(capacity);
            } else {
                samples.reserve(capacity);
            }
            let mut index = worker;
            ready.wait().await;
            clock.changed().await.unwrap();
            let start = *clock.borrow();
            let end = start + duration;
            loop {
                let (wire, case) = &cases[index % cases.len()];
                index += 1;
                let before = Instant::now();
                let sent = if PHASES { realtime_ns() } else { 0 };
                stream.write_all(wire.as_bytes()).await?;
                let mut first = 0;
                let (status, body) = response(&mut stream, &mut buf, || {
                    if PHASES {
                        first = realtime_ns();
                    }
                })
                .await?;
                let stop = if PHASES { realtime_ns() } else { 0 };
                let after = Instant::now();
                if status != case.status || body != case.body.as_bytes() {
                    return Err(invalid("unexpected response status or body"));
                }
                if after >= end {
                    break;
                }
                if before < start {
                    if PHASES {
                        trace.warm += 1;
                    }
                } else if PHASES {
                    if !(sent <= first && first <= stop && sent < stop) {
                        return Err(invalid("invalid phase timestamps"));
                    }
                    trace.spans.push((sent, first, stop));
                } else {
                    samples.push((after - before).as_nanos() as u64);
                }
            }
            Ok((samples, trace))
        }));
    }
    ready.wait().await;
    gate.send(Instant::now() + Duration::from_millis(cfg.warm_ms))
        .unwrap();
    let mut traces = Vec::new();
    let mut samples = Vec::new();
    let (mut low, mut high) = (usize::MAX, 0);
    for task in tasks {
        let (mut batch, trace) = task.await??;
        if PHASES {
            if trace.spans.is_empty() {
                return Err(invalid("idle connection"));
            }
            traces.push(trace);
            continue;
        }
        low = low.min(batch.len());
        high = high.max(batch.len());
        samples.append(&mut batch);
    }
    if PHASES {
        let mut out = io::BufWriter::new(io::stdout().lock());
        for trace in traces {
            trace.write(&mut out)?;
        }
        return out.flush();
    }
    if low == 0 {
        return Err(invalid("idle connection"));
    }
    let mut result = summarize(samples, duration);
    result["min_count"] = json!(low);
    result["max_count"] = json!(high);
    result["threads"] = json!(tokio::runtime::Handle::current().metrics().num_workers());
    println!("{result}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::AsyncReadExt;

    #[tokio::test]
    async fn response_at_every_split() {
        let wire = b"HTTP/1.1 201 Created\r\ncOntent-Length: 5\r\n\r\nhello";
        for i in 0..=wire.len() {
            let mut reader = wire[..i].chain(&wire[i..]);
            let mut buf = [0; 100];
            let mut observed = 0;
            assert_eq!(
                response(&mut reader, &mut buf, || observed += 1)
                    .await
                    .unwrap(),
                (201, &b"hello"[..])
            );
            assert_eq!(observed, 1);
        }
    }

    #[tokio::test]
    async fn reject_bad_frames() {
        for fields in [
            "Content-Length: 2",
            "Content-Length: 0",
            "Content-Length: +1",
            "Content-Length: 1\r\nContent-Length: 1",
            "Content-Length: 1\r\nConnection: keep-alive, CLOSE",
            "Transfer-Encoding: chunked\r\nContent-Length: 1",
            "Content-Length: 99999",
            "X-Test: 1",
        ] {
            let raw = format!("HTTP/1.1 200 OK\r\n{fields}\r\n\r\nx");
            assert!(
                response(&mut raw.as_bytes(), &mut [0; 128], || {})
                    .await
                    .is_err(),
                "{fields}"
            );
        }
        assert!(
            response(&mut &b"HTTP/1.1 200 OK\r\n"[..], &mut [0; 128], || {})
                .await
                .is_err()
        );
    }

    #[test]
    fn trace_layout_matches_go() {
        let trace = Trace {
            port: 12,
            warm: 5,
            spans: vec![(100, 103, 109), (110, 117, 124)],
        };
        let mut data = Vec::new();
        trace.write(&mut data).unwrap();
        let expected = [12u64, 5, 2, 100, 9, 110, 14, 103, 117];
        assert_eq!(
            data,
            expected
                .into_iter()
                .flat_map(u64::to_le_bytes)
                .collect::<Vec<_>>()
        );
    }

    #[test]
    fn percentile_indices_match_go() {
        let result = summarize(
            (1..=2000).rev().map(|n| n * 1000).collect(),
            Duration::from_millis(500),
        );
        assert_eq!(result["rps"], 4000.0);
        assert_eq!(result["p50_us"], 1001.0);
        assert_eq!(result["p99_us"], 1981.0);
        assert_eq!(result["p999_us"], 1999.0);
    }
}
