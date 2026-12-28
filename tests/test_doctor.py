"""Dependency diagnostics must work even when the dependencies are missing."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import doctor


class Diagnostics(unittest.TestCase):
    def test_profiles(self):
        for key, wanted in (("pipeline", {"numpy", "geometry", "kicad10", "router", "archive"}),
                            ("reference", {"geometry"}), ("route", {"kicad", "numpy", "pfr"}),
                            ("place", {"numpy", "pfr", "kpl"}),
                            ("audit", {"kicad10", "geometry", "numpy"})):
            with patch.object(doctor, "_probe", return_value="yes") as probe, redirect_stdout(io.StringIO()) as out:
                self.assertEqual(doctor.run(SimpleNamespace(profile=key, krt=None, json=True)), 0)
            self.assertEqual({call[0][0] for call in probe.call_args_list}, wanted)
            self.assertTrue(json.loads(out.getvalue())["ok"])

    def test_collects_multiple_failures(self):
        with patch.object(doctor, "_probe", side_effect=ImportError("unavailable")), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(doctor.run(SimpleNamespace(profile="verify", krt=None, json=True)), 2)
        report = json.loads(out.getvalue())
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["checks"]), 7)
        self.assertFalse(any(r["ok"] for r in report["checks"]))

    def test_wrong_version(self):
        with patch.object(doctor.drc, "KiCad", return_value=SimpleNamespace(kind="cli", version="11.0")):
            with self.assertRaisesRegex(ValueError, "10.x"):
                doctor._probe("kicad10", None)
            self.assertIn("11.0", doctor._probe("kicad", None))

    def test_missing_archive(self):
        with self.assertRaisesRegex(ValueError, "KRT_PCM"):
            doctor._probe("archive", None)

    def test_no_site_packages(self):
        p = subprocess.run([sys.executable, "-S", "-m", "kouroute", "doctor", "--profile", "reference", "--json"],
                           cwd=ROOT, env=dict(os.environ, PYTHONPATH=""), text=True, capture_output=True)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertFalse(json.loads(p.stdout)["ok"])
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
