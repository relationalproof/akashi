"""Exercise both benchmark clients against the same controlled loopback peer."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from cross import RUST
from posts import workload
from run import load_client


class LoadClients(unittest.TestCase):
    def test_mixed_pipeline_finishes_the_cycle_and_checks_order(self):
        cases = workload()
        modes = [(False, False, None), (True, False, None)]
        if sys.platform == "linux":
            modes.extend([(True, True, None), (False, False, "blocking"), (False, False, "epoll")])
        for reverse, trace, rx, driver in ((r, *mode) for r in (False, True) for mode in modes):
            with self.subTest(reverse=reverse, trace=trace, rx=rx, driver=driver), socket.create_server(("127.0.0.1", 0)) as listener:
                listener.settimeout(5)
                port = listener.getsockname()[1]
                cfg = dict(Port=port, Clients=1, Cases=cases, Pipeline=4, BatchPercent=50, Trace=trace, Phases=trace, ReceiveTrace=rx,
                           WarmMS=0, MeasureMS=5, Meter=False, ReuseBody=False, Driver=driver)
                with subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as proc:
                    try:
                        proc.stdin.write(json.dumps(cfg).encode())
                        proc.stdin.close()
                        with listener.accept()[0] as sock, sock.makefile("rb") as source:
                            sock.settimeout(5)
                            peer_port = sock.getpeername()[1]
                            frames = []
                            # The first reply arrives after the deadline. The client
                            # must still send three singles and a complete batch.
                            for index, case in enumerate(cases):
                                self.check_request(source, case, port)
                                if not index:
                                    time.sleep(.02)
                                body = case["Body"].encode()
                                head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
                                frames.append(head.encode()+body)
                                sock.sendall(frames[-1])
                            for case in cases:
                                self.check_request(source, case, port)
                            sock.sendall(b"".join(frames[::-1] if reverse else frames))
                        self.assertEqual(proc.wait(timeout=5) == 0, not reverse)
                        if reverse:
                            self.assertIn(b"wrong or reordered", proc.stderr.read())
                            self.assertEqual(proc.stdout.read(), b"")
                        else:
                            row = json.load(proc.stdout)
                            self.assertEqual(row["single"]["socket_batches"], [4])
                            self.assertEqual(row["batch"]["socket_batches"], [1])
                            self.assertEqual(row["count"], row["outside_seconds"])
                            self.assertEqual(row["count"], 8)
                            self.assertGreaterEqual(row["single"]["p999_ns"], 20_000_000)
                            self.assertEqual("reads" in row, rx)
                            if rx:
                                (local, reads), = row["reads"]
                                self.assertEqual(local, peer_port)
                                self.assertEqual(len(reads), 4)
                                for marks, (sent, done) in zip(reads, row["timeline"][0][1]):
                                    arrival, wake, poll, first, last, tid, n = marks
                                    self.assertTrue(sent <= arrival <= first <= last <= done)
                                    self.assertTrue(sent <= poll <= first and wake <= poll)
                                    self.assertTrue(tid > 0 and n >= 1)
                            if trace:
                                (local, spans), = row["timeline"]
                                self.assertEqual(local, peer_port)
                                self.assertEqual(len(spans), 4)
                                self.assertGreaterEqual(spans[0][1] - spans[0][0], 20_000_000)
                                self.assertEqual(sorted(sum(spans, [])), sum(spans, []))
                            else:
                                self.assertNotIn("timeline", row)
                    finally:
                        if proc.poll() is None:
                            proc.kill()

    @unittest.skipUnless(sys.platform == "linux", "requires Linux epoll")
    def test_epoll_shard_progresses_while_another_body_is_partial(self):
        cases = workload()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            port = listener.getsockname()[1]
            cfg = dict(Port=port, Clients=2, Cases=cases, Pipeline=8, BatchPercent=0,
                       WarmMS=0, MeasureMS=500, Meter=False, ReuseBody=False, Driver="epoll")
            cpu = str(min(os.sched_getaffinity(0)))
            with subprocess.Popen(["taskset", "-c", cpu, RUST], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(json.dumps(cfg).encode())
                    proc.stdin.close()
                    with ExitStack() as stack:
                        sockets = [stack.enter_context(listener.accept()[0]) for _ in range(2)]
                        for sock in sockets:
                            sock.settimeout(5)
                        a, b = sockets
                        left, right = [stack.enter_context(sock.makefile("rb")) for sock in sockets]

                        def frame(case):
                            body = case["Body"].encode()
                            head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
                            return head.encode()+body

                        self.check_request(left, cases[0], port)
                        self.check_request(right, cases[1], port)
                        partial = frame(cases[0])
                        a.sendall(partial[:-1])
                        b.sendall(frame(cases[1]))
                        self.check_request(right, cases[2], port)
                        time.sleep(.55)
                        b.sendall(frame(cases[2]))
                        a.sendall(partial[-1:])
                    self.assertEqual(proc.wait(timeout=5), 0, proc.stderr.read())
                    row = json.load(proc.stdout)
                    self.assertEqual(row["workers"], 1)
                    self.assertEqual(row["single"]["socket_batches"], [1, 2])
                    self.assertIsNone(row["batch"])
                finally:
                    if proc.poll() is None:
                        proc.kill()

    @unittest.skipUnless(sys.platform == "linux", "requires sched_setaffinity")
    def test_worker_affinity_is_opt_in_and_checked(self):
        pool = sorted(os.sched_getaffinity(0))[:2]
        if len(pool) != 2:
            self.skipTest("needs two logical CPUs")
        case = workload()[0]
        for pin, workers in ((False, 2), (True, 2), (True, 1)):
            with self.subTest(pin=pin, workers=workers), socket.create_server(("127.0.0.1", 0)) as listener:
                port = listener.getsockname()[1]
                listener.settimeout(5)
                cfg = dict(Port=port, Clients=1, Cases=[case], Pipeline=8, BatchPercent=0, PinWorkers=pin,
                           WarmMS=0, MeasureMS=5, Meter=False, ReuseBody=False)
                with subprocess.Popen(["taskset", "-c", ",".join(map(str, pool)), RUST],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      env=dict(os.environ, TOKIO_WORKER_THREADS=str(workers))) as proc:
                    proc.stdin.write(json.dumps(cfg).encode())
                    proc.stdin.close()
                    with listener.accept()[0] as sock, sock.makefile("rb") as source:
                        sock.settimeout(5)
                        if workers == 2:
                            self.check_request(source, case, port)
                            time.sleep(.02)
                            body = case["Body"].encode()
                            sock.sendall(f'HTTP/1.1 {case["Status"]} OK\r\nContent-Length: {len(body)}\r\n\r\n'.encode()+body)
                        else:
                            self.assertEqual(sock.recv(1), b"")
                    code = proc.wait(timeout=5)
                    if workers != 2:
                        self.assertNotEqual(code, 0)
                        self.assertIn(b"one Tokio worker", proc.stderr.read())
                        continue
                    self.assertEqual(code, 0, proc.stderr.read())
                    rows = json.load(proc.stdout)["placement"]
                    self.assertEqual([r["mask"] for r in rows], [[c] for c in pool] if pin else [pool, pool])
                    self.assertEqual(len({r["tid"] for r in rows}), workers)

    def test_mixed_pipeline_rejects_ambiguous_configs(self):
        cfg = dict(Port=0, Clients=1, Cases=workload(), Pipeline=32, BatchPercent=50,
                   WarmMS=0, MeasureMS=5, Meter=False, ReuseBody=False)
        for change in (dict(Pipeline=None), dict(Pipeline=1), dict(BatchPercent=101), dict(ReceiveTrace=True),
                       dict(Driver="epoll", Trace=True, Phases=True), dict(Driver="blocking", BatchPercent=None),
                       dict(Driver="other"), dict(Driver="epoll", PinWorkers=True),
                       dict(PinWorkers=False, BatchPercent=None),
                       dict(PipelineCycle=True), dict(PipelineSingles=1)):
            with self.subTest(change=change):
                result = subprocess.run([RUST], input=json.dumps({**cfg, **change}).encode(),
                                        capture_output=True, timeout=5)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"unsupported benchmark configuration", result.stderr)

    def test_pipeline_sends_whole_batch_before_reading(self):
        cases = workload()
        for bad_order in (False, True):
            with self.subTest(bad_order=bad_order), socket.create_server(("127.0.0.1", 0)) as listener:
                listener.settimeout(5)
                port = listener.getsockname()[1]
                cfg = dict(Port=port, Clients=1, Cases=cases, Pipeline=4, WarmMS=0,
                           MeasureMS=5, Meter=False, ReuseBody=False)
                with subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as proc:
                    try:
                        proc.stdin.write(json.dumps(cfg).encode())
                        proc.stdin.close()
                        with listener.accept()[0] as sock, sock.makefile("rb") as source:
                            sock.settimeout(5)
                            frames = []
                            for case in cases:
                                self.check_request(source, case, port)
                                body = case["Body"].encode()
                                head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
                                frames.append(head.encode()+body)
                            time.sleep(.02)
                            if bad_order:
                                frames.reverse()
                            sock.sendall(b"".join(frames))
                        self.assertEqual(proc.wait(timeout=5) == 0, not bad_order)
                        if bad_order:
                            self.assertEqual(proc.stdout.read(), b"")
                        else:
                            result = json.load(proc.stdout)
                            self.assertEqual((result["batches"], result["count"]), (1, 4))
                            self.assertEqual((result["seconds"], result["outside_seconds"]), ([], 4))
                            self.assertGreaterEqual(result["elapsed_ns"], 20_000_000)
                    finally:
                        if proc.poll() is None:
                            proc.kill()

    def test_two_depths_share_a_window_and_drain_independently(self):
        cases = workload()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            port = listener.getsockname()[1]
            cfg = dict(Port=port, Clients=2, Cases=cases, Pipeline=32, PipelineSingles=1,
                       WarmMS=0, MeasureMS=5, Meter=False, ReuseBody=False)
            with subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(json.dumps(cfg).encode())
                    proc.stdin.close()
                    with listener.accept()[0] as single, listener.accept()[0] as burst:
                        single.settimeout(5)
                        burst.settimeout(5)
                        with single.makefile("rb") as a, burst.makefile("rb") as b:
                            def reply(case):
                                body = case["Body"].encode()
                                return (f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
                                        .encode() + body)

                            self.check_request(a, cases[0], port)
                            batch = (cases[1:] + cases[:1]) * 8
                            for case in batch:
                                self.check_request(b, case, port)
                            time.sleep(.02)
                            # The single must finish its case cycle while the burst waits.
                            single.sendall(reply(cases[0]))
                            for case in cases[1:]:
                                self.check_request(a, case, port)
                                single.sendall(reply(case))
                            burst.sendall(b"".join(map(reply, batch)))
                    self.assertEqual(proc.wait(timeout=5), 0)
                    data = json.load(proc.stdout)
                    self.assertEqual((data["count"], data["outside_seconds"]), (36, 36))
                    for key, count in (("single", 4), ("burst", 1)):
                        self.assertEqual(data[key]["socket_batches"], [count])
                        self.assertGreaterEqual(data[key]["p999_ns"], 20_000_000)
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_rejects_incompatible_depth_groups(self):
        cfg = dict(Port=0, Clients=2, Cases=workload(), Pipeline=32, PipelineSingles=1,
                   WarmMS=0, MeasureMS=5, Meter=False, ReuseBody=False)
        for invalid in (dict(Pipeline=1), dict(PipelineCycle=True), dict(PipelineSingles=0),
                        dict(PipelineSingles=3), dict(Cases=workload()[:2])):
            result = subprocess.run([RUST], input=json.dumps({**cfg, **invalid}), text=True,
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unsupported benchmark configuration", result.stderr)

    def test_pipeline_drains_whole_depth_cycle(self):
        cases = workload()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            port = listener.getsockname()[1]
            cfg = dict(Port=port, Clients=1, Cases=cases, Pipeline=32, PipelineCycle=True,
                       WarmMS=0, MeasureMS=5, Meter=False, ReuseBody=False)
            with subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(json.dumps(cfg).encode())
                    proc.stdin.close()
                    with listener.accept()[0] as sock, sock.makefile("rb") as source:
                        sock.settimeout(5)
                        for i, batch in enumerate([cases * 8, cases * 8, *[[c] for c in cases]]):
                            frames = []
                            for case in batch:
                                self.check_request(source, case, port)
                                body = case["Body"].encode()
                                head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
                                frames.append(head.encode() + body)
                            if i == 0:
                                time.sleep(.02)
                            sock.sendall(b"".join(frames))
                    self.assertEqual(proc.wait(timeout=5), 0)
                    result = json.load(proc.stdout)
                    self.assertEqual(result["widths"], [32, 32, 1, 1, 1, 1])
                    self.assertEqual(result["cycles"], 1)
                    self.assertEqual((result["count"], result["outside_seconds"]), (68, 68))
                    self.assertGreaterEqual(result["step_p99_ns"][0], 20_000_000)
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def check_request(self, source, case, port):
        body = case["JSON"].encode()
        wire = (f'POST {case["Path"]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n')
        expected = wire.encode() + body
        self.assertEqual(source.read(len(expected)), expected)

    def test_window_returns_one_slot_per_reply_across_warmup(self):
        cases = workload()
        frames = []
        for case in cases:
            body = case["Body"].encode()
            head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
            frames.append(head.encode() + body)
        with ExitStack() as stack:
            listener = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
            listener.settimeout(5)
            port = listener.getsockname()[1]
            cfg = dict(Port=port, Clients=1, Cases=cases, WarmMS=1, MeasureMS=4, Rate=1000,
                       Meter=False, ReuseBody=False, Window=2, Trace=True, Phases=True)
            proc = stack.enter_context(subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            stack.callback(proc.kill)
            proc.stdin.write(json.dumps(cfg).encode())
            proc.stdin.close()
            sock = stack.enter_context(listener.accept()[0])
            sock.settimeout(5)
            source = stack.enter_context(sock.makefile("rb"))
            self.check_request(source, cases[0], port)
            self.check_request(source, cases[1], port)
            # Hold the final byte of the warmup frame beyond all five deadlines.
            sock.sendall(frames[0][:-1])
            sock.settimeout(.03)
            with self.assertRaises(socket.timeout):
                sock.recv(1)
            sock.settimeout(5)
            sock.sendall(frames[0][-1:])
            self.check_request(source, cases[2], port)
            sock.sendall(frames[1] + frames[2][:9])
            self.check_request(source, cases[3], port)
            sock.sendall(frames[2][9:])
            self.check_request(source, cases[0], port)
            sock.sendall(frames[3] + frames[0])
            self.assertEqual(proc.wait(timeout=5), 0)
            result = json.load(proc.stdout)
            self.assertEqual(result["window"], 2)
            self.assertEqual(result["send_occupancy"], [0, 4])
            self.assertEqual(result["past_end"], 4)
            self.assertLessEqual(result["backlog"][-1]["in_flight"], 1)
            [(_, rows)] = result["timeline"]
            self.assertEqual(len(rows), 4)
            for i, marks in enumerate(rows):
                self.assertEqual(marks, sorted(marks))
                self.assertEqual(marks[0] - rows[0][0], i * 1_000_000)
                if i >= 2:
                    self.assertEqual(marks[2], max(marks[1], rows[i-2][-1]))
            self.assertGreater(rows[1][2] - rows[1][0], 20_000_000)

    def test_window_rejects_wrong_order_and_truncated_frames(self):
        cases = workload()
        second = cases[1]["Body"].encode()
        reordered = f"HTTP/1.1 201 OK\r\nContent-Length: {len(second)}\r\n\r\n".encode() + second
        for bad in (reordered, b"HTTP/1.1 201 OK\r\nContent-Length: 1\r\n\r\n",
                    b"HTTP/1.1 201 OK\r\nContent-Length: 1\r\n\r\nx",
                    b"HTTP/1.1 400 Bad\r\nContent-Length: 0\r\n\r\n",
                    b"HTTP/1.1 201 OK\r\nContent-Length: 8192\r\n\r\n"):
            with self.subTest(bad=bad), ExitStack() as stack:
                listener = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
                listener.settimeout(5)
                port = listener.getsockname()[1]
                cfg = dict(Port=port, Clients=1, Cases=cases, WarmMS=0, MeasureMS=2, Rate=1000,
                           Window=2, Meter=False, ReuseBody=False)
                proc = stack.enter_context(subprocess.Popen([RUST], stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                stack.callback(proc.kill)
                proc.stdin.write(json.dumps(cfg).encode())
                proc.stdin.close()
                sock = stack.enter_context(listener.accept()[0])
                sock.settimeout(5)
                source = stack.enter_context(sock.makefile("rb"))
                for case in cases[:2]:
                    self.check_request(source, case, port)
                sock.sendall(bad)
                sock.shutdown(socket.SHUT_WR)
                self.assertNotEqual(proc.wait(timeout=5), 0)
                self.assertEqual(proc.stdout.read(), b"")

    def test_invalid_paced_window(self):
        cfg = dict(Port=1, Clients=1, Cases=workload(), WarmMS=0, MeasureMS=2, Rate=1000,
                   Window=2, Meter=False, ReuseBody=False)
        for changes in (dict(Window=0), dict(Window=65), dict(Rate=None), dict(Pipeline=2)):
            proc = subprocess.run([RUST], input=json.dumps({**cfg, **changes}), text=True,
                                  capture_output=True, timeout=5)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("unsupported benchmark configuration", proc.stderr)

    def test_paced_sockets_drain_independently(self):
        cases = workload()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            port = listener.getsockname()[1]
            config = dict(Port=port, Clients=2, Cases=cases, WarmMS=0, MeasureMS=8,
                          Rate=1000, Meter=False, ReuseBody=False)
            with subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(json.dumps(config).encode())
                    proc.stdin.close()
                    with listener.accept()[0] as first, listener.accept()[0] as second:
                        # Leave the first socket blocked until every odd slot completes.
                        for index, conn in ((1, second), (0, first)):
                            conn.settimeout(5)
                            with conn.makefile("rb") as source:
                                for case in cases[index::2] * 2:
                                    self.check_request(source, case, port)
                                    payload = case["Body"].encode()
                                    head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(payload)}\r\n\r\n'
                                    conn.sendall(head.encode() + payload)
                    self.assertEqual(proc.wait(timeout=5), 0)
                    self.assertEqual(json.load(proc.stdout)["count"], 8)
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def exercise(self, client, fault, phases, paced=False, cpus=None):
        cases = workload()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(10)
            port = listener.getsockname()[1]
            config = dict(Port=port, Clients=1, Cases=cases, WarmMS=0, MeasureMS=5000,
                          Meter=False, ReuseBody=False, Trace=phases, Phases=phases)
            if paced:
                # One warmup plus four measured requests, five in total.
                config.update(Rate=1000, WarmMS=1, MeasureMS=4)
            command = [client]
            if cpus:
                config["PacerCpu"] = cpus[0]
                command = ["taskset", "-c", str(cpus[1]), client]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(json.dumps(config).encode())
                    proc.stdin.close()
                    conn, _ = listener.accept()
                    with conn, conn.makefile("rb") as source:
                        conn.settimeout(5)
                        # One complete cycle verifies the case order and 400 path.
                        # Keep the peer open after the bad response to distinguish
                        # validation errors from a failure on the next network read.
                        for i, case in enumerate([*cases, cases[0]]):
                            self.check_request(source, case, port)
                            if not fault and i == 0:
                                # Hold warmup until all measured arrivals are overdue.
                                time.sleep(0.03)
                            status = case["Status"]
                            payload = case["Body"].encode()
                            extra = ""
                            if fault and i == len(cases):
                                if fault == "status":
                                    status = 200
                                elif fault == "body":
                                    payload = b"!" + payload[1:]
                                else:
                                    extra = "Connection: close\r\n"
                            head = f"HTTP/1.1 {status} Result\r\n{extra}Content-Length: {len(payload)}\r\n\r\n"
                            conn.sendall(head.encode() + payload)
                        self.assertEqual(source.read(1), b"")
                    if not fault:
                        self.assertEqual(proc.wait(timeout=5), 0)
                        return json.load(proc.stdout)
                    self.assertNotEqual(proc.wait(timeout=5), 0)
                    self.assertEqual(proc.stdout.read(), b"")
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_socket_map_and_rotation(self):
        cases = workload()
        with ExitStack() as stack:
            listener = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
            listener.settimeout(5)
            port = listener.getsockname()[1]
            control = stack.enter_context(socket.socket(socket.AF_UNIX))
            path = stack.enter_context(tempfile.TemporaryDirectory()) + "/ports"
            control.bind(path)
            control.listen(1)
            control.settimeout(5)
            config = dict(Port=port, Clients=4, Cases=cases, WarmMS=0, MeasureMS=16, Rate=1000,
                          RotateCases=True, SocketMap=path, Meter=False, ReuseBody=False)
            proc = stack.enter_context(subprocess.Popen([RUST], stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            stack.callback(proc.kill)
            proc.stdin.write(json.dumps(config).encode())
            proc.stdin.close()
            conns = [stack.enter_context(listener.accept()[0]) for _ in range(4)]
            for c in conns:
                c.settimeout(5)
            readers = [stack.enter_context(c.makefile("rb")) for c in conns]
            with control.accept()[0] as sock:
                sock.settimeout(5)
                with sock.makefile("rb") as source:
                    self.assertEqual(json.load(source), [c.getpeername()[1] for c in conns])
                sock.sendall(b"[3,3,3,3]")
            for cycle in range(4):
                for i, c in enumerate(conns):
                    case = cases[(cycle + i) % 4]
                    self.check_request(readers[i], case, port)
                    body = case["Body"].encode()
                    head = f'HTTP/1.1 {case["Status"]} Result\r\nContent-Length: {len(body)}\r\n\r\n'
                    c.sendall(head.encode() + body)
            self.assertEqual(proc.wait(timeout=5), 0)
            data = json.load(proc.stdout)
            self.assertEqual(data["count"], 16)
            self.assertEqual(data["tail_by_worker"][3], data["tail999"]["count"])

    def test_distinct_pacer_and_worker_masks(self):
        cpus = sorted(os.sched_getaffinity(0))
        if len(cpus) < 2:
            self.skipTest("requires two allowed CPUs")
        data = self.exercise(RUST, None, False, paced=True, cpus=cpus)
        self.assertEqual(data["affinity"]["pacer"], str(cpus[0]))
        self.assertEqual(data["affinity"]["workers"], [str(cpus[1])] * data["threads"])

    def test_paced_drain_and_validation(self):
        data = self.exercise(RUST, None, False, paced=True)
        self.assertEqual((data["warm_count"], data["count"], data["past_end"]), (1, 4, 4))
        self.assertEqual([sum(q.values()) for q in data["backlog"]], [1, 2, 3, 4])
        self.assertTrue(all(q["in_flight"] == 0 for q in data["backlog"]))
        self.assertGreater(data["drain_us"], 20000)
        self.assertGreater(data["lag_p50_us"], 20000)
        self.assertGreater(data["p50_us"], data["lag_p50_us"])
        self.assertNotIn("rps", data)
        tail = data["tail999"]
        self.assertEqual(tail["cutoff_ns"] / 1000, data["p999_us"])
        self.assertEqual(tail["total_ns"], sum(tail[k + "_ns"] for k in
                         ("release", "busy", "dispatch", "response")))
        for fault in ("status", "body", "close"):
            with self.subTest(fault=fault):
                self.exercise(RUST, fault, False, paced=True)

    def test_paced_timeline(self):
        data = self.exercise(RUST, None, True, paced=True)
        [(port, rows)] = data["timeline"]
        self.assertGreater(port, 0)
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(data["clock_ns"]), 3)
        for i, marks in enumerate(rows):
            self.assertEqual(len(marks), 5)
            self.assertEqual(marks, sorted(marks))
            self.assertEqual(marks[0] - rows[0][0], i * 1_000_000)
            if i:
                self.assertEqual(marks[2], max(marks[1], rows[i-1][-1]))
        self.assertEqual(max(r[-1] - r[0] for r in rows), data["tail999"]["cutoff_ns"])
        self.exercise(RUST, "body", True, paced=True)

    def test_wire_and_response_validation(self):
        with load_client() as go:
            for client in (go, RUST):
                for fault in ("status", "body", "close"):
                    for phases in (False, True):
                        with self.subTest(client=client, fault=fault, phases=phases):
                            self.exercise(client, fault, phases)


if __name__ == "__main__":
    unittest.main()
