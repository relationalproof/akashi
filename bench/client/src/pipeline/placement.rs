// Optional Linux measurements around the gate. No system calls are added
// inside an exchange. Tokio tasks remain free to move between workers.
use crate::invalid;
use nix::sched::{CpuSet, sched_getaffinity, sched_setaffinity};
use nix::unistd::{Pid, getpid};
use serde_json::{Value, json};
use std::fs;
use std::io;

pub(super) struct Worker {
    tid: Pid,
    mask: Vec<usize>,
    before: [u64; 3],
}

fn mask(tid: Pid) -> io::Result<Vec<usize>> {
    let set = sched_getaffinity(tid)?;
    Ok((0..CpuSet::count())
        .filter(|&i| set.is_set(i).unwrap())
        .collect())
}

fn counters(tid: Pid) -> io::Result<[u64; 3]> {
    fs::read_to_string(format!("/proc/self/task/{tid}/schedstat"))?
        .split_whitespace()
        .map(|s| {
            s.parse::<u64>()
                .map_err(|_| invalid("bad scheduler counter"))
        })
        .collect::<io::Result<Vec<_>>>()?
        .try_into()
        .map_err(|_| invalid("missing scheduler counters"))
}

pub(super) fn prepare(pin: bool) -> io::Result<Vec<Worker>> {
    let pool = mask(getpid())?;
    let mut tids = Vec::new();
    for entry in fs::read_dir("/proc/self/task")? {
        let entry = entry?;
        let id = entry
            .file_name()
            .to_string_lossy()
            .parse()
            .map_err(|_| invalid("bad thread ID"))?;
        let tid = Pid::from_raw(id);
        if tid != getpid() {
            if mask(tid)? != pool {
                return Err(invalid("unexpected launch mask"));
            }
            tids.push(tid);
        }
    }
    if tids.len() != pool.len()
        || tokio::runtime::Handle::current().metrics().num_workers() != pool.len()
    {
        return Err(invalid("expected one Tokio worker per launch CPU"));
    }
    tids.sort_by_key(|tid| tid.as_raw());
    tids.into_iter()
        .zip(pool.iter())
        .map(|(tid, &cpu)| {
            if pin {
                let mut set = CpuSet::new();
                set.set(cpu)?;
                sched_setaffinity(tid, &set)?;
            }
            let expected = if pin { vec![cpu] } else { pool.clone() };
            if mask(tid)? != expected {
                return Err(invalid("unexpected worker affinity"));
            }
            Ok(Worker {
                tid,
                mask: expected,
                before: counters(tid)?,
            })
        })
        .collect()
}

pub(super) fn finish(workers: Vec<Worker>) -> io::Result<Value> {
    let mut rows = Vec::new();
    for worker in workers {
        // A newly created worker can still have the process name when
        // another thread reaches the launch gate. Check names after drain.
        let name = fs::read_to_string(format!("/proc/self/task/{}/comm", worker.tid))?;
        if name.trim() != "tokio-rt-worker" {
            return Err(invalid("unexpected worker thread"));
        }
        let after = counters(worker.tid)?;
        if mask(worker.tid)? != worker.mask || (0..3).any(|i| after[i] < worker.before[i]) {
            return Err(invalid(
                "worker mask or scheduler counters changed unexpectedly",
            ));
        }
        rows.push(json!({"tid":worker.tid.as_raw(), "mask":worker.mask,
                         "run_ns":after[0]-worker.before[0], "wait_ns":after[1]-worker.before[1],
                         "slices":after[2]-worker.before[2]}));
    }
    Ok(Value::Array(rows))
}
