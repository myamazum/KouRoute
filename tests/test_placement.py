"""Read-only placement checks on synthetic fixtures and the repository examples."""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute.board import Board
from kouroute.placement import assess, validate


def pad(i, net, x=0, y=0, side="F", via=False):
    shape = "thru_hole circle" if via else "smd rect"
    drill = "(drill 0.2)" if via else ""
    return f'(pad "{i}" {shape} (at {x} {y}) (size 1 1) {drill} (layers "{side}.Cu") (net "{net}"))'


RECT = '(fp_rect (start -1 -1) (end 1 1) (layer "F.CrtYd"))'


def part(ref, x, y, pads="", side="F", court=RECT, angle=0, value="", use_transform=False):
    loc = f'(transform (translate {x} {y}) (rotate {angle}) (scale 1 1))' if use_transform else f'(at {x} {y} {angle})'
    return (f'(footprint "lib:Part" (layer "{side}.Cu") {loc} (property "Reference" "{ref}") '
            f'(property "Value" "{value}") {pads} {court.replace("F.CrtYd", side + ".CrtYd")})')


def board(*parts, version=20260206, extra=""):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "example.kicad_pcb"
        path.write_text(f'''(kicad_pcb (version {version})
            (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
            (gr_rect (start 0 0) (end 30 30) (layer "Edge.Cuts"))
            {" ".join(parts)} {extra})''')
        return Board(str(path))


class PlacementTests(unittest.TestCase):
    def test_courtyard_layer_aliases(self):
        front = part("U1", 10, 10)
        back = part("R2", 13, 15, side="B")
        original = assess(board(front, back), {"courtyard_gap_mm": 0})
        alias = assess(board(front.replace("F.CrtYd", "F.Courtyard"),
                             back.replace("B.CrtYd", "B.Courtyard")), {"courtyard_gap_mm": 0})
        self.assertEqual(original, alias)

    def test_rotated_pad_anchors_and_limits(self):
        for version in (20210925, 20260206, 20261217):
            chip = part("U1", 10, 10, pad(1, "A", x=-1), angle=90, use_transform=version >= 20260616)
            if version == 20210925:
                chip = chip.replace('property "Reference"', 'fp_text reference').replace('(net "A")', '(net 1 "A")')
            b = board(chip, part("R2", 13, 15, pad(1, "B", side="B"), side="B"), version=version)
            policy = {"a": "U1.1", "b": "R2.1", "max_mm": 5}
            row = assess(b, {"pairs": [policy]})["pairs"][0]
            self.assertEqual(row["xy_a_mm"], [10, 11])
            self.assertEqual(row["distance_mm"], 5)
            self.assertFalse(row["same_side"])
            self.assertTrue(row["passed"])
            report = assess(b, {"pairs": [dict(policy, same_side=True, max_mm=4.99)]})
            self.assertEqual(len(report["violations"]), 2)
            self.assertFalse(report["pairs"][0]["passed"])

    def test_bad_policies(self):
        p = {"a": "U1.1", "b": "C2.1", "max_mm": 2.5}
        for rules in [None, [], {"gap_mm": 0}, {"pairs": []}, {"pairs": [p, dict(p, a=p["b"], b=p["a"])]},
                      {"pairs": [dict(p, same_side=1)]}, {"pairs": [dict(p, extra=0)]},
                      {"pairs": [dict(p, a="U1")]}, {"pairs": [dict(p, b="U1.1")]},
                      {"pairs": [{}]}, {"pairs": None}]:
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                validate(rules)
        for bad in [True, None, "5", -0.001, 10**500, math.nan, math.inf, -math.inf]:
            for rules in [{"pairs": [dict(p, max_mm=bad)]}, {"courtyard_gap_mm": bad}, {"edge_gap_mm": bad}]:
                with self.subTest(rules=rules), self.assertRaises(ValueError):
                    validate(rules)

    def test_missing_or_ambiguous_pad_selector(self):
        p = pad("A1", "A")
        r = part("R1", 4, 5, p)
        q = {"pairs": [{"a": "R1.A1", "b": "U1.A1", "max_mm": 15}]}
        for chips in [[], [part("U1", 5, 6, p + p)], [part("U1", 5, 6, p), part("U1", 7, 8)]]:
            with self.assertRaisesRegex(ValueError, "ambiguous placement pad"):
                assess(board(r, *chips), q)

    def test_incomplete_courtyards_never_silently_pass(self):
        b = board(part("R1", 4, 5, court=""),
                  part("R2", 12, 18, court='(fp_line (start 0 0) (end 1 0) (layer "F.CrtYd"))'),
                  part("R3", 9, 9, court='(fp_curve (layer "F.CrtYd"))'))
        report = assess(b)
        self.assertEqual(report["courtyards"]["missing"], ["R1"])
        self.assertEqual(len(report["courtyards"]["unsupported"]), 2)
        self.assertFalse(report["violations"])
        for rule in [{"courtyard_gap_mm": 0}, {"edge_gap_mm": 0}]:
            self.assertTrue(assess(b, rule)["violations"])

    def test_side_specific_gap_and_true_overlap(self):
        front = part("R1", 4, 5)
        back = part("R2", 4, 5, side="B")
        b = board(front, back, part("R3", 6.2, 5))
        a = assess(b, {"courtyard_gap_mm": 0.2, "edge_gap_mm": 3})
        self.assertFalse(a["violations"])
        self.assertAlmostEqual(a["courtyards"]["min_gap_mm"], 0.2)
        self.assertEqual(a["courtyards"]["min_edge_gap_mm"], 3)
        self.assertTrue(assess(b, {"courtyard_gap_mm": 0.21})["violations"])
        self.assertTrue(assess(b, {"edge_gap_mm": 3.01})["violations"])
        self.assertFalse(assess(board(front, part("R3", 6, 5)), {"courtyard_gap_mm": 0})["violations"])
        for x in (4, 5):
            overlapping = board(front, part("R3", x, 5))
            self.assertEqual(len(assess(overlapping)["courtyards"]["overlaps"]), 1)
            self.assertTrue(assess(overlapping, {"courtyard_gap_mm": 0})["violations"])

    def test_edge_cutout_and_island(self):
        extra = '(gr_rect (start 10 10) (end 20 20) (layer "Edge.Cuts"))'
        r = part("R1", 15, 15)
        data = assess(board(r, extra=extra), {"edge_gap_mm": 0})
        self.assertTrue(data["violations"])
        self.assertEqual(data["courtyards"]["outside"], [{"ref": "R1", "side": "F"}])
        island = '(gr_rect (start 12 12) (end 18 18) (layer "Edge.Cuts"))'
        self.assertFalse(assess(board(r, extra=extra + island), {"edge_gap_mm": 2})["violations"])

    def test_net_geometry_and_plated_transition(self):
        a = part("R1", 10, 10, pad(1, "A"))
        b = part("R2", 13, 14, pad(1, "A", side="B"), side="B")
        stats = assess(board(a, b))["nets"]["A"]
        self.assertEqual(stats, {"pin_count": 2, "span_mm": 5, "hpwl_mm": 7, "min_vias": 1})
        plated = part("J1", 20, 20, pad(1, "A", side="*", via=True))
        self.assertEqual(assess(board(a, b, plated))["nets"]["A"]["min_vias"], 0)

    def test_capacitor_candidates_by_value_and_shared_nets(self):
        p = pad(1, "A", x=-1) + pad(2, "B", x=1)
        b = board(part("U1", 10, 10, p), part("C3", 18, 10, p, value="1u"),
                  part("C1", 15, 10, p, value="1u"), part("C2", 10, 14, p, value="100n"),
                  part("C4", 10, 13, pad(1, "A") + pad(2, "A"), value="22u"))
        candidates = assess(b)["capacitor_candidates"]
        self.assertEqual({r["capacitor"]: r["max_mm"] for r in candidates}, {"C1": 5, "C2": 4})

    def test_rotated_and_two_sided_courtyards(self):
        # Horizontal rectangle turns vertical. R1 occupies an additional region on the back.
        rectangle = '(fp_rect (start -2 -1) (end 2 1) (layer "F.CrtYd"))'
        second = '(fp_circle (center 0 0) (end 1 0) (layer "B.CrtYd"))'
        f = part("R1", 4, 5, court=rectangle + second, angle=90, use_transform=True)
        b = board(f, part("R2", 4, 8.5), part("R3", 4, 9.5, side="B"), version=20261217)
        result = assess(b)
        refs = result["components"]
        front = refs[0]["courtyards"]["F"]
        back = refs[0]["courtyards"]["B"]
        self.assertEqual((front["nearest"], back["nearest"]), ("R2", "R3"))
        self.assertAlmostEqual(front["gap_mm"], .5)
        self.assertAlmostEqual(back["gap_mm"], 2.5)
        self.assertEqual(refs[1]["courtyards"]["F"]["nearest"], "R1")
        self.assertEqual(refs[2]["courtyards"]["B"]["nearest"], "R1")
        self.assertEqual(result["courtyards"]["checked_regions"], 4)

    def test_kouesc_gate_sides_and_shunt_distance(self):
        pcb = ROOT / "examples" / "kouesc_hard" / "kouesc_hard.kicad_pcb"
        policy = {"pairs": [{"a": "U3.7", "b": "R13.1", "max_mm": 20, "same_side": True}]}
        report = assess(Board(str(pcb)), policy)
        self.assertAlmostEqual(report["pairs"][0]["distance_mm"], 23.088261, places=5)
        self.assertFalse(report["pairs"][0]["passed"])
        gate = [v["min_vias"] for n, v in report["nets"].items()
                if n.split("/")[-1].startswith(("GH_", "GL_", "HO_", "LO_"))]
        self.assertEqual((len(gate), sum(gate)), (48, 44))
        self.assertEqual(report["courtyards"]["missing"], [])
        self.assertEqual(report["courtyards"]["unsupported"], [])

    def test_board_not_modified(self):
        pcb = ROOT / "examples" / "pipeline" / "drone_sensor.kicad_pcb"
        b = Board(str(pcb))
        original = b.text
        report = assess(b)
        self.assertEqual(len(report["components"]), 8)
        self.assertEqual(report, json.loads(json.dumps(assess(b), allow_nan=False)))
        self.assertEqual(b.text, original)
        self.assertEqual(pcb.read_text(), original)


if __name__ == "__main__":
    unittest.main()
