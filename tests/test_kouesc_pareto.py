"""Offline checks for the six-layer KouESC example."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import shapely as s

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import itertools

from examples.kouesc_hard.pareto.layout import trunks
from examples.kouesc_hard.pareto.measure import plane_path, polygon_metrics, width
from examples.kouesc_hard.pareto.signals import correct_sense
from kouroute.board import Track


class KouESC(unittest.TestCase):
    def test_crossing_and_multiple_winding(self):
        bow = [(0, 0), (2, 2), (2, 0), (0, 2), (0, 0)]
        result = polygon_metrics(bow)
        self.assertEqual(result["area_mm2"], 2)
        self.assertEqual(result["signed_mm2"], 0)
        tri = [(0, 0), (2, 0), (1, 1), (0, 0)]
        self.assertEqual(polygon_metrics(tri + tri)["area_mm2"], 2)

    def test_plane_path_avoids_drill_and_cutout(self):
        board = SimpleNamespace(tracks=[Track("GND", [(1, 0)], 0.45, drill=0.2)])
        plane = s.box(-1, -1, 4, 1).difference(s.box(2, -0.5, 2.3, 0.5))
        path = plane_path(plane, board, (0, 0), (3, 0))
        self.assertTrue(plane.covers(s.LineString(path)))
        self.assertGreater(s.LineString(path).distance(s.Point(1, 0)), 0.1)
        with self.assertRaises(ValueError):
            plane_path(plane, board, (2.2, 0), (3, 0))

    def test_check_every_segment_and_same_net_holes(self):
        paths = {n: path for motor in range(1, 5) for n, path in trunks(motor).items()}
        tracks = [
            Track(n, [a, b], 2, "F.Cu")
            for n, path in paths.items()
            for a, b in itertools.pairwise(path)
        ]
        hole = SimpleNamespace(x=0, y=0, drill=1, npth=True)
        board = SimpleNamespace(tracks=tracks, pads=[hole])
        self.assertEqual(len(width(board, paths)), 12)
        tracks[-1].size = 2.1
        with self.assertRaises(ValueError):
            width(board, paths)
        tracks[-1].size = 2
        n = tracks[-1].net
        tracks.append(Track(n, [paths[n][0]], 0.45, drill=0.2))
        self.assertLess(width(board, paths)[n]["hole_gap_mm"], 0)

    def test_no_partial_shift_of_unrelated_routes(self):
        t = Track("/VBAT_IN", [(103.645, 117.425), (103.645, 120.855)], 0.3, "B.Cu")
        self.assertFalse(correct_sense([t]))
        self.assertEqual(t.pts[-1], (103.645, 120.855))


if __name__ == "__main__":
    unittest.main()
