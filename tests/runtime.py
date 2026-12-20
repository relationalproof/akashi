"""Socket regressions for single and multi-worker epoll loops, using only loopback."""
import concurrent.futures
from contextlib import contextmanager
from pathlib import Path
import http.client
import json
import os
import random
import signal
import socket
import subprocess
import tempfile
import time
import unittest


class OpenAPI(unittest.TestCase):
    def test_demo_contract(self):
        raw = subprocess.check_output(["bazel-bin/cli/akashi_cli", "openapi"], timeout=5)
        doc = json.loads(raw)
        self.assertEqual(doc["openapi"], "3.1.0")
        paths = doc["paths"]
        self.assertIn("get", paths["/"])
        self.assertEqual(set(paths["/api/{id}"]), {"parameters", "get", "post", "put", "delete"})
        item = paths["/v1/users/{id}/posts/{post_id}"]
        self.assertEqual([p["name"] for p in item["parameters"]], ["id", "post_id"])
        for param in item["parameters"]:
            self.assertEqual(param["in"], "path")
            self.assertTrue(param["required"])
        body = item["post"]["requestBody"]
        self.assertTrue(body["required"])
        schema = body["content"]["application/json"]["schema"]
        self.assertEqual(schema["required"], ["title"])
        self.assertEqual(schema["properties"]["title"],
                         {"type": "string", "minLength": 0, "maxLength": 65536})
        self.assertIn("400", item["post"]["responses"])
        self.assertEqual(doc["x-akashi-wildcards"], [{"method": "GET", "pattern": "/users/*"}])


class Hello(unittest.TestCase):
    def test_standalone_example(self):
        with subprocess.Popen(["bazel-bin/examples/hello/hello"], stdout=subprocess.PIPE) as server:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", int(server.stdout.readline()), timeout=4)
                self.addCleanup(conn.close)
                for method, path, body, expected in [
                    ("GET", "/health", None, b"ok"),
                    ("GET", "/api/42", None, b'{"id":"42"}'),
                    ("POST", "/size", b"abc", b"3"),
                ]:
                    conn.request(method, path, body)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.read(), expected)
            finally:
                server.terminate()


class Workers(unittest.TestCase):
    def test_invalid_counts(self):
        for count in ["0", "65", "abc"]:
            run = subprocess.run(["bazel-bin/cli/akashi_cli", "demo", "--workers", count],
                                 capture_output=True, timeout=4)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(run.stdout, b"")

    def test_distribution(self):
        with subprocess.Popen(["bazel-bin/cli/akashi_cli", "demo", "--workers", "4"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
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
                ids = set()
                for c in clients:
                    c.request("GET", "/v1/items/42")
                    response = c.getresponse()
                    ids.add(int(response.getheader("X-Request-ID")))
                    self.assertEqual(json.load(response)["id"], "42")
                self.assertEqual(ids, set(range(1, len(clients) + 1)))
            finally:
                for c in clients:
                    c.close()
                server.terminate()


class Runtime(unittest.TestCase):
    def setUp(self):
        self.log = tempfile.TemporaryFile()
        self.addCleanup(self.log.close)
        binary = os.environ.get("AKASHI_TEST_BINARY", "bazel-bin/cli/akashi_cli")
        self.server = subprocess.Popen([binary, "demo"], stdout=subprocess.PIPE, stderr=self.log)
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

    def test_accepted_socket_flags(self):
        root = Path(f"/proc/{self.server.pid}")
        conn = http.client.HTTPConnection(*self.addr, timeout=5)
        try:
            conn.request("GET", "/health")
            self.assertEqual(conn.getresponse().read(), b"ok")
            sockets = [p.name for p in (root / "fd").iterdir() if os.readlink(p).startswith("socket:")]
            self.assertEqual(len(sockets), 2)
            expected = os.O_NONBLOCK | os.O_CLOEXEC
            for fd in sockets:
                fields = dict(line.split(":", 1) for line in (root / "fdinfo" / fd).read_text().splitlines())
                self.assertEqual(int(fields["flags"], 8) & expected, expected)
        finally:
            conn.close()

    def test_duplicate_preflight_fields(self):
        conn = http.client.HTTPConnection(*self.addr, timeout=3)
        self.addCleanup(conn.close)
        for name, value, status in [
            ("Origin", "https://example.org", 403),
            ("Access-Control-Request-Method", "POST", 403),
            ("Access-Control-Request-Headers", "Authorization", 403),
            ("Access-Control-Request-Headers", "X-Request-ID", 204),
        ]:
            with self.subTest(name=name, value=value):
                conn.putrequest("OPTIONS", "/v1/users/42/posts/7")
                conn.putheader("Origin", "https://example.org")
                conn.putheader("Access-Control-Request-Method", "POST")
                conn.putheader("Access-Control-Request-Headers", "Content-Type")
                conn.putheader(name.lower(), value)
                conn.endheaders()
                response = conn.getresponse()
                self.assertEqual(response.status, status)
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"),
                                 "https://example.org" if status == 204 else None)
                response.read()

    def test_builtin_middleware(self):
        conn = http.client.HTTPConnection(*self.addr, timeout=3)
        self.addCleanup(conn.close)
        origin = "https://example.org"
        path = "/v1/users/42/posts/7"
        headers = {"Origin": origin, "Access-Control-Request-Method": "POST",
                   "Access-Control-Request-Headers": "content-type, X-request-id"}
        conn.request("OPTIONS", path, headers=headers)
        response = conn.getresponse()
        self.assertEqual(response.status, 204)
        self.assertEqual(response.read(), b"")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), origin)
        self.assertEqual(response.getheader("Access-Control-Allow-Methods"), "POST")
        self.assertIn("Origin", response.getheader("Vary"))
        for target, override in [
            ("/missing", {}), (path, {"Origin": "https://example.org.invalid"}),
            (path, {"Access-Control-Request-Method": "GET"}),
            (path, {"Access-Control-Request-Headers": "Content-Type, Authorization"}),
        ]:
            conn.request("OPTIONS", target, headers=headers | override)
            response = conn.getresponse()
            self.assertEqual(response.status, 403)
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            self.assertIn("Origin", response.getheader("Vary"))
            response.read()
        conn.request("GET", "/v1/items/42?secret=private", headers={"Origin": origin, "X-Request-ID": "external"})
        response = conn.getresponse()
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), origin)
        self.assertEqual(response.getheader("X-Request-ID"), "1")
        self.assertEqual(json.load(response)["request_id"], "external")
        conn.request("POST", path, b'{"title":false}', {"Origin": "https://other.example"})
        response = conn.getresponse()
        self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
        self.assertEqual(response.getheader("X-Request-ID"), "2")
        self.assertEqual(response.status, 400)
        self.assertEqual(json.load(response)["field"], "title")
        self.log.seek(0)
        log = self.log.read()
        self.assertIn(b'id=1 method=GET path="/v1/items/42" status=200 elapsed_us=', log)
        self.assertIn(b'id=2 method=POST', log)
        self.assertNotIn(b"private", log)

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

    def test_grouped_request_context(self):
        conn = http.client.HTTPConnection(*self.addr, timeout=4)
        self.addCleanup(conn.close)
        conn.request("GET", "/v1/items/42?q=A+B%26C&q=skip&tag=x&tag=y", headers={"X-Request-ID": "demo"})
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read()),
                         {"id": "42", "q": "A B&C", "tags": "2", "request_id": "demo"})
        for path, status, body in [
            ("/v1/items/a", 403, b"blocked"),
            ("/v10/items/a", 404, b"not found"),
            ("/v1/unknown", 404, b"not found"),
            ("/health", 200, b"ok"),
        ]:
            conn.request("GET", path, headers={"X-DEMO-block": "yes"})
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            self.assertEqual(response.read(), body)
        conn.request("GET", "/v1/items/a")
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read()), {"id": "a", "q": "", "tags": "0", "request_id": ""})

    def test_json_posts_and_response_headers(self):
        conn = http.client.HTTPConnection(*self.addr, timeout=4)
        self.addCleanup(conn.close)
        conn.request("GET", "/v1/start")
        redirect = conn.getresponse()
        self.assertEqual(redirect.status, 302)
        self.assertEqual(redirect.getheader("Location"), "/v1/items/42")
        self.assertEqual(redirect.headers.get_all("Set-Cookie"), [
            "theme=light; Path=/; HttpOnly; SameSite=Lax",
            "language=en; Path=/; HttpOnly; SameSite=Lax",
        ])
        self.assertEqual(redirect.read(), b"")
        path = "/v1/users/42/posts/7?source=test"
        headers = {"Content-Type": "application/json"}
        for body in [b'{"title":"first","ti\\u0074le":"second"}',
                     b'{"title": 7}', b'{"title":"\xff"}', b'{"title":"abc"} extra',
                     b'{"title":"bad",}', b'[]', b"[" * 65 + b"]" * 65]:
            conn.request("POST", path, body, headers)
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            self.assertIsNone(response.getheader("X-Route"))
            self.assertIn("error", json.loads(response.read()))
        for title in ["hello", "台灣 😀", "line\n2", "x" * 12000]:
            data = json.dumps({"title": title, "options": [False, None, {"x": 1}]}).encode()
            conn.request("POST", path, data, headers)
            response = conn.getresponse()
            self.assertEqual(response.status, 201)
            self.assertEqual(response.getheader("X-Route"), "user-post")
            self.assertIsNone(response.getheader("Set-Cookie"))
            self.assertEqual(json.loads(response.read()), {"user": "42", "post": "7", "title": title})
        conn.request("POST", "/v1/users//posts/7", b"{}", headers)
        response = conn.getresponse()
        self.assertEqual(response.status, 404)
        response.read()
        self.assertIsNotNone(conn.sock)

    def test_json_round_trips(self):
        # Exercise both UTF-8 and ASCII-escaped input against Python's JSON codec.
        rng = random.Random(5081)
        alphabet = ' ab:+/&=#Aʃ近😀𝄞"\\' + ''.join(map(chr, range(32)))

        def string():
            return ''.join(rng.choice(alphabet) for _ in range(rng.randrange(180)))

        def metadata(depth):
            if depth == 0:
                return rng.choice([False, True, None, rng.randint(-10**25, 10**25), rng.random(), string()])
            return [metadata(depth - 1), {string(): metadata(depth - 1)}]

        conn = http.client.HTTPConnection(*self.addr, timeout=5)
        self.addCleanup(conn.close)
        for i in range(200):
            title = string()
            document = dict(title=title, meta=metadata(i % 5))
            data = json.dumps(document, ensure_ascii=bool(i % 2)).encode()
            conn.request("POST", f"/v1/users/{i}/posts/{i+1}", data, {"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 201)
            self.assertEqual(json.loads(response.read()), {"title": title, "user": str(i), "post": str(i+1)})

    def test_mixed_pipeline(self):
        with self.connect() as sock, sock.makefile("rb") as source:
            sock.sendall(b"PUT /api/a HTTP/1.1\r\nHost: x\r\nContent-Length: 7\r\n\r\na\r\n\r\n")
            self.health()
            sock.settimeout(0.1)
            with self.assertRaises(socket.timeout):
                sock.recv(1)
            sock.settimeout(5)
            sock.sendall(
                b"\x00b"
                b"POST /api/b HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n"
                b"DELETE /api/c HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n\xffx"
                b"GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
            )
            for status, body in [(200, b"a\r\n\r\n\x00b"), (201, b'{"id":"b","bytes":"0"}'),
                                 (200, b'{"deleted":"c"}'), (200, b"ok")]:
                self.assertEqual(source.readline().split()[1], str(status).encode())
                headers = http.client.parse_headers(source)
                self.assertEqual(source.read(int(headers["Content-Length"])), body)
            self.assertEqual(source.read(), b"")

    def test_method_dispatch_and_limits(self):
        conn = http.client.HTTPConnection(*self.addr, timeout=4)
        self.addCleanup(conn.close)
        for method, path, body, status, result in [
            ("POST", "/api/a", b"\x00\xff" * 32768, 201, b'{"id":"a","bytes":"65536"}'),
            ("PUT", "/api/a", b"b" * 65536, 200, b"b" * 65536),
            ("POST", "/api/blocked", b"skip", 403, b'{"error":"denied"}'),
            ("DELETE", "/api/a", None, 200, b'{"deleted":"a"}'),
            ("DELETE", "/health", None, 404, None),
            ("GET", "/health", None, 200, b"ok"),
        ]:
            conn.request(method, path, body)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            payload = response.read()
            if result is not None:
                self.assertEqual(payload, result)

    def test_optional_whitespace_in_framing_fields(self):
        with self.connect() as sock:
            sock.sendall(b"PUT /api/echo HTTP/1.1\r\nHost:\t local \t\r\nX-Foo:\t \t\r\n"
                         b"Content-Length: \t3\t \r\nConnection:\tkeep-alive, close \t\r\n\r\nabc")
            with sock.makefile("rb") as source:
                self.assertEqual(source.readline().split()[1], b"200")
                self.assertEqual(http.client.parse_headers(source)["Connection"], "close")
                self.assertEqual(source.read(), b"abc")
        with self.connect() as sock:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: \t \r\n\r\n")
            self.assertEqual(sock.makefile("rb").readline().split()[1], b"400")

    def test_bad_framing_closes_connection(self):
        for method, headers, status in [
            ("POST", "", 411), ("PUT", "", 411),
            ("POST", "Content-Length: 65537", 413),
            ("PUT", "Content-Length: " + "9" * 50, 413),
            ("POST", "Content-Length: 0\r\ncontent-length: 0", 400),
            ("POST", "Content-Length: +1", 400),
            ("PUT", "Transfer-Encoding: chunked\r\nContent-Length: 0", 400),
            ("POST", "Expect: 100-continue\r\nContent-Length: 1", 400),
            ("GET", "Content-Length: 1", 400),
            ("GET", "X-Unused: \tvisible\x01 \t", 400),
            ("GET", "Content-Type: text/plain\x7f", 400),
            ("GET", "X: " + "a" * 8192, 431),
        ]:
            with self.subTest(method=method, status=status), self.connect() as sock:
                request = f"{method} /api/a HTTP/1.1\r\nHost: x\r\n"
                if headers:
                    request += headers + "\r\n"
                sock.sendall(request.encode() + b"\r\n")
                with sock.makefile("rb") as source:
                    self.assertEqual(source.readline().split()[1], str(status).encode())
                    self.assertEqual(http.client.parse_headers(source)["Connection"], "close")
                    try:
                        self.assertEqual(source.read(), b"")
                    except ConnectionResetError:
                        # Linux can reset on close if the oversized header has unread bytes.
                        if status != 431:
                            raise
        self.health()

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
            b"PATCH / HTTP/1.1\r\nHost: x",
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

    @contextmanager
    def paused_worker(self):
        # Queue all data and FINs before the worker sees readiness.
        self.server.send_signal(signal.SIGSTOP)
        try:
            _, status = os.waitpid(self.server.pid, os.WUNTRACED)
            self.assertTrue(os.WIFSTOPPED(status))
            yield
        finally:
            self.server.send_signal(signal.SIGCONT)

    def test_queued_fin_after_short_read(self):
        request = b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n"
        expected = self.health().replace(b"Connection: close\r\n", b"")
        for suffix in (b"", b"GET /partial"):
            with self.subTest(suffix=suffix), self.connect() as sock:
                with self.paused_worker():
                    sock.sendall(request + suffix)
                    sock.shutdown(socket.SHUT_WR)
                with sock.makefile("rb") as source:
                    self.assertEqual(source.read(), expected)

    def test_queued_pipeline_across_read_budget(self):
        request = b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n"
        expected = self.health().replace(b"Connection: close\r\n", b"")
        count = 3 * 8192 // len(request) + 1
        with self.connect() as sock, sock.makefile("rb") as source:
            with self.paused_worker():
                sock.sendall(request * count)
            self.assertEqual(source.read(len(expected) * count), expected * count)
            sock.sendall(request)
            self.assertEqual(source.read(len(expected)), expected)

    def test_flush_before_partial_pipeline_suffix(self):
        request = b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n"
        close = self.health()
        keep = close.replace(b"Connection: close\r\n", b"")
        for count in (2, 4, 8):
            with self.subTest(count=count), self.connect() as sock, sock.makefile("rb") as source:
                with self.paused_worker():
                    sock.sendall(request * count + b"GET /hea")
                self.assertEqual(source.read(len(keep) * count), keep * count)
                sock.sendall(b"lth HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                self.assertEqual(source.read(), close)

    def test_pipelined_header_limit_after_short_request(self):
        first = b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n"
        prefix = b"GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\nX: "
        good = self.health()
        keep = good.replace(b"Connection: close\r\n", b"")
        for size in (8192, 8193):
            with self.subTest(size=size), self.connect() as sock, sock.makefile("rb") as source:
                with self.paused_worker():
                    sock.sendall(first + prefix.ljust(size - 4, b"x") + b"\r\n\r\n")
                self.assertEqual(source.read(len(keep)), keep)
                if size == 8192:
                    self.assertEqual(source.read(), good)
                else:
                    self.assertEqual(source.readline().split()[1], b"431")
                    self.assertEqual(http.client.parse_headers(source)["Connection"], "close")

    def test_full_capacity_followed_by_next_request(self):
        # Fill both limits and queue the next request before the worker reads.
        head = b"PUT /api/a HTTP/1.1\r\nHost: x\r\nContent-Length: 65536\r\nX: "
        head = head.ljust(8192 - 4, b"x") + b"\r\n\r\n"
        body = bytes(range(32, 96)) * 1024
        last = b"GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
        expected = self.health()
        with self.connect() as sock, sock.makefile("rb") as source:
            with self.paused_worker():
                sock.sendall(head + body + last)
            self.assertEqual(source.readline(), b"HTTP/1.1 200 OK\r\n")
            headers = http.client.parse_headers(source)
            self.assertEqual(int(headers["Content-Length"]), len(body))
            self.assertEqual(source.read(len(body)), body)
            self.assertEqual(source.read(), expected)

    def test_interleaved_pipeline_suffixes(self):
        # Completing one request also leaves a new partial request. Read its
        # predecessor's response before advancing either connection again.
        def advance(sock, source, prefix, token, suffix):
            sock.sendall(prefix + b" HTTP/1.1\r\nHost: x\r\n\r\n" + suffix)
            self.assertEqual(source.readline(), b"HTTP/1.1 200 OK\r\n")
            headers = http.client.parse_headers(source)
            self.assertEqual(int(headers["Content-Length"]), len(token))
            self.assertEqual(source.read(len(token)), token)

        start = b"GET /users/"
        with self.connect() as a, self.connect() as b, a.makefile("rb") as left, b.makefile("rb") as right:
            advance(a, left, start + b"one", b"one", start + b"alpha")
            advance(b, right, start + b"two", b"two", start + b"b")
            advance(a, left, b"-1", b"alpha-1", start + b"c")
            advance(b, right, b"-2", b"b-2", start + b"delta")
            self.health()
            advance(b, right, b"-3", b"delta-3", b"")
            advance(a, left, b"-4", b"c-4", b"")

    def test_more_ready_peers_than_batch_slots(self):
        # More than two full epoll batches. Establish every connection first
        # so all sockets are already watched when their requests arrive.
        peers = []
        for i in range(137):
            conn = http.client.HTTPConnection(*self.addr, timeout=5)
            self.addCleanup(conn.close)
            conn.request("GET", "/health")
            self.assertEqual(conn.getresponse().read(), b"ok")
            peers.append(conn)
        for turn in range(2):
            with self.paused_worker():
                for i, conn in enumerate(peers):
                    conn.request("GET", f"/users/{turn}-{i}")
            for i, conn in enumerate(peers):
                self.assertEqual(conn.getresponse().read(), f"{turn}-{i}".encode())
            peers.reverse()

    def test_json_progress_across_batches(self):
        # The extra peer crosses the boundary even at 256 events per wait.
        peers = []
        for i in range(257):
            conn = http.client.HTTPConnection(*self.addr, timeout=5)
            self.addCleanup(conn.close)
            conn.request("GET", "/health")
            self.assertEqual(conn.getresponse().read(), b"ok")
            peers.append(conn)

        with self.paused_worker():
            for i, conn in enumerate(peers):
                body = json.dumps({"title": f"item-{i}"}).encode()
                conn.putrequest("POST", f"/v1/users/{i}/posts/7")
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(body)))
                conn.endheaders(body[:-1] if i % 2 else body)

        # Complete requests must get responses while all odd peers stall.
        for parity in (0, 1):
            if parity:
                for conn in peers[1::2]:
                    conn.send(b"}")
            for i in range(parity, len(peers), 2):
                response = peers[i].getresponse()
                self.assertFalse(response.will_close)
                self.assertEqual(response.status, 201)
                self.assertEqual(json.load(response), {"user": str(i), "post": "7", "title": f"item-{i}"})

        # Reuse every decoder after the fragmented bodies have drained.
        with self.paused_worker():
            for conn in reversed(peers):
                conn.request("GET", "/health")
        for conn in peers:
            self.assertEqual(conn.getresponse().read(), b"ok")

    def test_idle_cleanup(self):
        with self.connect() as idle, self.connect() as active:
            start = time.monotonic()
            idle.sendall(b"GET /incomplete")
            active.sendall(b"GET /hea")
            time.sleep(5)
            # A partial read must refresh only the connection that made progress.
            active.sendall(b"lth HTTP/1.1\r\n")
            idle.settimeout(9)
            self.assertEqual(idle.recv(1), b"")
            self.assertGreaterEqual(time.monotonic() - start, 9.5)
            active.sendall(b"Host: x\r\nConnection: close\r\n\r\n")
            with active.makefile("rb") as source:
                self.assertEqual(source.read(), self.health())

    def test_worker_buffers_with_two_blocked_writers(self):
        # Require two real EPOLLOUT waits before reusing scratch on a third peer.
        # A pending reply must never expose another connection's bytes.
        def pipeline(sock, request):
            sock.sendall(request * 12000)
            sock.shutdown(socket.SHUT_WR)

        with self.connect() as a, self.connect() as b, concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = []
            for sock, token in ((a, b"a" * 512), (b, b"b" * 512)):
                sock.settimeout(15)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
                request = b"GET /users/" + token + b" HTTP/1.1\r\nHost: x\r\n\r\n"
                with self.connect() as probe:
                    probe.sendall(request)
                    probe.shutdown(socket.SHUT_WR)
                    with probe.makefile("rb") as source:
                        expected = source.read()
                    self.assertTrue(expected.endswith(token))
                jobs.append((sock, pool.submit(pipeline, sock, request), expected))
            until = time.monotonic() + 5
            while True:
                masks = []
                for file in Path(f"/proc/{self.server.pid}/fdinfo").iterdir():
                    try:
                        masks.extend(int(line.split("events:")[1].split()[0], 16)
                                     for line in file.read_text().splitlines() if line.startswith("tfd:"))
                    except FileNotFoundError:
                        pass
                if sum(bool(mask & 4) for mask in masks) == 2:
                    break
                if time.monotonic() >= until:
                    self.fail("expected two blocked sockets")
                time.sleep(.01)
            self.health()
            for sock, job, expected in reversed(jobs):
                with sock.makefile("rb") as source:
                    received = source.read()
                job.result()
                self.assertTrue(received == expected * 12000)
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
