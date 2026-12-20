// Linux-only observer for individual responses on the mixed workload.
use crate::{invalid, realtime_ns};
use nix::sys::socket::{self, ControlMessageOwned, MsgFlags, sockopt};
use nix::sys::time::TimeValLike;
use nix::unistd::gettid;
use std::io::{self, IoSliceMut};
use std::os::fd::AsRawFd;
use std::pin::Pin;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::task::{Context, Poll, Wake, Waker};
use tokio::io::{AsyncRead, Interest, ReadBuf};
use tokio::net::TcpStream;

pub(super) fn enable(stream: &TcpStream) -> io::Result<()> {
    socket::setsockopt(stream, sockopt::ReceiveTimestampns, &true)?;
    Ok(())
}

struct Notice {
    first: AtomicU64,
    task: Waker,
}

impl Wake for Notice {
    fn wake(self: Arc<Self>) {
        self.wake_by_ref();
    }

    fn wake_by_ref(self: &Arc<Self>) {
        let _ = self
            .first
            .compare_exchange(0, realtime_ns(), Ordering::Release, Ordering::Relaxed);
        self.task.wake_by_ref();
    }
}

pub(super) struct Reader<'a> {
    stream: &'a TcpStream,
    parked: Option<Arc<Notice>>,
    marks: [u64; 7],
}

impl<'a> Reader<'a> {
    pub(super) fn new(stream: &'a TcpStream) -> Self {
        Self {
            stream,
            parked: None,
            marks: [0; 7],
        }
    }

    pub(super) fn marks(&self) -> [u64; 7] {
        self.marks
    }
}

impl AsyncRead for Reader<'_> {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        if buf.remaining() == 0 {
            return Poll::Ready(Ok(()));
        }
        let poll = realtime_ns();
        let wake = self
            .parked
            .take()
            .map_or(0, |notice| notice.first.load(Ordering::Acquire));
        let notice = Arc::new(Notice {
            first: AtomicU64::new(0),
            task: cx.waker().clone(),
        });
        let waker = Waker::from(notice.clone());
        let mut wrapped = Context::from_waker(&waker);
        loop {
            match self.stream.poll_read_ready(&mut wrapped) {
                Poll::Pending => {
                    self.parked = Some(notice);
                    return Poll::Pending;
                }
                Poll::Ready(status) => status?,
            }
            let result = self.stream.try_io(Interest::READABLE, || {
                let mut control = [0u8; 128];
                let mut data = [IoSliceMut::new(
                    buf.initialize_unfilled_to(buf.remaining().min(8192)),
                )];
                let msg = socket::recvmsg::<()>(
                    self.stream.as_raw_fd(),
                    &mut data,
                    Some(&mut control),
                    MsgFlags::empty(),
                )?;
                let mut rx = None;
                for header in msg.cmsgs()? {
                    if let ControlMessageOwned::ScmTimestampns(stamp) = header {
                        rx = Some(stamp.num_nanoseconds() as u64);
                    }
                }
                Ok((
                    msg.bytes,
                    rx.ok_or_else(|| invalid("missing TCP timestamp"))?,
                ))
            });
            let (bytes, rx) = match result {
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => continue,
                other => other?,
            };
            buf.advance(bytes);
            if self.marks[6] == 0 {
                self.marks = [
                    rx,
                    wake,
                    poll,
                    realtime_ns(),
                    0,
                    gettid().as_raw() as u64,
                    0,
                ];
            }
            self.marks[6] += 1;
            self.marks[4] = realtime_ns();
            return Poll::Ready(Ok(()));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::future::poll_fn;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;

    #[tokio::test]
    async fn ready_read_then_fragment_retains_first_packet() -> io::Result<()> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let stream = TcpStream::connect(listener.local_addr()?).await?;
        let (mut server, _) = listener.accept().await?;
        enable(&stream)?;
        let mut reader = Reader::new(&stream);
        let before = realtime_ns();
        server.write_all(b"ab").await?;
        stream.readable().await?;
        let mut data = [0u8; 4];
        reader.read_exact(&mut data[..2]).await?;
        let [rx, wake, poll, first, _, tid, count] = reader.marks();
        assert!(before <= rx && rx <= poll && poll <= first);
        assert_eq!((wake, count), (0, 1));
        assert!(tid > 0);
        poll_fn(|cx| {
            let mut buf = ReadBuf::new(&mut data[2..]);
            assert!(Pin::new(&mut reader).poll_read(cx, &mut buf).is_pending());
            Poll::Ready(())
        })
        .await;
        server.write_all(b"cd").await?;
        reader.read_exact(&mut data[2..]).await?;
        assert_eq!(data, *b"abcd");
        assert_eq!(reader.marks()[0], rx);
        assert_eq!(reader.marks()[6], 2);
        assert!(reader.marks()[4] >= first);
        Ok(())
    }
}
