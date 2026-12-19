"""Audit paired timelines and compare scheduled, worker and switch-adjusted tails."""
import argparse
import json
from pathlib import Path
from statistics import median

from cost_report import check_hashes
from paced import validate
from paced_report import audit, audit_tail
from placement import validate_groups
from timeline import schedule
from timeline_build import BUILDS, SEND
from timeline_join import SERVICE, STAGES


def check(row, opts):
    audit(row, opts)
    audit_tail(row, opts)
    n, tail = row["count"], row["tail999"]
    for key in ("scheduled_ns", "worker_ns", "active_ns", "preempt_ns", "other_off_ns"):
        parts = row[key]
        if (set(parts) != set(STAGES if key == "scheduled_ns" else SERVICE)
                or any(type(x) is not int or x < 0 for x in parts.values())):
            raise ValueError("invalid stage durations")
    stages = row["scheduled_ns"]
    if (sum(stages.values()) != tail["total_ns"]
            or any(stages[k] != tail[k+"_ns"] for k in STAGES[:3])):
        raise ValueError("scheduled tail mismatch")
    before = row["before_service_off_ns"]
    if (len(before) != 2 or min(before) < 0 or sum(before) > sum(stages[k] for k in STAGES[3:6])
            or any(row["preempt_ns"][k]+row["other_off_ns"][k] > row["worker_ns"][k] for k in SERVICE)):
        raise ValueError("impossible switch overlap")
    for key in ("worker", "active"):
        size = row[key+"_tail"]
        if (not (n+999)//1000 <= size <= n
                or sum(row[key+"_ns"].values()) < size * row[key+"_p999_ns"]):
            raise ValueError("inconsistent worker tail")
    if (not 0 <= row["both"] <= min(tail["count"], row["worker_tail"])
            or not 0 < row["active_p999_ns"] <= row["worker_p999_ns"]
            or not 0 <= row["clipped"] <= n or row["switches"] < 1
            or len(row["clock_ns"]) != 3 or any(not 0 <= x <= 1000 for x in row["clock_ns"])):
        raise ValueError("invalid clock or worker measurements")


def summary(rows):
    def total(key, fields):
        return sum(r[key][k] for r in rows for k in fields)
    scheduled = total("scheduled_ns", STAGES)
    worker = total("worker_ns", SERVICE)
    active = total("active_ns", SERVICE)
    pre = total("scheduled_ns", STAGES[3:6])
    count = sum(r["tail999"]["count"] for r in rows)
    both = sum(r["both"] for r in rows)
    shares = [total("scheduled_ns", keys) / scheduled
              for keys in (STAGES[:3], ("before_wait",), ("epoll",), ("batch",), SERVICE, ("receive",))]
    off = [total(k, SERVICE) / worker for k in ("preempt_ns", "other_off_ns")]
    adjusted = [total("active_ns", [k]) / active for k in SERVICE]
    return (f"{both}/{count}", shares, off, adjusted,
            sum(sum(r["before_service_off_ns"]) for r in rows) / pre if pre else 0)


def validate_captures(captures, *, writes=False):
    groups = []
    cores = {}
    reference = captures[0]
    rows = []
    for data in captures:
        opts = data["options"]
        if opts.get("writes", False) is not writes:
            raise ValueError("unexpected timeline mode")
        builds = SEND if writes else BUILDS
        check_hashes(data, (*builds, "Rust"))
        validate(opts, data["cores"])
        groups.append((opts["cpu"], opts["clients_cpu"]))
        cores.update(data["cores"])
        if data["sha256"] != reference["sha256"] or any(
                opts[k] != reference["options"][k] for k in ("measure_ms", "warm_ms", "clients", "rates", "rounds")):
            raise ValueError("different builds or workloads")
        if [(r["round"], r["rate"], r["app"]) for r in data["trials"]] != list(schedule(opts["rounds"], opts["rates"], writes)):
            raise ValueError("invalid timeline order")
        for row in data["trials"]:
            check(row, opts)
            rows.append(row)
    validate_groups(groups, cores)
    return rows


def render(captures):
    rows = validate_captures(captures)
    loads = [r["load1"] for r in rows]
    lines = [f'{sum(r["count"] for r in rows):,} measured requests in {len(rows)} trials. '
             f'Host load ranged from {min(loads):.1f} to {max(loads):.1f}. '
             f'The largest clock bracket or offset change was {max(max(r["clock_ns"]) for r in rows)} ns. '
             f'Clients finished before the worker recorded write completion {sum(r["clipped"] for r in rows):,} times.',
             "", "| CPU | Requests/s | Build | Scheduled µs | Worker µs | Paired vs. default | Adjusted µs | Paired vs. default |",
             "|---:|---:|---|---:|---:|---:|---:|---:|"]
    for data in captures:
        for rate in data["options"]["rates"]:
            batch = [r for r in data["trials"] if r["rate"] == rate]
            base = [r for r in batch if r["app"] == "default"]
            for name in BUILDS:
                selected = [r for r in batch if r["app"] == name]
                values = [f'{median(r["p999_us"] for r in selected):,.1f}']
                for key in ("worker_p999_ns", "active_p999_ns"):
                    values.append(f"{median(r[key] for r in selected)/1000:,.1f}")
                    ratios = [r[key]/b[key] for r, b in zip(selected, base)]
                    values.append("—" if name == "default" else f"{median(ratios)-1:+.1%} ({sum(v<1 for v in ratios)}/{len(ratios)})")
                lines.append(f'| {data["options"]["cpu"]} | {rate:,} | {name} | ' + " | ".join(values) + " |")
    lines.extend(["", "### Requests at or above scheduled p99.9", "",
                  "| Build | Also in worker tail | Before send | Before wait | In epoll | In batch | Service | Receive |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|"])
    sections = {}
    for app in (*BUILDS, "All"):
        both, shares, off, adjusted, before = summary([r for r in rows if app == "All" or r["app"] == app])
        lines.append(f"| {app} | {both} | " + " | ".join(f"{v:.2%}" for v in shares) + " |")
        sections[app] = off + adjusted
        if app == "All":
            lines.extend(["", f"The worker was off CPU for {before:.1%} of the combined time from send to service start."])
    lines.extend(["", "### Worker p99.9 before and after accounting for switches", "",
                  "| Build | Preempted | Other off CPU | Adjusted read | Adjusted handler | Adjusted write |",
                  "|---|---:|---:|---:|---:|---:|"])
    for app, values in sections.items():
        lines.append(f"| {app} | " + " | ".join(f"{v:.2%}" for v in values) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", nargs=2, type=Path)
    print(render([json.loads(path.read_text()) for path in parser.parse_args().captures]))
