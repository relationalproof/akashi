"""Check stable poller ownership during partial requests and connection churn."""
from contextlib import ExitStack
from http.client import HTTPResponse
import os
from pathlib import Path
import socket
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from balance import snapshot
from run import server

LEAST = os.environ.get("AKASHI_LEAST_CLI")
BINARY = LEAST or "bazel-bin/cli/akashi_cli"


def registered(pid):
    total = 0
    for file in Path(f"/proc/{pid}/fdinfo").iterdir():
        try:
            total += file.read_text().count("tfd:")
        except FileNotFoundError:
            pass
    return total - 4  # one listener per worker


class Ownership(unittest.TestCase):
    def test_replacement_and_progress(self):
        with server([BINARY, "demo", "--workers", "4"], with_pid=True) as (port, pid), ExitStack() as stack:
            def connect():
                return stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=5))

            def owners():
                return snapshot(pid, port, [c.getsockname()[1] for c in clients])

            clients = [connect() for _ in range(64)]
            first = owners()
            if LEAST:
                self.assertEqual([first.count(i) for i in range(4)], [16] * 4)
            drained = max(range(4), key=first.count)
            for i, owner in enumerate(first):
                if owner == drained:
                    clients[i].close()
                else:
                    clients[i].sendall(f"GET /users/{i} HTTP/1.1\r\n".encode())
            deadline = time.monotonic() + 5
            while registered(pid) != 64 - first.count(drained):
                if time.monotonic() >= deadline:
                    self.fail("closed sockets still registered")
                time.sleep(.01)
            for i, owner in enumerate(first):
                if owner == drained:
                    clients[i] = connect()
                    clients[i].sendall(f"GET /users/{i} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
                else:
                    clients[i].sendall(b"Host: localhost\r\n\r\n")
            for i, c in enumerate(clients):
                with HTTPResponse(c) as response:
                    response.begin()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.read(), str(i).encode())
            second = owners()
            for i, owner in enumerate(first):
                if owner != drained or LEAST:
                    self.assertEqual(second[i], owner)

    @unittest.skipUnless(LEAST, "candidate only")
    def test_unread_handoffs_expire(self):
        with server([BINARY, "demo", "--workers", "4"], with_pid=True) as (port, pid), ExitStack() as stack:
            peers = [stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=16))
                     for _ in range(32)]
            snapshot(pid, port, [s.getsockname()[1] for s in peers])
            for peer in peers:
                self.assertEqual(peer.recv(1), b"")


if __name__ == "__main__":
    unittest.main()
