"""Exercise both benchmark clients against the same controlled loopback peer."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from cross import RUST
from posts import workload
from run import load_client


class LoadClients(unittest.TestCase):
    def exercise(self, client, fault, phases):
        cases = workload()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(10)
            port = listener.getsockname()[1]
            config = dict(Port=port, Clients=1, Cases=cases, WarmMS=0, MeasureMS=5000,
                          Meter=False, ReuseBody=False, Trace=phases, Phases=phases)
            with subprocess.Popen([client], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
                            body = case["JSON"].encode()
                            wire = (f'POST {case["Path"]} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                                    f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n')
                            expected = wire.encode() + body
                            self.assertEqual(source.read(len(expected)), expected)
                            status = case["Status"]
                            payload = case["Body"].encode()
                            extra = ""
                            if i == len(cases):
                                if fault == "status":
                                    status = 200
                                elif fault == "body":
                                    payload = b"!" + payload[1:]
                                else:
                                    extra = "Connection: close\r\n"
                            head = f"HTTP/1.1 {status} Result\r\n{extra}Content-Length: {len(payload)}\r\n\r\n"
                            conn.sendall(head.encode() + payload)
                        self.assertEqual(source.read(1), b"")
                    self.assertNotEqual(proc.wait(timeout=5), 0)
                    self.assertEqual(proc.stdout.read(), b"")
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_wire_and_response_validation(self):
        with load_client() as go:
            for client in (go, RUST):
                for fault in ("status", "body", "close"):
                    for phases in (False, True):
                        with self.subTest(client=client, fault=fault, phases=phases):
                            self.exercise(client, fault, phases)


if __name__ == "__main__":
    unittest.main()
