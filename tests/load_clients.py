"""Exercise both benchmark clients against the same controlled loopback peer."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from cross import RUST
from posts import workload
from run import load_client


class LoadClients(unittest.TestCase):
    def check_request(self, source, case, port):
        body = case["JSON"].encode()
        wire = (f'POST {case["Path"]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n')
        expected = wire.encode() + body
        self.assertEqual(source.read(len(expected)), expected)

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

    def test_wire_and_response_validation(self):
        with load_client() as go:
            for client in (go, RUST):
                for fault in ("status", "body", "close"):
                    for phases in (False, True):
                        with self.subTest(client=client, fault=fault, phases=phases):
                            self.exercise(client, fault, phases)


if __name__ == "__main__":
    unittest.main()
