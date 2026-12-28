"""Small refilled boards with calculable distances and coverage."""
import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kouroute.board import Track
from kouroute.regression import compare, validate


def rectangle(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def trace(net, y):
    return Track(net, [(0, y), (10, y)], 0.2, "F.Cu")


class RegressionTests(unittest.TestCase):
    def setUp(self):
        rect = rectangle(-1, -1, 12, 12)
        zone = SimpleNamespace(net="GND", rule=False, fills={"F.Cu": [rect], "B.Cu": [rect]})
        self.base = SimpleNamespace(
            tracks=[trace("A", 0), trace("B", 2), trace("C", 7), trace("V", 10)],
            zones=[zone], pads=[], drawings=[], copper=["F.Cu", "B.Cu"])
        self.board = copy.deepcopy(self.base)
        self.front = {"F.Cu": {"layer": "B.Cu", "net": "GND"}}
        self.both = {**self.front, "B.Cu": {"layer": "F.Cu", "net": "GND"}}

    def check(self, nerrors, **policy):
        r = compare(self.base, self.board, ["A"], policy)
        json.dumps(r, allow_nan=False)
        self.assertEqual(len(r["violations"]), nerrors, r)
        return r["metrics"]

    def test_automatically_watches_changed_signal(self):
        self.board.tracks[0].pts = [(0, 0), (7, -2), (10, 0)]
        r = self.check(0)
        self.assertEqual(list(r["nets"]), ["A"])
        self.assertGreater(r["nets"]["A"]["after"]["length_mm"], 10)
        self.assertIsNone(r["nets"]["A"]["after"]["coverage_percent"])

    def test_width_and_vias_protected_per_net(self):
        self.base.tracks.append(Track("B", [(0, 2)], 0.6, drill=0.3))
        self.board.tracks.append(Track("A", [(0, 0)], 0.6, drill=0.3))
        self.board.tracks[0].size = 0.1995
        self.check(2, watch=["A", "B"])

    def test_opposite_planes_weighted_by_segment_length(self):
        self.board.tracks[0].pts = [(0, 0), (2, 0)]
        self.board.tracks.append(Track("A", [(2, 0), (10, 0)], 0.2, "B.Cu"))
        self.board.zones[0].fills["F.Cu"] = [rectangle(8, -1, 12, 12)]
        self.assertAlmostEqual(self.check(1, reference=self.both)["nets"]["A"]["after"]["coverage_percent"], 40)
        self.assertAlmostEqual(self.check(1, reference=self.front)["nets"]["A"]["after"]["coverage_percent"], 20)

    def test_fixed_neighbour_loses_reference_after_refill(self):
        self.board.zones[0].fills["B.Cu"] = [rectangle(-1, -1, 12, 1)]
        self.check(0, reference=self.front)
        r = self.check(1, watch=["B"], reference=self.front)
        self.assertEqual(r["nets"]["B"]["after"]["coverage_percent"], 0)

    def test_holes_excluded_from_reference(self):
        self.board.tracks.append(Track("C", [(1, 0)], 0.6, drill=0.4))
        r = self.check(1, reference=self.front)
        self.assertAlmostEqual(r["nets"]["A"]["after"]["coverage_percent"], 96)

    def test_reject_empty_fill_and_missing_copper(self):
        self.board.zones[0].fills.clear()
        self.check(1, reference=self.front)
        self.check(1, separate_from=["GND"])
        self.board.tracks.pop(0)
        self.check(1)

    def test_gap_checked_even_when_minimum_unchanged(self):
        # A-B remains the closest pair, C moves 0.5 microns closer to B.
        self.board.tracks[2] = trace("C", 6.9995)
        rows = self.check(2, watch=["B", "C"], protect_pairs=True)["gaps"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(min(x["before_mm"] for x in rows), min(x["after_mm"] for x in rows))
        self.assertAlmostEqual(rows[-1]["after_mm"], 4.7995)
        self.board.tracks[2] = trace("C", 7 - 1e-12)
        self.check(0, watch=["B", "C"], protect_pairs=True)

    def test_separation_targets_kept_distinct(self):
        # A-V shrinks while A-B stays unchanged. A group minimum would miss this.
        self.board.tracks[-1] = trace("V", 9)
        r = self.check(1, separate_from=["V", "B"])
        self.assertEqual([(x["a"], x["b"]) for x in r["gaps"]], [("A", "B"), ("A", "V")])
        self.assertAlmostEqual(r["gaps"][-1]["after_mm"], 8.8)

    def test_separation_includes_vias_and_pads(self):
        self.base.pads.append(SimpleNamespace(net="V", drill=0, npth=False,
                                             polys={"B.Cu": [rectangle(1, 1, 3, 3)]}))
        self.board = copy.deepcopy(self.base)
        self.board.tracks.append(Track("A", [(2, 0)], 0.6, drill=0.3))
        r = self.check(2, separate_from=["V"])
        self.assertAlmostEqual(r["gaps"][0]["after_mm"], 0.7)
        self.assertEqual(r["gaps"][0]["after_layer"], "B.Cu")

    def test_no_shared_layer_is_not_zero(self):
        self.base.tracks[-1].layer = "B.Cu"
        self.assertIsNone(self.check(1, separate_from=["V"])["gaps"][0]["before_mm"])
        self.base, self.board = self.board, self.base
        self.assertIsNone(self.check(0, separate_from=["V"])["gaps"][0]["after_mm"])

    def test_invalid_settings(self):
        for bad in [[], {"typo": True}, {"watch": "A"}, {"watch": [1]}, {"watch": ["B", "B"]},
                    {"watch": ["missing"]}, {"protect_pairs": 1}, {"separate_from": ["missing"]},
                    {"watch": ["V"], "separate_from": ["V"]}, {"watch": ["GND"], "reference": self.front},
                    {"reference": {}}, {"reference": {"F.Cu": {}}}, {"reference": {"F.Cu": {"layer": "B.Cu"}}},
                    {"reference": {"F.Cu": {"layer": "B.Cu", "net": "typo"}}},
                    {"reference": {"F.Cu": {"layer": "F.Cu", "net": "GND"}}}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(self.base, bad)
        for changed in [["GND"], ["V"], ["typo"], [], ["A", "A"], "A"]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                compare(self.base, self.board, changed, {"separate_from": ["V"], "reference": self.front})
        self.base.copper.insert(1, "In1.Cu")
        with self.assertRaises(ValueError):
            validate(self.base, {"reference": self.front})
        with self.assertRaises(ValueError):
            compare(self.base, self.board, ["A"], {})


if __name__ == "__main__":
    unittest.main()
