"""Use refilled copper geometry to locate the nets behind aggregate failures."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kouroute import flight_audit, scope
from kouroute.board import Track


def trace(net, y, layer="F.Cu"):
    return Track(net, [(0, y), (10, y)], 0.2, layer)


class IssueTests(unittest.TestCase):
    def setUp(self):
        self.board = SimpleNamespace(copper=["F.Cu", "B.Cu"], pads=[], zones=[], drawings=[],
                                     tracks=[trace("A", 0), trace("B", 5), trace("C", 10)])

    def propose(self, audit):
        metrics = flight_audit.audit(self.board, audit)["metrics"]
        nets = ["A", "B", "C"]
        ranking, choices, _ = scope.proposals(
            {n: [n] for n in nets},
            {"nets": {n: {"span_mm": 10, "min_vias": 0} for n in nets}},
            audit, metrics, {"max_trials": 1, "max_nets": 2}, board=self.board)
        return {r["net"]: r["reasons"] for r in ranking}, choices

    def test_only_violating_pairs_in_each_set(self):
        self.board.tracks.extend([trace("X", 5.45), trace("Y", 10.42), trace("Z", 0.25, "B.Cu")])
        audit = {"separation_mm": [{"a": ["A", "B", "C"], "b": ["X", "Y", "Z"], "min": 0.3}]}
        metrics = flight_audit.audit(self.board, audit)["metrics"]
        problems = scope.issues(audit, metrics, self.board)
        self.assertEqual(set(problems), {"B", "C", "X", "Y"})
        self.assertEqual(self.propose(audit)[1], [["B", "C"]])

    def test_gap_to_filled_zone_and_exact_limit(self):
        polygon = [(0, 5.3), (10, 5.3), (10, 9.75), (0, 9.75)]
        self.board.zones.append(SimpleNamespace(net="GND", rule=False, fills={"F.Cu": [polygon]}))
        audit = {"separation_mm": [{"a": ["GND"], "b": ["A", "B", "C"], "min": 0.2}]}
        reasons, choices = self.propose(audit)
        self.assertEqual(reasons, {"A": [], "B": [], "C": ["separation"]})
        self.assertEqual(choices, [["C"]])

    def test_via_gap_only_prioritizes_responsible_net(self):
        for net, y in (("A", 0), ("C", 10)):
            self.board.tracks.append(Track(net, [(5, y)], 0.6, drill=0.3))
        rect = [(4.5, 10.4), (5.5, 10.4), (5.5, 11), (4.5, 11)]
        self.board.pads.append(SimpleNamespace(net="B", npth=False, drill=0, polys={"B.Cu": [rect]}))
        reasons, choices = self.propose({"via_pad_gap_mm": 0.15})
        self.assertEqual(reasons, {"A": [], "B": [], "C": ["via-pad gap"]})
        self.assertEqual(choices, [["C"]])
        self.assertFalse(any(self.propose({"via_pad_gap_mm": 0.1})[0].values()))


if __name__ == "__main__":
    unittest.main()
