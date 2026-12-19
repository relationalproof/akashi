"""Socket regressions for single and multi-worker epoll loops, using only loopback."""
import concurrent.futures
from pathlib import Path
import http.client
import json
import socket
import subprocess
import time
import unittest


class Workers(unittest.TestCase):
    def test_invalid_counts(self):
        for count in ["0", "65", "abc"]:
            run = subprocess.run(["bazel-bin/akashi", "demo", "--workers", count],
                                 capture_output=True, timeout=4)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(run.stdout, b"")

    def test_distribution(self):
        with subprocess.Popen(["bazel-bin/akashi", "demo", "--workers", "4"],
                              stdout=subprocess.PIPE) as server:
            clients = []
            try:
                addr = ("127.0.0.1", int(server.stdout.readline()))
                # Keep every client connected so all listener queues remain observable.
                for i in range(96):
                    c = http.client.HTTPConnection(*addr, timeout=4)
                    clients.append(c)
                    c.request("GET", f"/users/{i}")
                for i, c in enumerate(clients):
                    self.assertEqual(c.getresponse().read(), str(i).encode())
                proc = Path(f"/proc/{server.pid}")
                self.assertEqual(len(list((proc / "task").iterdir())), 4)
                counts = [f.read_text().count("tfd:") for f in (proc / "fdinfo").iterdir()]
                # One registration per worker is its listener.
                occupied = [n - 1 for n in counts if n]
                self.assertEqual(len(occupied), 4)
                self.assertGreater(min(occupied), 0)
                self.assertEqual(sum(occupied), len(clients))
                for c in clients:
                    c.request("GET", "/health")
                    self.assertEqual(c.getresponse().read(), b"ok")
            finally:
                for c in clients:
                    c.close()
                server.terminate()


class Runtime(unittest.TestCase):
    def setUp(self):
        self.server = subprocess.Popen(["bazel-bin/akashi", "demo"], stdout=subprocess.PIPE)
        self.addCleanup(self.server.__exit__, None, None, None)
        self.addCleanup(self.server.terminate)
        self.addr = ("127.0.0.1", int(self.server.stdout.readline()))

    def connect(self):
        return socket.create_connection(self.addr, timeout=5)

    def health(self):
        with self.connect() as sock:
            sock.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            with sock.makefile("rb") as source:
                response = source.read()
        self.assertTrue(response.startswith(b"HTTP/1.1 200 OK"))
        self.assertTrue(response.endswith(b"\r\n\r\nok"))
        return response

    def test_json_and_middleware(self):
        conn = http.client.HTTPConnection(*self.addr, timeout=3)
        self.addCleanup(conn.close)
        for path, status, data in [
            ("/api/42?tab=a", 200, {"id": "42", "path": "/api/42"}),
            ("/api/blocked", 403, {"error": "denied"}),
            ("/api/hello", 200, {"id": "hello", "path": "/api/hello"}),
        ]:
            conn.request("GET", path)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            self.assertEqual(response.getheader("Content-Type"), "application/json")
            self.assertEqual(json.loads(response.read()), data)

    def test_fragmentation_and_churn(self):
        proc = Path(f"/proc/{self.server.pid}")
        baseline = len(list((proc / "fd").iterdir()))
        with self.connect() as slow:
            slow.sendall(b"GET /users/")
            with concurrent.futures.ThreadPoolExecutor(16) as pool:
                list(pool.map(lambda _: self.health(), range(256)))
            self.assertEqual(len(list((proc / "task").iterdir())), 1)
            slow.sendall(b"17 HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r")
            self.health()
            slow.sendall(b"\n")
            with slow.makefile("rb") as source:
                self.assertTrue(source.read().endswith(b"\r\n\r\n17"))
        self.assertEqual(len(list((proc / "fd").iterdir())), baseline)

    def test_reject_and_recover(self):
        requests = [
            b"POST / HTTP/1.1\r\nHost: x",
            b"GET / HTTP/1.0\r\nHost: x",
            b"GET /a b HTTP/1.1\r\nHost: x",
            b"GET relative HTTP/1.1\r\nHost: x",
            b"GET / HTTP/1.1\r\nHost:  ",
            b"GET / HTTP/1.1\r\nHost: x\r\nBad Header: x",
            b"GET / HTTP/1.1\r\nHost: x\r\nBad",
            b"GET / HTTP/1.1\r\nHost: x\r\nBad: a\nb",
            b"GET /\xff HTTP/1.1\r\nHost: x",
        ]
        for request in requests:
            with self.subTest(request=request), self.connect() as sock:
                sock.sendall(request + b"\r\n\r\n")
                with sock.makefile("rb") as source:
                    response = source.read()
                self.assertTrue(response.startswith(b"HTTP/1.1 400 "))
                self.assertIn(b"Connection: close", response)
        self.health()

    def test_all_split_points(self):
        request = b"GET /users/abc?x=1 HTTP/1.1\r\nhOsT: x\r\nConnection: keep-alive, CLOSE\r\n\r\n"
        for i in range(1, len(request)):
            with self.subTest(split=i), self.connect() as sock:
                sock.sendall(request[:i])
                # Interleave a complete exchange before supplying the suffix.
                self.health()
                sock.sendall(request[i:])
                with sock.makefile("rb") as source:
                    self.assertTrue(source.read().endswith(b"\r\n\r\nabc"))

    def test_idle_cleanup(self):
        with self.connect() as sock:
            sock.settimeout(14)
            start = time.monotonic()
            sock.sendall(b"GET /incomplete")
            self.assertEqual(sock.recv(1), b"")
            self.assertGreaterEqual(time.monotonic() - start, 9.5)
        self.health()

    def test_backpressure(self):
        # One client pipelines more than the kernel send buffer without reading.
        # A different client must still get a complete response.
        with self.connect() as slow, concurrent.futures.ThreadPoolExecutor(1) as pool:
            slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
            request = b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n"
            count = 100000
            def write():
                slow.sendall(request * count)
                slow.shutdown(socket.SHUT_WR)
            writer = pool.submit(write)
            time.sleep(0.1)
            response = self.health().replace(b"Connection: close\r\n", b"")
            with slow.makefile("rb") as source:
                received = source.read()
            writer.result()
            self.assertEqual(len(received), len(response) * count)
            self.assertTrue(received == response * count)

    def test_header_limit_and_close(self):
        prefix = b"GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\nX: "
        good = prefix + b"x" * (8192 - len(prefix) - 4) + b"\r\n\r\n"
        with self.connect() as sock:
            sock.sendall(good)
            with sock.makefile("rb") as source:
                self.assertTrue(source.read().endswith(b"\r\n\r\nok"))
        with self.connect() as sock:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n" * 2)
            with sock.makefile("rb") as source:
                self.assertEqual(source.read().count(b"HTTP/1.1"), 1)


if __name__ == "__main__":
    unittest.main()
