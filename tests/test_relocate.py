"""Independent relocation trials and KiCad preview round trips."""
import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_placement import board, pad, part

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import placement, plan, relocate
from kouroute.board import Board

EX = ROOT / "examples" / "pipeline" / "revision"
RULES = {"movable": ["R1"], "pairs": [{"a": "R1.1", "b": "U1.1"}],
         "radius_mm": 2, "step_mm": 2, "turns_deg": [0]}
IC = part("U1", 8, 9, pad(1, "A"))
R = part("R1", 14, 9, pad(1, "A"))


def first(b, rules=RULES):
    return relocate.propose(b, rules)[0]


class RelocationTests(unittest.TestCase):
    def test_settings(self):
        for bad in [{"typo": 0}, {"movable": []}, {"movable": ["R1", "R1"]}, {"step_mm": 0}, {"step_mm": math.nan},
                    {"radius_mm": -1}, {"turns_deg": [360]}, {"turns_deg": [0, 0]}, {"turns_deg": [False]},
                    {"drc": 1}, {"top": True}, {"pairs": []}, {"pairs": [{}]}, {"pairs": None}, {"top": 0}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                relocate.settings({**RULES, **bad})
        with self.assertRaisesRegex(ValueError, "unknown movable"):
            first(board(IC))
        with self.assertRaisesRegex(ValueError, "ambiguous pad"):
            first(board(R))

    def test_lock_and_group(self):
        t = '(segment (start 14 9) (end 15 9) (width 0.2) (layer "F.Cu") (net "A") (uuid "ab"))'
        self.assertEqual(first(board(IC, R, extra=t.replace('(uuid', '(locked yes) (uuid')))["skip"], "protected copper")
        self.assertEqual(first(board(IC, R, extra=t + '(group "g" (members "ab"))'))["skip"], "protected copper")
        self.assertEqual(first(board(IC, R.replace('(at 14', '(locked yes) (at 14')))["skip"], "locked")
        grouped = R.replace('(at 14', '(uuid "id") (at 14')
        self.assertEqual(first(board(IC, grouped, extra='(group "g" (members "id"))'))["skip"], "grouped")

    def test_courtyard_layer_aliases(self):
        front, back = IC.replace("F.CrtYd", "F.Courtyard"), R.replace("F.CrtYd", "F.Courtyard")
        self.assertEqual(first(board(front, back)), first(board(IC, R)))

    def test_courtyard(self):
        self.assertEqual(first(board(IC, R))["candidates"][0]["at"], [12, 9, 0])
        self.assertFalse(first(board(IC, R, part("J1", 12, 9)))["candidates"])
        self.assertTrue(first(board(IC, R, part("J1", 12, 9, side="B")))["candidates"])
        with self.assertRaisesRegex(ValueError, "courtyard"):
            first(board(IC, R, part("J1", 12, 9, court="")))

    def test_avoid_cutouts_keepouts_traces_and_pads(self):
        for item in ['(gr_rect (start 11.1 8) (end 11.8 10) (layer "Edge.Cuts"))',
                     ('(zone (layer "F.Cu") (keepout (pads not_allowed))'
                     ' (polygon (pts (xy 11 8) (xy 13 8) (xy 13 10) (xy 11 10))))'),
                     '(segment (start 12 6) (end 12 15) (width 0.25) (layer "F.Cu") (net "B"))',
                     '(via (at 12 9) (size 0.5) (drill 0.25) (net "A"))',
                     part("J1", 12, 15, pad(1, "X", y=-6))]:
            with self.subTest(item=item):
                self.assertFalse(first(board(R, IC, extra=item))["candidates"])

    def test_clearance(self):
        b = board(IC, R)
        self.assertTrue(first(b, dict(RULES, courtyard_gap_mm=2, edge_gap_mm=8))["candidates"])
        for high in [{"courtyard_gap_mm": 2.1}, {"edge_gap_mm": 8.1}]:
            self.assertFalse(first(b, {**RULES, **high})["candidates"])

    def test_both_capacitor_pads(self):
        ic = part("U1", 8, 9, pad(1, "A") + pad(2, "B", x=8))
        cap = part("C1", 14, 9, pad(1, "A", x=-.5) + pad(2, "B", x=.5))
        p = first(board(ic, cap), dict(RULES, movable=["C1"], pairs=[{"a": "U1.1", "b": "C1.1"}]))
        self.assertTrue(p["candidates"])
        both = first(board(ic, cap), {"movable": ["C1"], "radius_mm": 2, "step_mm": 2, "turns_deg": [0]})
        self.assertEqual(len(both["pads"]), 2)
        self.assertFalse(both["candidates"])

    def test_quarter_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = board(part("R1", 14, 9, pad(1, "A", x=1).replace("size 1 1", "size 1 0.5")),
                      part("U1", 14, 3, pad(1, "A")))
            p = first(b, dict(RULES, radius_mm=0, turns_deg=[90]))
            best = p["candidates"][0]
            self.assertEqual(best["at"], [14, 9, 90])
            self.assertEqual(best["after_mm"], [5])
            dst = Path(tmp) / "preview/probe.kicad_pcb"
            relocate._preview(b, p, best, dst)
            preview = Board(str(dst))
            f = preview.root.all("footprint")[0]
            self.assertEqual(placement._place(f), (14, 9, 90))
            self.assertEqual(f.get("pad").nums("at"), [1, 0, 90])
            self.assertAlmostEqual(preview.pads[0].y, 8)

    def test_independent(self):
        p, q = relocate.propose(board(IC, R), dict(RULES, movable=["R1", "U1"]))
        self.assertEqual(p["candidates"][0]["after_mm"], [4])
        self.assertEqual(q["candidates"][0]["after_mm"], [4])

    def test_optional_drc_reports_unconnected_without_publication(self):
        source = EX / "signals.kicad_pcb"
        findings = {"unconnected": 2, "routing_errors": 0, "other_errors": 0,
                    "warnings": 1, "types": {"track_dangling": 1}}
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            cfg = Path(tmp) / "rules.json"
            cfg.write_text(json.dumps(dict(plan.read_json(EX / "relocate.json"), drc=True, top=1)))
            root = Path(tmp) / "copy"
            args = SimpleNamespace(board=source, config=cfg, out_dir=root)
            with patch.object(relocate.drc, "KiCad", return_value=SimpleNamespace(kind="cli", version="10.0")), \
                    patch.object(relocate, "_check", return_value=findings) as check:
                self.assertEqual(relocate.execute(args), 0)
                check.assert_called_once()
            result = plan.read_json(root / "result.json")
            self.assertEqual(result["proposals"][0]["candidates"][0]["drc"], findings)
            self.assertIn("track_dangling", (root / "report.html").read_text())
            self.assertFalse((root / "selected").exists())

    def test_round_trip(self):
        source = EX / "signals.kicad_pcb"
        original = source.read_bytes()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            root = Path(tmp) / "ok"
            args = SimpleNamespace(board=source, config=EX / "relocate.json", out_dir=root)
            self.assertEqual(relocate.execute(args), 0)
            self.assertEqual(relocate.execute(args), 2)
            result = plan.read_json(root / "result.json")
            self.assertEqual(result["status"], "proposed")
            self.assertEqual(result["preview_count"], 3)
            self.assertFalse((root / "selected").exists())
            self.assertTrue((root / "report.html").is_file())
            self.assertEqual(original, source.read_bytes())
            for c in result["proposals"][0]["candidates"]:
                copy = Board(str(root / c["preview"]))
                self.assertEqual([t.uid for t in copy.tracks], [t.uid for t in Board(str(source)).tracks])
                self.assertEqual(sum(t.node.flag("locked") for t in copy.tracks), 1)
            args.out_dir = Path(tmp) / "kept"
            args.config = Path(tmp) / "policy.json"
            args.config.write_text('{"movable":["TP2"]}')
            self.assertEqual(relocate.execute(args), 0)
            self.assertEqual(plan.read_json(args.out_dir / "result.json")["status"], "kept")
            args.out_dir = Path(tmp) / "fail"
            args.config.write_text('{"movable":["TP1"],"movable":["TP2"]}')
            self.assertEqual(relocate.execute(args), 2)
            self.assertEqual(plan.read_json(args.out_dir / "result.json")["status"], "failed")


if __name__ == "__main__":
    unittest.main()
