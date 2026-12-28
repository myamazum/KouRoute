"""Analytic geometry and invalid-policy tests. No router or KiCad required."""
import json
import math
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kouroute.board import Track
from kouroute.flight_audit import audit, validate


def rectangle(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def pad(net="SDA", layer="F.Cu"):
    return SimpleNamespace(net=net, drill=0, npth=False,
                           polys={layer: [rectangle(4, 0.5, 6, 1.5)]})


def plane():
    return dict(nets=["A"], layer="F.Cu", plane="In1.Cu",
                net="GND", min_percent=100, max_vias=0)


class FlightAuditTests(unittest.TestCase):
    def setUp(self):
        zone = SimpleNamespace(net="GND", rule=False,
                               fills={"In1.Cu": [rectangle(-2, -2, 12, 6)]})
        self.board = SimpleNamespace(
            tracks=[Track("A", [(0, 0), (10, 0)], 0.2, "F.Cu"),
                    Track("SDA", [(0, 4), (10, 4)], 0.2, "F.Cu")],
            pads=[pad()], zones=[zone], drawings=[],
            copper=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
        self.gap = dict(a=["A"], b=["SDA"], min=0.4)

    def check(self, should_pass, **options):
        report = audit(self.board, options)
        json.dumps(report, allow_nan=False)
        self.assertEqual(not report["violations"], should_pass, report)
        return report["metrics"]

    def test_full_policy(self):
        m = self.check(True, widths_mm={"A": 0.2}, separation_mm=[self.gap],
                       reference=[plane()], via_pad_gap_mm=0.05)
        self.assertEqual((m["total_mm"], m["segments"], m["vias"]), (20, 2, 0))
        self.assertEqual(m["reference"][0]["percent"], 100)
        self.assertAlmostEqual(m["separation_mm"][0]["min_mm"], 0.4)
        self.assertIsNone(m["via_pad_gap_mm"])

    def test_pad_is_closer_than_track(self):
        self.gap["min"] = 1
        self.check(False, separation_mm=[self.gap])
        self.board.pads[0] = pad(layer="B.Cu")
        self.assertAlmostEqual(self.check(True, separation_mm=[self.gap])
                               ["separation_mm"][0]["min_mm"], 3.8)

    def test_via_on_back_pad_and_between_nets(self):
        self.board.pads[0] = pad(layer="B.Cu")
        self.board.tracks.append(Track("A", [(5, 0.1)], 0.6, drill=0.3))
        self.assertAlmostEqual(self.check(False, separation_mm=[self.gap])
                               ["separation_mm"][0]["min_mm"], 0.1)
        self.board.pads[0].net = "A"
        self.check(True, via_pad_gap_mm=0.1)
        self.check(False, via_pad_gap_mm=0.101)
        self.board.tracks[-1].pts = [(5, 1)]
        self.check(False, via_pad_gap_mm=0)

    def test_refill_hole_and_layer_change(self):
        self.board.zones[0].fills["In1.Cu"] = [rectangle(-1, -1, 4, 5),
                                              rectangle(6, -1, 12, 5)]
        self.board.tracks.append(Track("A", [(1, 2), (3, 2)], 0.2, "B.Cu"))
        r = self.check(False, reference=[plane()])["reference"][0]
        self.assertEqual((r["void_mm"], r["off_layer_mm"]), (2, 2))
        self.assertAlmostEqual(r["percent"], 100 * 8 / 12)

    def test_drill_and_via_limit(self):
        self.board.tracks.append(Track("A", [(5, 0)], 0.6, drill=0.4))
        rule = dict(plane(), min_percent=95)
        r = self.check(False, reference=[rule])["reference"][0]
        self.assertAlmostEqual(r["void_mm"], 0.4)
        rule["max_vias"] = 1
        self.check(True, reference=[rule])

    def test_drill_edge_between_circle_vertices(self):
        # A centreline normal midway between vertices of an inscribed polygon
        # would incorrectly allow this trace, 0.00002 mm inside the drill.
        angle = math.pi / 256
        self.board.pads = [SimpleNamespace(net="", drill=2, npth=True, x=0, y=0, polys={})]
        near = 1.1 - .00002
        self.board.tracks[0].pts = [(r * math.cos(angle), r * math.sin(angle)) for r in (near, 3)]
        m = self.check(False, reference=[dict(plane(), cover_width=True)])["reference"][0]
        self.assertLess(m["by_net"]["A"]["plane"]["limiting"]["slack_mm"], 0)
        self.board.tracks[0].pts = [(1.1, 0), (3, 0)]
        self.check(True, reference=[dict(plane(), cover_width=True)])

    def test_coverage_threshold_applies_per_net(self):
        self.board.tracks[1].layer = "B.Cu"
        rule = dict(plane(), nets=["A", "SDA"], min_percent=45)
        r = self.check(False, reference=[rule])["reference"][0]
        self.assertEqual(r["percent"], 50)
        self.assertEqual(r["by_net"]["SDA"]["percent"], 0)

    def test_plane_must_be_present_filled_and_adjacent(self):
        for name in ("B.Cu", "Bogus.Cu", "In2.Cu"):
            self.check(False, reference=[dict(plane(), plane=name)])
        self.board.zones[0].fills.clear()
        self.check(False, reference=[plane()])

    def test_narrow_trace_unknown_and_unrouted_nets(self):
        self.board.tracks.append(Track("A", [(10, 0), (11, 0)], 0.1, "F.Cu"))
        self.check(False, widths_mm={"A": 0.2})
        self.check(False, separation_mm=[dict(self.gap, b=["SDA", "typo"])])
        self.board.pads.append(pad("B"))
        self.check(False, widths_mm={"B": 0.1})
        self.check(False, reference=[dict(plane(), nets=["A", "B"])])

    def test_edge_margin_with_full_coverage(self):
        self.board.zones[0].fills["In1.Cu"] = [rectangle(-1, -2, 12, 6)]
        report = self.check(False, reference=[dict(plane(), margin_mm=1.5)])["reference"][0]
        self.assertEqual(report["percent"], 100)
        self.assertAlmostEqual(report["by_net"]["A"]["plane"]["margin_violation_mm"], 0.5)
        self.check(True, reference=[dict(plane(), margin_mm=1.0)])
        for bad in [dict(plane(), margin_mm=-1), dict(plane(), margin_mm=.2, min_percent=98)]:
            with self.assertRaises(ValueError):
                validate({"reference": [bad]})

    def test_width_follows_each_trace_and_margin_is_a_floor(self):
        self.board.zones[0].fills["In1.Cu"] = [rectangle(-1, -.125, 12, 6)]
        # The closest segment is narrow and fits. The wide segment is farther
        # from the edge but extends 0.05 mm beyond the copper.
        self.board.tracks += [Track("A", [(10, 0), (10, .125)], .2, "F.Cu"),
                              Track("A", [(10, .125), (11, .125)], .6, "F.Cu")]
        self.check(True, reference=[dict(plane(), margin_mm=.1)])
        rule = dict(plane(), cover_width=True)
        report = self.check(False, reference=[rule])["reference"][0]
        self.assertEqual(report["percent"], 100)
        m = report["by_net"]["A"]["plane"]
        self.assertEqual(m["min_margin_mm"], .125)
        self.assertAlmostEqual(m["margin_violation_mm"], 1)
        worst = m["limiting"]
        self.assertEqual((worst["width_mm"], worst["available_mm"], worst["required_mm"]), (.6, .25, .3))
        self.assertAlmostEqual(worst["slack_mm"], -.05)
        self.assertEqual([p[1] for p in worst["xy_mm"]], [.125, -.125])
        self.board.tracks[-1].size = .5
        self.check(True, reference=[rule])
        m = self.check(False, reference=[dict(rule, margin_mm=.2)])["reference"][0]["by_net"]["A"]["plane"]
        self.assertAlmostEqual(m["margin_violation_mm"], 10.075)
        self.assertEqual(m["limiting"]["width_mm"], .2)
        self.assertEqual(m["limiting"]["required_mm"], .2)

    def test_cover_width_option_and_other_layers(self):
        self.board.tracks.append(Track("A", [(10, 0), (11, 0)], .2, "B.Cu"))
        m = self.check(False, reference=[dict(plane(), cover_width=True)])["reference"][0]
        self.assertEqual(m["off_layer_mm"], 1)
        partial = dict(plane(), min_percent=90)
        previous = self.check(True, reference=[partial])
        self.assertEqual(self.check(True, reference=[dict(partial, cover_width=False)]), previous)
        with self.assertRaisesRegex(ValueError, "min_percent"):
            validate({"reference": [dict(partial, cover_width=True)]})
        for value in [0, 1, "true", None, [], {}]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "boolean"):
                validate({"reference": [dict(plane(), cover_width=value)]})

    def test_filled_polygon_with_a_bridged_hole(self):
        self.board.zones[0].fills["In1.Cu"] = [
            [(-1, -2), (12, -2), (12, 6), (-1, 6), (-1, .08),
             (4, .08), (4, 1), (6, 1), (6, .08), (4, .08), (-1, .08)]]
        self.check(True, reference=[plane()])
        m = self.check(False, reference=[dict(plane(), cover_width=True)])["reference"][0]
        self.assertEqual(m["by_net"]["A"]["plane"]["components"], 1)
        self.assertAlmostEqual(m["by_net"]["A"]["plane"]["margin_violation_mm"], 2.12)

    def test_preflight_excludes_refillable_copper(self):
        self.board.zones.append(SimpleNamespace(net="SDA", rule=False,
            fills={"F.Cu": [rectangle(0, .2, 2, .4)]}))
        checks = {"separation_mm": [self.gap]}
        self.assertEqual(audit(self.board, checks, fixed_only=True)["violations"], [])
        self.assertTrue(audit(self.board, checks)["violations"])

    def test_invalid_rules(self):
        validate({})
        for bad in [None, [], {"refrence": []}, {"reference": None}, {"separation_mm": []},
                    {"widths_mm": {}}, {"widths_mm": {"A": 0}}, {"widths_mm": {"A": True}},
                    {"widths_mm": {"A": float("nan")}}, {"via_pad_gap_mm": -1},
                    {"via_pad_gap_mm": float("inf")}, {"reference": [dict(plane(), typo=1)]},
                    {"reference": [dict(plane(), max_vias=1.5)]}, {"reference": [dict(plane(), nets="A")]},
                    {"reference": [dict(plane(), min_percent=101)]}, {"reference": [dict(plane(), net="A")]},
                    {"separation_mm": [dict(self.gap, min="1")]}, {"separation_mm": [dict(self.gap, b=["A"])]},
                    {"separation_mm": [dict(self.gap, a=["A", "A"])]}, {"separation_mm": [dict(self.gap, a=[])]}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(bad)


if __name__ == "__main__":
    unittest.main()
