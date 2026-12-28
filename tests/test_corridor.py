"""Analytic and cross-check cases for the local route search geometry."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kouroute.board import Pad, Track, Zone
from kouroute.corridor import Corridor
from kouroute.flight_audit import audit


def box(x, y, u, v):
    return [(x, y), (u, y), (u, v), (x, v)]


def trace(net, y, layer="F.Cu"):
    return Track(net, [(1, y), (11, y)], 0.2, layer)


class CorridorTests(unittest.TestCase):
    def setUp(self):
        self.face = "F.Cu"
        self.ground = "In1.Cu"
        self.fill = [box(0, 0, 12, 10)]
        z = Zone("GND", [self.ground], [], {self.ground: self.fill}, False, False, False, 0)
        rules = SimpleNamespace(edge=.4, min_clearance=.15, hole=.25, sizes=lambda n: [.2, .3 if n == "HV" else .16])
        self.board = SimpleNamespace(tracks=[trace("A", 4)], pads=[], zones=[z], drawings=[],
                                     copper=[self.face, self.ground, "In2.Cu", "B.Cu"],
                                     rules=rules, outlines=[box(0, 0, 12, 10)], holes=[])
        self.rule = {"nets": ["A"], "layer": self.face, "plane": self.ground, "net": "GND",
                     "min_percent": 100, "max_vias": 0, "cover_width": True}
        self.audit = {"reference": [self.rule]}

    def search(self, width=.2, **guards):
        return Corridor(self.board, "A", self.face, width, self.audit, guards)

    def test_even_narrow_slit_crossing_rejected(self):
        self.fill[:] = [box(0, 0, 4.123456, 10), box(4.123457, 0, 12, 10)]
        c = self.search()
        self.assertTrue(c.valid((1, 3), (4, 3)))
        self.assertTrue(c.valid((5, 3), (11, 3)))
        self.assertFalse(c.valid((1, 3), (11, 3)))
        self.assertFalse(c.plane_valid((1, 3), (11, 3)))

    def test_full_width_margin_and_endcap(self):
        self.fill[:] = [box(2, 2, 10, 8)]
        c = self.search()
        self.assertTrue(c.plane_valid((2.1, 2.1), (9.9, 7.9)))
        self.assertFalse(c.plane_valid((2.0995, 2.1), (9.9, 7.9)))
        self.assertFalse(self.search(.4).plane_valid((3, 2.1), (8, 2.1)))
        self.rule["margin_mm"] = .5
        self.assertFalse(self.search().valid((3, 2.4), (4, 2.9)))
        self.assertTrue(self.search().valid((3, 2.5), (4, 3)))

    def test_union_and_holes(self):
        self.fill[:] = [box(0, 0, 5, 10), box(5, 0, 12, 10)]
        self.assertTrue(self.search().valid((2, 5), (10, 5)))
        self.board.tracks.append(Track("A", [(2, 5)], .6, drill=.4))
        self.board.pads.append(Pad(8, 5, "", True, .3, {}, (1, 0), "h"))
        c = self.search()
        self.assertFalse(c.plane_valid((1, 5), (4, 5)))
        self.assertFalse(c.plane_valid((7, 5), (9, 5)))
        self.assertTrue(c.plane_valid((1, 5.3), (3, 5.3)))
        self.assertFalse(c.valid((7, 5.3), (9, 5.3)))

    def test_board_and_keepout_without_plane(self):
        self.audit = {}
        self.board.holes = [box(3, 4, 4, 6)]
        self.board.zones.append(Zone("", ["F.Cu"], [box(6, 3, 7, 5)], {}, True, False, True, 0))
        c = self.search()
        self.assertTrue(c.plane_valid((-1, 3), (10, 3)))
        self.assertFalse(c.valid((-1, 3), (10, 3)))
        self.assertTrue(c.valid((.5, 2), (2, 3)))
        self.assertFalse(c.valid((.499, 2), (2, 3)))
        self.assertFalse(c.valid((2, 5), (5, 5)))
        self.assertFalse(c.valid((5, 2.91), (9, 2.91)))
        self.assertTrue(c.valid((5, 2.9), (9, 2.9)))

    def test_net_class_radius_pad_via_and_layer(self):
        self.board.tracks += [trace("HV", 6), trace("B", 2, "B.Cu"), Track("B", [(3, 2)], .8, drill=.2)]
        self.board.pads.append(Pad(8, 2, "B", False, 0, {self.face: [box(7, 1, 9, 3)]}, (1, 0), "b"))
        c = self.search()
        self.assertTrue(c.valid((1, 5.5), (10, 5.5)))
        self.assertFalse(c.valid((1, 5.51), (10, 5.51)))
        self.assertTrue(c.valid((4, 2), (5, 2)))
        self.assertFalse(c.valid((2, 2.65), (4, 2.65)))
        self.assertFalse(c.valid((6, 3.25), (10, 3.25)))

    def test_pairwise_guards_and_audit_separation(self):
        self.board.tracks += [trace("B", 8), trace("C", 2)]
        self.audit["separation_mm"] = [{"a": ["C"], "b": ["A"], "min": .8}]
        self.assertTrue(self.search().valid((3, 4.5), (6, 4.5)))
        self.assertFalse(self.search().valid((3, 2.9), (6, 2.9)))
        c = self.search(watch=["A", "B"], protect_pairs=True)
        self.assertTrue(c.valid((1, 4), (11, 4)))
        self.assertFalse(c.valid((1, 4), (11, 4.0005)))
        self.assertFalse(self.search(separate_from=["C"]).valid((1, 3.5), (2, 3.5)))

    def test_numpy_matches_refill_audit_on_random_edges(self):
        self.fill[:] = [box(0, 0, 5, 10), box(5, 1, 8, 4), box(8, 0, 12, 10)]
        self.rule["margin_mm"] = .25
        c = self.search()
        a, b = np.random.default_rng(7).uniform([1, 1], [11, 9], size=(2, 60, 2))
        batch = c.valid_many(a, b)
        self.assertTrue(batch.any() and not batch.all())
        for x, y, valid in zip(a, b, batch):
            self.board.tracks[0].pts = [tuple(x), tuple(y)]
            self.assertEqual(valid, not audit(self.board, self.audit)["violations"])
            self.assertEqual(valid, c.valid(y, x))

    def test_vector_and_point_inputs(self):
        c = self.search()
        p = np.asarray([[1, 3], [3, 2], [0, 5], [11.6, 1]])
        np.testing.assert_array_equal(c.valid_many(p, p), [True, True, False, False])
        self.assertFalse(c.valid((1, 0), (1, 0)))
        self.assertEqual(c.valid_many(p[:0], p[:0]).size, 0)
        many = np.tile(p, (1025, 1))
        np.testing.assert_array_equal(c.valid_many(many, many), np.tile(c.valid_many(p, p), 1025))
        for a, b in [(p, p[:1]), ([1, 2], [2, 4]), ([[np.nan, 0]], [[1, 2]])]:
            with self.assertRaises(ValueError):
                c.valid_many(a, b)

    def test_invalid_inputs_and_missing_reference(self):
        for width in [0, True, np.nan, np.inf]:
            with self.assertRaises(ValueError):
                self.search(width)
        for mod in [{"plane": "B.Cu"}, {"cover_width": False}, {"layer": "B.Cu"}]:
            self.audit["reference"] = [dict(self.rule, **mod)]
            with self.assertRaises(ValueError):
                self.search()
        self.audit["reference"] = [self.rule]
        self.fill.clear()
        with self.assertRaisesRegex(ValueError, "no filled"):
            self.search()
        self.audit = {}
        self.board.tracks = [trace("A", 3, "B.Cu"), trace("B", 3)]
        with self.assertRaisesRegex(ValueError, "newly share"):
            self.search(separate_from=["B"])
        self.board.rules.hole = np.nan
        with self.assertRaisesRegex(ValueError, "invalid project"):
            self.search()


if __name__ == "__main__":
    unittest.main()
