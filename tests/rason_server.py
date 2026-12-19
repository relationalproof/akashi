"""Check worker arguments and JSON service on real connections."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from direct_output import backfill_cases
from pipeline import request, receive
from posts import check, workload
from run import server

EXE = "bazel-bin/examples/rason/rason_server"


class RasonWorkers(unittest.TestCase):
    def test_argument_errors_before_listen(self):
        for args in (["--workers"], ["--workers", "0"], ["--workers", "65"],
                     ["json", "--workers", "bad"], ["--workers", "1", "extra"], ["unknown"]):
            with self.subTest(args=args):
                proc = subprocess.run([EXE, *args], capture_output=True, timeout=5)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, b"")

    def test_direct_output_across_fragmented_batches(self):
        cases = backfill_cases()
        title = "".join(chr(i) for i in range(32)) + '雪😀"\\' + "x" * 16384
        body = json.dumps(dict(user="42", post="7", title=title), ensure_ascii=False, separators=(",", ":"))
        # Akashi uses the long form for backspace and form feed.
        body = body.replace(r"\b", r"\u0008").replace(r"\f", r"\u000c")
        large = dict(cases[0], JSON=json.dumps(dict(title=title)), Body=body)
        batch = [cases[1], cases[4], large, cases[3], cases[5], cases[0], cases[2]]
        with server([EXE, "json"]) as port, socket.create_connection(("127.0.0.1", port), timeout=5) as peer:
            wire = b"".join(request(port, case) for case in batch)
            with peer.makefile("rb") as source:
                for step in (97, 8192, len(wire)):
                    for offset in range(0, len(wire), step):
                        peer.sendall(wire[offset:offset+step])
                    for case in batch:
                        receive(source, case)

    def test_worker_count_and_response_contract(self):
        for args, n in (([], 1), (["json"], 1), (["--workers", "2"], 2),
                        (["json", "--workers", "4"], 4)):
            with self.subTest(args=args), server([EXE, *args], with_pid=True) as (port, pid):
                check(port, EXE, workload())
                self.assertEqual(len(list(Path(f"/proc/{pid}/task").iterdir())), n)


if __name__ == "__main__":
    unittest.main()
