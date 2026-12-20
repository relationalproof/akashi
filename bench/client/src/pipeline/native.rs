// The two native clients differ only in socket ownership and waiting.
// A blocking thread owns one socket. Each epoll loop owns a fixed shard.
use super::mixed::{Summary, period};
use super::{Case, Config, Replies, invalid, record, requests};
use nix::sys::epoll::{Epoll, EpollCreateFlags, EpollEvent, EpollFlags};
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, TcpStream};
use std::sync::{Barrier, OnceLock};
use std::time::{Duration, Instant};

struct Plan<'a> {
    cases: &'a [Case],
    wires: [&'a [String]; 2],
    depth: usize,
    runtime: Duration,
}

struct Socket {
    stream: TcpStream,
    cycle: Vec<bool>,
    step: usize,
    first: usize,
    sent: usize,
    used: usize,
    buf: Vec<u8>,
    replies: Replies,
    samples: [Vec<u64>; 2],
    seconds: Vec<usize>,
    started: Instant,
    done: Instant,
    interest: EpollFlags,
}

impl Socket {
    fn send(&mut self, plan: &Plan) -> io::Result<EpollFlags> {
        let class = usize::from(self.cycle[self.step]);
        let wire = plan.wires[class][self.first].as_bytes();
        while self.sent < wire.len() {
            match self.stream.write(&wire[self.sent..]) {
                Ok(0) => return Err(invalid("short pipeline write")),
                Ok(n) => self.sent += n,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return Ok(EpollFlags::EPOLLOUT),
                Err(e) => return Err(e),
            }
        }
        Ok(EpollFlags::EPOLLIN)
    }

    fn receive(&mut self, plan: &Plan, start: Instant) -> io::Result<bool> {
        let batch = self.cycle[self.step];
        let width = if batch { plan.depth } else { 1 };
        loop {
            match self.stream.read(&mut self.buf[self.used..]) {
                Ok(0) => return Err(invalid("incomplete pipeline")),
                Ok(n) => self.used += n,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return Ok(false),
                Err(e) => return Err(e),
            }
            if self
                .replies
                .complete(&self.buf[..self.used], plan.cases, self.first, width)?
            {
                break;
            }
        }
        self.done = Instant::now();
        record(&mut self.seconds, self.done - start, width);
        self.samples[usize::from(batch)].push((self.done - self.started).as_nanos() as u64);
        self.first = (self.first + width) % plan.cases.len();
        self.step = (self.step + 1) % self.cycle.len();
        self.used = 0;
        self.sent = 0;
        self.replies = Replies::default();
        Ok(true)
    }

    fn finished(&self, plan: &Plan, start: Instant) -> bool {
        self.step == 0 && self.done >= start + plan.runtime
    }

    fn submit(&mut self, plan: &Plan, ep: &Epoll, id: usize) -> io::Result<()> {
        if self.interest != EpollFlags::EPOLLOUT {
            self.started = Instant::now();
        }
        let interest = self.send(plan)?;
        if interest != self.interest {
            ep.modify(&self.stream, &mut EpollEvent::new(interest, id as u64))?;
            self.interest = interest;
        }
        Ok(())
    }
}

fn drive(ep: Epoll, sockets: &mut [Socket], plan: &Plan, start: Instant) -> io::Result<()> {
    let mut live = sockets.len();
    for (id, socket) in sockets.iter_mut().enumerate() {
        socket.submit(plan, &ep, id)?;
    }
    let mut events = [EpollEvent::empty(); 64];
    while live > 0 {
        let count = match ep.wait(&mut events, 5000u16) {
            Ok(0) => return Err(invalid("epoll client stalled")),
            Err(nix::errno::Errno::EINTR) => continue,
            result => result?,
        };
        for event in &events[..count] {
            let id = event.data() as usize;
            let socket = &mut sockets[id];
            if socket.interest == EpollFlags::EPOLLIN {
                if !socket.receive(plan, start)? {
                    continue;
                }
                if socket.finished(plan, start) {
                    ep.delete(&socket.stream)?;
                    live -= 1;
                    continue;
                }
            }
            socket.submit(plan, &ep, id)?;
        }
    }
    Ok(())
}

pub(crate) fn run(cfg: Config, depth: usize, percent: usize, epoll: bool) -> io::Result<()> {
    let workers = if epoll {
        std::thread::available_parallelism()?.get().min(cfg.clients)
    } else {
        cfg.clients
    };
    let (singles, batches) = requests(&cfg.cases, cfg.port, depth);
    let plan = Plan {
        cases: &cfg.cases,
        wires: [&singles, &batches],
        depth,
        runtime: Duration::from_millis(cfg.measure_ms),
    };
    let full = (cfg.measure_ms / 1000) as usize;
    let mut shards: Vec<_> = (0..workers).map(|_| Vec::new()).collect();
    for id in 0..cfg.clients {
        let stream = TcpStream::connect((Ipv4Addr::LOCALHOST, cfg.port))?;
        stream.set_nodelay(true)?;
        stream.set_nonblocking(epoll)?;
        let mut cycle = period(percent, depth);
        let shift = id * cycle.len() / cfg.clients;
        cycle.rotate_left(shift);
        shards[id % workers].push(Socket {
            stream,
            cycle,
            step: 0,
            first: id % cfg.cases.len(),
            sent: 0,
            used: 0,
            buf: vec![0; 8192 * depth],
            replies: Replies::default(),
            samples: Default::default(),
            seconds: vec![0; full],
            started: Instant::now(),
            done: Instant::now(),
            interest: EpollFlags::EPOLLIN,
        });
    }
    let mut loops = Vec::new();
    if epoll {
        for shard in &shards {
            let ep = Epoll::new(EpollCreateFlags::EPOLL_CLOEXEC)?;
            for (i, socket) in shard.iter().enumerate() {
                ep.add(
                    &socket.stream,
                    EpollEvent::new(EpollFlags::EPOLLIN, i as u64),
                )?;
            }
            loops.push(ep);
        }
        loops.reverse();
    }
    let barrier = Barrier::new(workers);
    let clock = OnceLock::new();
    std::thread::scope(|scope| -> io::Result<()> {
        let mut tasks = Vec::new();
        for sockets in &mut shards {
            let (gate, clock, plan, ep) = (&barrier, &clock, &plan, loops.pop());
            tasks.push(scope.spawn(move || -> io::Result<()> {
                gate.wait();
                let start = *clock.get_or_init(Instant::now);
                if let Some(ep) = ep {
                    return drive(ep, sockets, plan, start);
                }
                let socket = &mut sockets[0];
                loop {
                    socket.started = Instant::now();
                    socket.send(plan)?;
                    socket.receive(plan, start)?;
                    if socket.finished(plan, start) {
                        return Ok(());
                    }
                }
            }));
        }
        for task in tasks {
            task.join().map_err(|_| invalid("client worker failed"))??;
        }
        Ok(())
    })?;
    let start = clock.into_inner().unwrap();
    let mut summary = Summary::new(start, full);
    // Preserve connection order when collecting round-robin shards.
    let mut shards: Vec<_> = shards.into_iter().map(Vec::into_iter).collect();
    for id in 0..cfg.clients {
        let socket = shards[id % workers].next().unwrap();
        summary.add(socket.samples, socket.seconds, socket.done);
    }
    let mut result = summary.finish(start, percent, depth);
    result["workers"] = workers.into();
    println!("{result}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use nix::sys::socket::{setsockopt, sockopt};
    use std::net::TcpListener;

    #[test]
    fn epoll_resumes_partial_writes_without_restarting_timer() -> io::Result<()> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
        let stream = TcpStream::connect(listener.local_addr()?)?;
        let (mut peer, _) = listener.accept()?;
        stream.set_nonblocking(true)?;
        setsockopt(&stream, sockopt::SndBuf, &4096)?;
        let wire = vec!["0123456789abcdef".repeat(131072)];
        let plan = Plan {
            cases: &[],
            wires: [&wire, &wire],
            depth: 1,
            runtime: Duration::from_secs(1),
        };
        let ep = Epoll::new(EpollCreateFlags::empty())?;
        ep.add(&stream, EpollEvent::new(EpollFlags::EPOLLIN, 0))?;
        let mut socket = Socket {
            stream,
            cycle: vec![false],
            step: 0,
            first: 0,
            sent: 0,
            used: 0,
            buf: vec![],
            replies: Replies::default(),
            samples: Default::default(),
            seconds: vec![],
            started: Instant::now(),
            done: Instant::now(),
            interest: EpollFlags::EPOLLIN,
        };
        socket.submit(&plan, &ep, 0)?;
        assert_eq!(socket.interest, EpollFlags::EPOLLOUT);
        assert!((1..wire[0].len()).contains(&socket.sent));
        let started = socket.started;
        let reader = std::thread::spawn(move || {
            let mut received = Vec::new();
            peer.read_to_end(&mut received).unwrap();
            received
        });
        let mut events = [EpollEvent::empty()];
        while socket.interest == EpollFlags::EPOLLOUT {
            assert_eq!(ep.wait(&mut events, 5000u16)?, 1);
            socket.submit(&plan, &ep, 0)?;
            assert_eq!(socket.started, started);
        }
        assert_eq!(socket.interest, EpollFlags::EPOLLIN);
        drop(socket);
        assert_eq!(reader.join().unwrap(), wire[0].as_bytes());
        Ok(())
    }
}
