"""Check worker arguments and JSON service on real connections."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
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

    def test_worker_count_and_response_contract(self):
        for args, n in (([], 1), (["json"], 1), (["--workers", "2"], 2),
                        (["json", "--workers", "4"], 4)):
            with self.subTest(args=args), server([EXE, *args], with_pid=True) as (port, pid):
                check(port, EXE, workload())
                self.assertEqual(len(list(Path(f"/proc/{pid}/task").iterdir())), n)


if __name__ == "__main__":
    unittest.main()
