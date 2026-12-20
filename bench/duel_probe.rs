// Compiled only into the benchmark copy of Ohkami. The HTTP runtime is
// current-thread. Fail if two requests interleave after a positive read.
use std::cell::RefCell;
use std::io::Write;
use std::time::{SystemTime, UNIX_EPOCH};

thread_local! {
    static ROW: RefCell<[u64; 8]> = const { RefCell::new([0; 8]) };
    static LOG: RefCell<Vec<[u64; 8]>> = RefCell::new(Vec::with_capacity(500_000));
    static CLOSED: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}

pub fn stamp() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos() as u64
}

pub fn read(start: u64, end: u64) {
    ROW.with_borrow_mut(|row| {
        assert_eq!(row[1], 0);
        row[1] = start;
        row[2] = end;
    });
}

pub fn mark(index: usize) {
    let now = stamp();
    ROW.with_borrow_mut(|row| {
        assert_ne!(row[index - 1], 0);
        assert_eq!(row[index], 0);
        row[index] = now;
    });
}

pub fn save(port: u16) {
    let mut row = ROW.replace([0; 8]);
    assert_ne!(row[7], 0);
    row[0] = port.into();
    LOG.with_borrow_mut(|log| log.push(row));
}

pub fn close() {
    CLOSED.set(CLOSED.get() + 1);
    if CLOSED.get() == 32 {
        let log = LOG.take();
        let mut bytes = Vec::with_capacity(log.len() * 64);
        for row in log {
            for value in row {
                bytes.extend_from_slice(&value.to_le_bytes());
            }
        }
        std::io::stdout().write_all(&bytes).unwrap();
        std::process::exit(0);
    }
}
