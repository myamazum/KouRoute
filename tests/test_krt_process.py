"""Resource evidence, automatic lock release and process-group timeout."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import krt_process as kp


@unittest.skipUnless(sys.platform == "linux", "KRT process controls require Linux")
class KRTProcess(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.env = dict(os.environ, KOUROUTE_KRT_PARALLEL="0")

    def call(self, code, timeout=3, parallel="0"):
        with (self.root / "run.log").open("w") as log:
            return kp.run_process([sys.executable, "-c", code], cwd=self.root, log=log,
                                  env=dict(self.env, KOUROUTE_KRT_PARALLEL=parallel), timeout=timeout)

    def evidence(self):
        return json.loads((self.root / "resources.json").read_text())

    def test_signal_is_recorded_without_oom_attribution(self):
        self.assertEqual(self.call("import os,signal; os.kill(os.getpid(),signal.SIGKILL)"), -signal.SIGKILL)
        result = self.evidence()
        self.assertEqual(result["signal"], "SIGKILL")
        self.assertEqual(result["status"], "exited")
        self.assertIn("cgroup_oom_kill_delta", result)
        self.assertNotIn("terminated_by_kouroute", result)

    def test_lock_wait_timeout_and_no_launch(self):
        with kp._slot(2, False):
            with self.assertRaisesRegex(TimeoutError, "lock wait"):
                self.call("open('unexpected','w')", timeout=0.2)
        self.assertFalse((self.root / "unexpected").exists())
        self.assertEqual(self.evidence()["status"], "lock_timeout")
        self.assertIsNone(self.evidence()["returncode"])
        (self.root / "resources.json").unlink()
        self.assertEqual(self.call("pass"), 0)

    def test_timeout_stops_child_group(self):
        program = ("import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',"
                   "'import time; time.sleep(0.6); open(\"unexpected\",\"w\")']); time.sleep(20)")
        with self.assertRaises(subprocess.TimeoutExpired):
            self.call(program, timeout=0.25)
        evidence = self.evidence()
        self.assertEqual(evidence["status"], "execution_timeout")
        self.assertTrue(evidence["terminated_by_kouroute"])
        time.sleep(0.7)
        self.assertFalse((self.root / "unexpected").exists())

    def test_two_workers_do_not_overlap(self):
        code = ("import time,json; t=time.monotonic(); time.sleep(0.5);"
                "open('interval.json','w').write(json.dumps([t,time.monotonic()]))")
        launcher = (
            "import os,sys; from pathlib import Path; from kouroute.krt_process import run_process;"
            "d=Path(sys.argv[1]); f=(d/'run.log').open('w');"
            "sys.exit(run_process([sys.executable,'-c',sys.argv[2]],cwd=d,log=f,env=os.environ,timeout=5))")
        jobs = []
        for i in range(2):
            d = self.root / str(i)
            d.mkdir()
            proc = subprocess.Popen([sys.executable, "-c", launcher, str(d), code], env=self.env, cwd=ROOT)
            jobs.append((d, proc))
        try:
            for _, proc in jobs:
                self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            for _, proc in jobs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        intervals = sorted(json.loads((d / "interval.json").read_text()) for d, _ in jobs)
        self.assertLessEqual(intervals[0][1], intervals[1][0])
        self.assertTrue(any(json.loads((d / "resources.json").read_text())["wait_s"] > 0.1 for d, _ in jobs))

    def test_parallel_opt_in(self):
        with kp._slot(2, False):
            self.assertEqual(self.call("pass", parallel="1"), 0)
        self.assertTrue(self.evidence()["parallel_opt_in"])


if __name__ == "__main__":
    unittest.main()
