"""Identify the development fork even in a failed report."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import __version__


class VersionTest(unittest.TestCase):
    def test_version(self):
        result = subprocess.check_output([sys.executable, "-m", "kouroute", "--version"], cwd=ROOT)
        self.assertEqual(result.decode().strip(), __version__)
        self.assertIn("+", __version__)

    def test_reports(self):
        src = ROOT / "examples/pipeline/revision"
        commands = {"pipeline": ["-c", "plan.json", "--prepare-only"],
                    "placement": ["-c", "placement.json"],
                    "relocate": ["-c", "relocate.json"],
                    "revise": ["-c", "plan.json", "--policy", "policy.json", "--plan-only"]}
        with tempfile.TemporaryDirectory() as tmp:
            for operation, options in commands.items():
                with self.subTest(operation=operation):
                    out = Path(tmp) / operation
                    cmd = [sys.executable, str(ROOT / "kouroute"), operation, "absent.kicad_pcb",
                           *options, "--out-dir", str(out)]
                    run = subprocess.run(cmd, cwd=src, capture_output=True)
                    self.assertEqual(run.returncode, 2, run.stderr)
                    report = json.loads((out / "result.json").read_text())
                    self.assertEqual(report["status"], "failed")
                    self.assertEqual(report["version"], __version__)


if __name__ == "__main__":
    unittest.main()
