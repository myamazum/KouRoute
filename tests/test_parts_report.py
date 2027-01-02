"""Check the JSON view and pad distances against the existing placer."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import cli, place
from kouroute.board import Board
from kouroute.parts_report import report

EXAMPLE = ROOT / "examples/placement_review/signals.kicad_pcb"
RULES = {"pairs": [{"a": "TP1.1", "b": "TP2.1", "max_mm": 14, "same_side": True}]}


class PartsTests(unittest.TestCase):
    def test_json_matches_placer_and_new_courtyard_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "board.kicad_pcb"
            orig = EXAMPLE.read_text(encoding="utf-8")
            for txt in (orig, orig.replace("20260206", "20261217").replace("F.CrtYd", "F.Courtyard")):
                path.write_text(txt)
                b = Board(str(path))
                out = report(b, True, RULES)
                self.assertEqual(len(out["parts"]), 6)
                for row, p in zip(out["parts"], place.listed_parts(b)):
                    self.assertEqual(row["size_mm"], list(p.box))
                    self.assertEqual(row["center_mm"], list(p.mid))
                    self.assertEqual(row["nets"], sorted({q.net for q in p.pads if q.net}))
                    self.assertEqual(row["pads"][0]["xy_mm"], [p.pads[0].x, p.pads[0].y])
                    self.assertAlmostEqual(row["size_mm"][0], 1.8)
                self.assertEqual(out["pairs"][0]["distance_mm"], 14)
                self.assertTrue(out["pairs"][0]["passed"])
                self.assertEqual(path.read_text(), txt)

    def test_limits_and_exact_selectors(self):
        b = Board(str(EXAMPLE))
        pair = RULES["pairs"][0]
        self.assertFalse(report(b, False, {"pairs": [dict(pair, max_mm=13)]})["pairs"][0]["passed"])
        for bad in (dict(pair, a="TP2"), dict(pair, a="TP8.1"), dict(pair, max_mm=float("nan")),
                    dict(pair, max_mm=True), dict(pair, same_side=1), dict(pair, b=pair["a"]),
                    dict(pair, not_a_key=1)):
            with self.assertRaises(ValueError):
                report(b, False, {"pairs": [bad]})
        with self.assertRaises(ValueError):
            report(b, False, {"pairs": [pair, dict(pair, a=pair["b"], b=pair["a"])]})

    def test_duplicate_pad_and_different_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "board.kicad_pcb"
            content = EXAMPLE.read_text()
            p = content.index('(property "Reference" "TP2"')
            start = content.rindex('(footprint', 0, p)
            end = content.index('(footprint', p)
            part = content[start:end]
            path.write_text(content[:start]+part.replace('"F.Cu"', '"B.Cu"')+content[end:])
            b = Board(str(path))
            self.assertFalse(report(b, False, RULES)["pairs"][0]["passed"])
            path.write_text(content.replace('"TP2"', '"TP1"'))
            with self.assertRaises(ValueError):
                report(Board(str(path)), False, RULES)

    def test_cli_json_and_default_text(self):
        before = EXAMPLE.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "check.json"
            for limit, status in ((14, 0), (13, 1)):
                path.write_text(json.dumps({"pairs": [dict(RULES["pairs"][0], max_mm=limit)]}))
                with contextlib.redirect_stdout(io.StringIO()) as buf:
                    self.assertEqual(cli.main(["parts", str(EXAMPLE), "--check", str(path), "--pads"]), status)
                self.assertEqual(len(json.loads(buf.getvalue())["parts"]), 6)
            for bad in ('{"pairs": [], "pairs": []}', 'null', '[]'):
                path.write_text(bad)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(["parts", str(EXAMPLE), "--check", str(path)]), 2)
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["parts", str(EXAMPLE), "--pads"]), 0)
        self.assertIn("TP1", buf.getvalue())
        self.assertIn("pad 1", buf.getvalue())
        self.assertEqual(EXAMPLE.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
