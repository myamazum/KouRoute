"""Small geometry, topology and permission cases independent of KiCad."""
import copy
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path

import numpy as np
import shapely as s

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import partial, path_search, plan
from kouroute.board import Board, Track

EX = ROOT / "examples/pipeline/revision"


class Surface:
    def __init__(self, shape):
        self.shape = shape

    def valid_many(self, a, b):
        return s.covers(self.shape, s.linestrings(np.stack((a, b), axis=1)))

    def valid(self, a, b):
        return self.shape.covers(s.Point(a) if a == b else s.LineString([a, b]))

    plane_valid = valid


class Search(unittest.TestCase):
    def test_short_bypass_retains_both_stubs(self):
        c = Surface(s.box(-1, -3, 12, 3) - s.box(4.11, -.67, 5.13, .69))
        path = path_search.bypass(c, (0, 0), (10, 0), .2, .1)
        self.assertEqual(len(path), 6)
        self.assertEqual(path[1][1], 0)
        self.assertEqual(path[-2][1], 0)
        self.assertTrue(all(c.valid(*e) for e in pairwise(path)))

    def test_astar_with_off_grid_terminal(self):
        c = Surface(s.box(-2, -3, 12, 4) - s.box(4.1, -.8, 5.2, .8))
        line = path_search.astar(c, (0., 0.), (10.213, .413), .2)
        self.assertEqual(line[0], (0., 0.))
        self.assertEqual(line[-1], (10.213, .413))
        self.assertTrue(path_search.joinable(line, None, None))
        self.assertTrue(all(c.valid(*edge) for edge in pairwise(line)))

    def test_disconnected_and_bounded_search(self):
        c = Surface(s.box(-1, -1, 4, 1) - s.box(1.013, -2, 1.014, 2))
        self.assertIsNone(path_search.astar(c, (0, 0), (3, 0), .25))
        c = Surface(s.box(-1, -2, 4, 2) - s.box(1, -.2, 1.1, .2))
        self.assertIsNone(path_search.astar(c, (0, 0), (3, 0), .25, limit=0))

    def test_no_backtrack_or_right_angle(self):
        self.assertFalse(path_search.joinable([(0, 0), (2, 0), (2, 1)], None, None))
        self.assertFalse(path_search.joinable([(0, 0), (2, 0)], 4, 0))
        self.assertFalse(path_search.joinable([(0, 0), (1, .2)], None, None))

    def test_window_bounds(self):
        self.assertEqual(list(partial._windows(1, 1, 3)), [(1, 2), (0, 2), (1, 3), (0, 3)])


class Preserve(unittest.TestCase):
    def setUp(self):
        raw = Board(str(EX / "signals.kicad_pcb"))
        self.removable = {t.uid for t in raw.tracks if t.net == "OUT1" and not t.node.flag("locked")}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.kicad_pcb"
            plan.lock(raw, path)
            self.base = Board(str(path))
        self.cfg = plan.load(EX / "plan.json", raw)
        self.patches = partial.propose(self.base, "OUT1", self.removable, self.cfg, {})
        self.changed = copy.copy(self.base)
        self.changed.tracks = [t for t in self.base.tracks if t.uid not in self.patches[0]["removed"]]
        self.changed.tracks += partial.additions(self.patches)
        # Verify the serialized result, with actual KiCad identifiers.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.kicad_pcb"
            self.changed.save(str(path))
            self.changed = Board(str(path))

    def test_minimal_length_repair(self):
        self.assertEqual(len(self.patches), 1)
        self.assertEqual(len(self.patches[0]["removed"]), 3)
        self.assertLess(self.patches[0]["new_mm"], self.patches[0]["old_mm"])
        self.assertEqual(partial.verify(self.base, self.changed, self.patches), [])

    def test_retained_same_net_is_protected(self):
        self.changed.tracks = [t for t in self.changed.tracks if t.uid not in self.removable]
        self.assertIn("retained", partial.verify(self.base, self.changed, self.patches)[0])

    def test_fixed_endpoints_and_width(self):
        for change in ("size", "layer", "pts"):
            b = copy.deepcopy(self.changed)
            t = next(t for t in b.tracks if not t.node.flag("locked"))
            setattr(t, change, {"size": .21, "layer": "B.Cu", "pts": [(94, 96), (105.1, 96)]}[change])
            self.assertTrue(partial.verify(self.base, b, self.patches))

    def test_disjoint_cycle(self):
        for a, b in pairwise([(96, 92), (98, 93), (96, 94), (96, 92)]):
            self.changed.tracks.append(Track("OUT1", [a, b], .2, "F.Cu"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cycle.kicad_pcb"
            self.changed.save(str(path))
            self.assertTrue(partial.verify(self.base, Board(str(path)), self.patches))

    def test_bad_grid(self):
        with self.assertRaises(ValueError):
            partial.propose(self.base, "OUT1", self.removable, dict(self.cfg, grid_mm=1e-8), {})


if __name__ == "__main__":
    unittest.main()
