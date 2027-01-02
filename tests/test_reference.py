"""Check the optional reference command on a small saved KiCad board."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import reference

FILL = '(filled_polygon (layer "B.Cu") (pts (xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9)))'
BOARD = """(kicad_pcb (version 20260206)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (gr_rect (start 0 0) (end 10 10) (layer "Edge.Cuts"))
  (segment (start 2 1.2) (end 8 1.2) (width 0.4) (layer "F.Cu") (net "/SIG"))
  (segment (start 2 6) (end 8 6) (width 0.3) (layer "F.Cu") (net "/S2"))
  (zone (net "GND") (layer "B.Cu") (polygon (pts (xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9)))
    %s)
)""" % FILL
ARGS = ["--layer", "F.Cu", "--plane", "B.Cu", "--reference", "GND", "--net", "/SIG"]


class CommandTests(unittest.TestCase):
    def check(self, status, board=BOARD, extra=()):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.kicad_pcb"
            path.write_text(board, encoding="utf-8")
            before = path.read_bytes()
            with contextlib.redirect_stdout(io.StringIO()) as out:
                got = reference.main([str(path), *ARGS, *extra])
            self.assertEqual(got, status, out.getvalue())
            self.assertEqual(list(path.parent.iterdir()), [path])
            self.assertEqual(before, path.read_bytes())
            return json.loads(out.getvalue())

    def test_exact_half_width_and_two_nets(self):
        result = self.check(0, extra=["--net", "/S2"])
        self.assertEqual(result["violations"], [])
        self.assertEqual(set(result["by_net"]), {"/SIG", "/S2"})
        self.assertAlmostEqual(result["by_net"]["/SIG"]["plane"]["min_margin_mm"], 0.2)

    def test_common_region_for_all_signals(self):
        # Each signal alone has 100% coverage over a single island of GND.
        # Together they do not share a planar connected region.
        fills = ('(filled_polygon (layer "B.Cu") (pts (xy 1 1) (xy 9 1) (xy 9 3) (xy 1 3))) '
                 '(filled_polygon (layer "B.Cu") (pts (xy 1 5) (xy 9 5) (xy 9 9) (xy 1 9)))')
        board = BOARD.replace(FILL, fills)
        self.assertEqual(self.check(0, board)["reference_components"], 1)
        result = self.check(1, board, extra=["--net", "/S2"])
        self.assertEqual(result["reference_components"], 2)
        self.assertEqual(result["percent"], 100)
        self.assertTrue(any("common region" in e for e in result["violations"]))

    def test_centreline_coverage_does_not_guarantee_width(self):
        for result in (self.check(1, BOARD.replace("0.4)", "0.5)")),
                       self.check(1, extra=["--margin-mm", "0.25"])):
            self.assertEqual(result["percent"], 100)
            detail = result["by_net"]["/SIG"]["plane"]
            self.assertAlmostEqual(detail["margin_violation_mm"], 6)
            self.assertAlmostEqual(detail["limiting"]["slack_mm"], -0.05)

    def test_hole_through_plane(self):
        via = '(via (at 4 1.2) (size 0.4) (drill 0.2) (layers "F.Cu" "B.Cu") (net "GND"))'
        result = self.check(1, BOARD[:-1] + via + ")")
        self.assertAlmostEqual(result["by_net"]["/SIG"]["void_mm"], 0.2)
        via = via.replace("4 1.2", "4 5").replace("GND", "/SIG")
        self.assertEqual(self.check(1, BOARD[:-1] + via + ")")["vias"], 1)

    def test_off_layer(self):
        board = BOARD.replace('(layer "F.Cu") (net "/SIG")', '(layer "B.Cu") (net "/SIG")')
        self.assertEqual(self.check(1, board)["off_layer_mm"], 6)

    def test_missing_fill_and_nonadjacent_layers(self):
        self.assertIn("no filled", self.check(2, BOARD.replace(FILL, ""))["error"])
        board = BOARD.replace('(31 "B.Cu"', '(1 "In1.Cu" signal) (31 "B.Cu"')
        self.assertIn("adjacent", self.check(2, board)["error"])

    def test_reordered_segments(self):
        # Both segments are equally close to the edge. The reported point must be stable.
        def segment(x):
            return (f'(segment (start {x} 3) (end {x} 7) (width 0.2) '
                    '(layer "F.Cu") (net "/SIG"))')
        s = BOARD.replace('(net "/SIG")', '(net "/unused")')[:-1]
        self.assertEqual(self.check(0, s + segment(2) + segment(8) + ")"),
                         self.check(0, s + segment(8) + segment(2) + ")"))

    def test_bad_arguments(self):
        for extra in (["--net", "/SIG"], ["--net", "GND"], ["--net", "SIG"],
                      ["--margin-mm", "nan"], ["--margin-mm", "-1"]):
            self.assertIn("error", self.check(2, extra=extra))

    def test_help_without_optional_dependency(self):
        def run(*args):
            return subprocess.run([sys.executable, "-S", "-m", "kouroute.reference", *args],
                                  cwd=ROOT, env=dict(os.environ, PYTHONPATH=""),
                                  capture_output=True, text=True)
        self.assertEqual(run("--help").returncode, 0)
        missing = run("board.kicad_pcb", *ARGS)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("Shapely", missing.stderr)


if __name__ == "__main__":
    unittest.main()
