"""Topology and lock boundaries for span-level rerouting."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute.board import Board, Pad, Track
from kouroute.sexpr import parse
from kouroute.spans import chains


def edge(name, a, b, width=0.2, layer="F.Cu", **kw):
    return Track("S", [a, b], width, layer, uid=name, **kw)


def fixture(*traces, pads=(), group=""):
    return SimpleNamespace(tracks=list(traces), copper=["F.Cu", "B.Cu"], pads=pads,
                           zones=[], drawings=[], root=parse(f"(kicad_pcb {group})"))


def runs(b, ids=None):
    names = {t.uid for t in b.tracks} if ids is None else ids
    return [r["uids"] for r in chains(b, "S", names)]


class SpanTests(unittest.TestCase):
    def setUp(self):
        self.line = [edge("a", (2, 0), (0, 0)), edge("b", (2, 0), (4, 0)),
                     edge("c", (6, 0), (4, 0)), edge("d", (6, 0), (8, 0))]

    def test_order_direction_and_immutable_ids(self):
        board = fixture(*reversed(self.line))
        ids = set("abcd")
        expected = [{"uids": list("abcd"), "points": [(i, 0) for i in range(0, 9, 2)],
                     "layer": "F.Cu", "width": 0.2}]
        self.assertEqual(chains(board, "S", ids), expected)
        self.assertEqual(ids, set("abcd"))
        self.assertEqual(self.line[0].pts, [(2, 0), (0, 0)])
        self.assertEqual(runs(board, set("acd")), [["a"], ["c", "d"]])
        self.assertEqual(runs(board, set()), [])

    def test_branch_and_different_width(self):
        board = fixture(*self.line, edge("e", (4, 0), (4, 2)))
        self.assertCountEqual(runs(board), [["a", "b"], ["c", "d"], ["e"]])
        board.tracks.pop()
        self.line[1].size = 0.3
        self.assertEqual(runs(board), [["a"], ["b"], ["c", "d"]])

    def test_midsegment_branch_crossover_and_near_end(self):
        for x in (3, 3.95):
            with self.subTest(x=x):
                board = fixture(*self.line, edge("e", (x, 0), (x, 2)))
                self.assertFalse(any("b" in seq for seq in runs(board)))
        board = fixture(*self.line, edge("e", (3, -1), (3, 2)))
        self.assertEqual(runs(board), [["a"], ["c", "d"]])
        board.tracks[-1].layer = "B.Cu"
        self.assertEqual(runs(board), [list("abcd"), ["e"]])

    def test_tee_touching_only_by_track_width(self):
        board = fixture(*self.line, edge("e", (3, 0.18), (3, 2)))
        self.assertEqual(runs(board), [["a"], ["e"], ["c", "d"]])

    def test_pad_and_via(self):
        pad = Pad(4, 0, "S", False, 0, {"F.Cu": [[(3.7, -0.2), (4.3, -0.2), (4.3, 0.2), (3.7, 0.2)]]},
                  None, "p")
        self.assertEqual(runs(fixture(*self.line, pads=[pad])), [["a", "b"], ["c", "d"]])
        via = Track("S", [(4, 0)], 0.5, drill=0.25, uid="v")
        self.assertEqual(runs(fixture(*self.line, via)), [["a", "b"], ["c", "d"]])
        for x in (3, 3.95):
            via.pts = [(x, 0)]
            self.assertNotIn("b", {uid for span in runs(fixture(*self.line, via)) for uid in span})
        self.assertEqual(runs(fixture(edge("e", (3, 0), (5, 0)), pads=[pad])), [])
        self.assertEqual(runs(fixture(edge("e", (3.9, 0), (4.1, 0)), pads=[pad])), [])

    def test_group_and_tuning_are_pinned(self):
        for key in ("group", "generated"):
            b = fixture(*self.line, group=f'({key} (members "b"))')
            self.assertEqual(runs(b), [["a"], ["c", "d"]])

    def test_arc_and_mask(self):
        self.line[1].pts = [(2, 0), (3, 1), (4, 0)]
        self.assertEqual(runs(fixture(*self.line)), [["a"], ["c", "d"]])
        for node in ("(arc)", "(segment (solder_mask_margin 0.05))"):
            self.line[1].pts = [(2, 0), (4, 0)]
            self.line[1].node = parse(node)
            self.assertEqual(runs(fixture(*self.line)), [["a"], ["c", "d"]])

    def test_no_ring_duplicate_overlap_or_empty_net(self):
        board = fixture(edge("a", (0, 0), (2, 0)), edge("b", (2, 0), (2, 2)), edge("c", (2, 2), (0, 0)))
        self.assertEqual(runs(board), [])
        self.assertEqual(chains(board, "", set("abc")), [])
        self.assertEqual(runs(fixture(edge("a", (0, 0), (2, 0)), edge("b", (1, 0), (2, 0)))), [])
        with self.assertRaises(ValueError):
            runs(fixture(self.line[0], self.line[0]))

    def test_skip_net_tied_to_plane_or_graphic(self):
        board = fixture(*self.line)
        board.zones = [SimpleNamespace(net="S", rule=False)]
        self.assertEqual(runs(board), [])
        board.zones[0].rule = True
        self.assertEqual(runs(board), [list("abcd")])
        board.drawings = [(["F.Cu"], "S", [[(0, 0), (1, 0), (0, 1)]])]
        self.assertEqual(runs(board), [])

    def test_real_input_lock_mask(self):
        board = Board(str(ROOT / "examples/pipeline/revision/signals.kicad_pcb"))
        free = {t.uid for t in board.tracks if not t.node.flag("locked")}
        result = chains(board, "OUT1", free)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(result[0]["uids"]), 4)
        self.assertTrue(set(result[0]["uids"]) <= free)


if __name__ == "__main__":
    unittest.main()
