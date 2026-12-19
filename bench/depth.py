"""Compare the bounded direct POST endpoint with the native CLI over keep-alive HTTP."""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import http.client
import json
from pathlib import Path

from posts import COMMANDS, executables
from run import server

PATH = "/v1/users/42/posts/7"


def nesting():
    for depth in (1, 2, 62, 63, 64, 65, 66, 127, 128, 1024):
        for pattern in ("array", "object", "mixed"):
            inner = b"0"
            for n in range(depth - 1):
                if pattern == "array" or (pattern == "mixed" and n % 2):
                    inner = b"[" + inner + b"]"
                else:
                    inner = b'{"a":' + inner + b"}"
            for template in (b'{"title":"ok","extra":%s}', b'{"extra":%s,"title":"ok"}'):
                yield template % inner, 201 if depth <= 64 else 400


def samples():
    yield from nesting()
    for payload in (
        br'{"title":"ok","\u0074itle":"duplicate"}',
        br'{"\u0074itle":"\ud83d\ude00","a":true,"a":false}',
        br'{"title":"ok","x":"\ud800"}',
        br'{"title":"ok","x":1e400}',
        br'{"title":false,"x":[1,]}',
        b'{"title":"ok","extra":"\xff"}',
        b'{"title":""}', b'{"title":"ok"} null', b'[]', b'{}', b'',
        b'{"title":"' + b'x' * (65536 - 12) + b'"}',
    ):
        yield payload, None
    for seed in (br'{"title":"a\n\u96ea"}', br'{"x":[0,1.2e-3,true,{}],"title":"ok"}'):
        yield seed, 201
        for i, old in enumerate(seed):
            yield seed[:i] + seed[i+1:], None
            for b in range(256):
                if b != old:
                    yield seed[:i] + bytes([b]) + seed[i+1:], None


def response(conn, payload):
    conn.request("POST", PATH, payload, {"Content-Type": "application/json"})
    reply = conn.getresponse()
    body = reply.read()
    if reply.will_close or reply.status not in (201, 400):
        raise ValueError(f"unexpected response {reply.status}, close={reply.will_close}")
    return reply.status, reply.getheaders(), body


def compare(candidate, baseline=None):
    native = [str(baseline.resolve())] if baseline else COMMANDS["Akashi"]
    commands = {"baseline": native, "Akashi": [str(candidate.resolve())]}
    hashes = executables(commands)
    if hashes["baseline"] == hashes["Akashi"]:
        raise ValueError("expected different server builds")
    counts = Counter()
    digest = sha256()
    with server([*commands["baseline"], "json"]) as a, server([*commands["Akashi"], "json"]) as b, \
            closing(http.client.HTTPConnection("127.0.0.1", a, timeout=5)) as native, \
            closing(http.client.HTTPConnection("127.0.0.1", b, timeout=5)) as direct:
        for i, (payload, expected) in enumerate(samples()):
            left, right = response(native, payload), response(direct, payload)
            if left != right or (expected is not None and left[0] != expected):
                raise ValueError((i, payload[:100], left, right))
            counts[left[0]] += 1
            digest.update(len(payload).to_bytes(4, "big"))
            digest.update(payload)
    if executables(commands) != hashes:
        raise ValueError("server build changed during comparison")
    return dict(sha256=hashes, inputs_sha256=digest.hexdigest(), matches=counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--baseline", type=Path, help="path to a reference native CLI")
    args = parser.parse_args()
    result = json.dumps(compare(args.candidate, args.baseline), indent=2)
    print(result)
    if args.out:
        args.out.write_text(result + "\n")
