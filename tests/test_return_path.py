"""Analytic checks for same-layer reference copper, independent of routing."""
import json
import math
import os
import sys
import unittest

import shapely as s
from shapely.affinity import rotate, translate

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kouroute.return_path import inspect


def line(x, end, y=0):
    return s.LineString([(x, y), (end, y)])


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.full = s.box(0, -3, 12, 3)
        self.split = self.full.difference(s.box(5, -4, 7, 4))

    def check(self, plane, lines, margin, valid):
        report = inspect(plane, {"S": lines}, margin)
        json.dumps(report, allow_nan=False)
        self.assertEqual(not report["violations"], valid, report)
        return report["by_net"]["S"]

    def test_centreline_alone_misses_nearby_slot(self):
        slot = self.full.difference(s.box(5, 0.6, 7, 4))
        m = self.check(slot, [line(2, 10)], 1.0, False)
        self.assertEqual(m["components"], 1)
        self.assertEqual(m["uncovered_mm"], 0)
        self.assertAlmostEqual(m["min_margin_mm"], 0.6)
        self.assertAlmostEqual(math.dist(*m["closest_xy_mm"]), 0.6)
        # Each lower corner extends the affected span by sqrt(1 - 0.6^2).
        self.assertAlmostEqual(m["margin_violation_mm"], 3.6)

    def test_hole_and_rotation(self):
        plane = self.full.difference(s.box(5, 0.6, 7, 1.4))
        def move(g):
            return translate(rotate(g, 31, origin=(0, 0)), 100, 400)
        for fn in (lambda g: g, move):
            trial = [fn(line(10, 6)), fn(line(6, 2))]
            self.check(fn(plane), trial, 0.6, True)
            m = self.check(fn(plane), trial, 1, False)
            self.assertAlmostEqual(m["margin_violation_mm"], 3.6)
            self.assertAlmostEqual(m["min_margin_mm"], 0.6)
        self.assertAlmostEqual(math.dist(*m["closest_xy_mm"]), 0.6)

    def test_two_islands_with_no_uncovered_trace(self):
        m = self.check(self.split, [line(1, 4), line(8, 11)], 1, False)
        self.assertEqual((m["components"], m["margin_violation_mm"]), (2, 0))
        self.check(self.split, [line(1, 4)], 1, True)
        separate = inspect(self.split, {"A": [line(1, 4)], "B": [line(8, 11)]}, 1)
        self.assertEqual(separate["reference_components"], 2)
        self.assertTrue(any("common region" in err for err in separate["violations"]))
        self.assertEqual([r["components"] for r in separate["by_net"].values()], [1, 1])
        common = inspect(self.split, {"A": [line(1, 4)], "B": [line(2, 4)]}, 1)
        self.assertEqual(common["reference_components"], 1)
        self.assertFalse(common["violations"])

    def test_crossing_split_and_overlapping_edge_bands(self):
        m = self.check(self.split, [line(1, 11)], 0.5, False)
        self.assertEqual((m["components"], m["uncovered_mm"]), (2, 2))
        self.assertAlmostEqual(m["margin_violation_mm"], 3)
        # A narrow neck fails along the whole trace but is counted only once.
        m = self.check(s.box(0, -0.4, 12, 0.4), [line(1, 11)], 0.5, False)
        self.assertEqual(m["margin_violation_mm"], 10)

    def test_internal_cutout(self):
        hole = self.full.difference(s.box(4, -1, 6, 1))
        m = self.check(hole, [line(1, 11)], 0, False)
        self.assertEqual((m["components"], m["uncovered_mm"]), (1, 2))
        self.assertEqual(m["margin_violation_mm"], 2)

    def test_endpoints_and_equality(self):
        self.check(self.full, [line(1, 11)], 1.0, True)
        m = self.check(self.full, [line(0.5, 11)], 1, False)
        self.assertAlmostEqual(m["margin_violation_mm"], 0.5)
        self.assertEqual(m["min_margin_mm"], 0.5)
        self.check(self.full, [line(1, 11, y=-3)], 0, True)

    def test_variable_width_across_split_and_near_hole(self):
        # The centreline crosses the 2 mm split. The envelope adds 0.2 mm
        # at each edge of the split, and the next wider trace just fits.
        lines = {"A": [line(1, 8), line(8, 11)]}
        report = inspect(self.split, lines, 0, widths_by_net={"A": [.4, 2]})
        self.assertTrue(report["violations"])
        detail = report["by_net"]["A"]
        self.assertEqual(detail["components"], 2)
        self.assertEqual(detail["uncovered_mm"], 2)
        self.assertAlmostEqual(detail["margin_violation_mm"], 2.4)
        self.assertIsNone(detail["closest_xy_mm"])
        self.assertEqual(detail["limiting"]["width_mm"], .4)
        plane = self.full.difference(s.box(5, .6, 7, 2))
        # A rounded end approaches a corner of the hole. The other segment
        # near the opposite corner is narrow enough to pass.
        lines = {"A": [line(1, 4.5), line(4.5, 11)]}
        report = inspect(plane, lines, 0, widths_by_net={"A": [2, .2]})
        self.assertTrue(report["violations"])
        detail = report["by_net"]["A"]
        self.assertAlmostEqual(detail["margin_violation_mm"], .3)
        self.assertAlmostEqual(detail["limiting"]["available_mm"], math.hypot(.5, .6))
        self.assertAlmostEqual(detail["min_margin_mm"], .6)

    def test_width_input_must_match_lines(self):
        for widths in [{}, {"B": [1]}, {"A": []}, {"A": [1, 2]}, {"A": None},
                       {"A": [True]}, {"A": [0]}, {"A": [math.nan]}, {"A": [math.inf]}]:
            with self.subTest(widths=widths), self.assertRaises(ValueError):
                inspect(self.full, {"A": [line(1, 11)]}, 0, widths_by_net=widths)
        report = inspect(self.full, {"A": []}, 0, widths_by_net={"A": []})
        self.assertTrue(report["violations"])
        self.assertIsNone(report["by_net"]["A"]["limiting"])

    def test_missing_inputs(self):
        self.assertTrue(inspect(self.full, {}, 1)["violations"])
        self.check(self.full, [line(1, 1)], 1, False)
        m = self.check(self.full, [], 1, False)
        self.assertIsNone(m["min_margin_mm"])
        m = self.check(s.Polygon(), [line(1, 11)], 0, False)
        self.assertEqual(m["uncovered_mm"], 10)
        for bad in (math.nan, math.inf, -1, False, "0"):
            with self.assertRaises(ValueError):
                inspect(self.full, {}, bad)


if __name__ == "__main__":
    unittest.main()
