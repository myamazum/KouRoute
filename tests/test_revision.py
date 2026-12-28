"""Local tests of placement and selective rip-up. No router required."""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import (
    cli,
    flight_audit,
    placement,
    plan,
    revision,
    revision_report,
    scope,
)
from kouroute.board import Board
from kouroute.sexpr import parse

EX = ROOT / "examples" / "pipeline" / "revision"


class RevisionTest(unittest.TestCase):
    def setUp(self):
        self.board = Board(str(EX / "signals.kicad_pcb"))
        self.plan = plan.load(EX / "plan.json", self.board)
        self.policy = scope.settings(self.board, plan.read_json(EX / "policy.json"))
        self.metrics = flight_audit.audit(self.board, self.plan["audit"])["metrics"]

    def eligible(self):
        return scope.eligibility(self.board, self.board, self.plan, self.policy)

    def proposals(self):
        return scope.proposals(self.eligible()[0], placement.assess(self.board), self.plan["audit"],
                               self.metrics, self.policy)

    def test_scope_requires_known_names_and_bounded_options(self):
        for kwargs in [{"eligible": x} for x in [None, [], "OUT1", ["OUT1", "OUT1"], ["NONE"]]] + [
                {"max_nets": True}, {"max_trials": 0}, {"max_nets": 1.2}, {"placement": None},
                {"objective": "coverage"}, {"objective": "fastest"}, {"typo": "ignored"}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                scope.settings(self.board, dict(self.policy, **kwargs))
        with self.assertRaises(ValueError):
            scope.settings(self.board, {}, self.plan["audit"])
        cfg = scope.settings(self.board, {}, {"reference": [{"nets": ["OUT1"]}]})
        self.assertEqual(cfg["eligible"], ["OUT1"])
        self.assertTrue(cfg["guards"]["protect_pairs"])

    def test_whole_and_partial_locks(self):
        free, protected = self.eligible()
        self.assertEqual(protected["PWM"], "manual")
        locked = [t for t in self.board.tracks if t.node.flag("locked")]
        self.assertEqual(len(locked), 1)
        self.assertNotIn(locked[0].uid, free["OUT1"])
        self.assertEqual(len(free["OUT1"]), 4)
        self.assertEqual(len(free["OUT2"]), 1)
        self.plan["power"] = ["OUT1"]
        self.assertNotIn("OUT1", self.eligible()[0])

    def test_group_and_generated_member_protect_entire_signal(self):
        uid = next(iter(self.eligible()[0]["OUT1"]))
        for key in ["generated", "group"]:
            self.board.root.append(parse(f'({key} (members "{uid}"))'))
            self.assertNotIn("OUT1", self.eligible()[0])
            self.board.root.pop()

    def test_missing_identity_cannot_authorize_removal(self):
        broken = copy.deepcopy(self.board)
        broken.tracks.pop()
        with self.assertRaises(ValueError):
            scope.eligibility(self.board, broken, self.plan, self.policy)
        broken.tracks[0].uid = broken.tracks[1].uid
        with self.assertRaises(ValueError):
            scope.indexed(broken)

    def test_release_mask_survives_serialization(self):
        free = self.eligible()[0]["OUT1"]
        with tempfile.TemporaryDirectory() as root:
            pcb = Path(root) / "edit.kicad_pcb"
            plan.lock(self.board, pcb, editable=free)
            saved = Board(str(pcb))
            self.assertEqual({t.uid for t in saved.tracks if not t.node.flag("locked")}, free)
            self.assertEqual(revision.changed_nets(self.board, saved), [])
            saved.tracks[-1].size += .01
            self.assertEqual(revision.changed_nets(self.board, saved), ["PWM"])

    def test_detour_and_budget(self):
        ranking, choices, count = self.proposals()
        self.assertEqual([r["net"] for r in ranking], ["OUT1", "OUT2"])
        self.assertEqual((choices, count), ([["OUT1"], ["OUT2"]], 2))
        self.policy.update(max_trials=1, max_nets=2)
        self.assertEqual(self.proposals()[1:], ([["OUT1"]], 3))

    def test_full_width_failure_despite_perfect_centreline(self):
        self.plan["audit"]["reference"] = [{"net": "GND", "nets": ["OUT1", "OUT2"], "min_percent": 100, "max_vias": 0}]
        detail = {"percent": 100, "vias": 0, "plane": {"components": 1, "uncovered_mm": 0, "min_margin_mm": .0995,
                                                     "limiting": {"slack_mm": -.0005}}}
        self.metrics["reference"] = [{"vias": 0, "by_net": {"OUT1": detail, "OUT2": detail}}]
        self.policy.update(max_trials=3, max_nets=2)
        ranking, trials, count = self.proposals()
        self.assertEqual((len(trials), count), (3, 3))
        self.assertEqual(trials[0], ["OUT1", "OUT2"])
        self.assertEqual(ranking[0]["reasons"], ["plane edge"])

    def test_actual_scope_excludes_new_supply_copper(self):
        b = self.board
        candidate = copy.deepcopy(b)
        extra = copy.deepcopy(candidate.tracks[-1])
        extra.pts = [(94, 105), (94, 106)]
        candidate.tracks.append(extra)
        self.assertIn("PWM", revision.changed_nets(b, candidate))
        self.assertTrue(any("unapproved" in e for e in plan.invariant(b, candidate, dict(self.plan, auto=["OUT1"]))))

    def test_priority_and_no_pfr_promotion(self):
        base = {"name": "krt", "id": "01/krt", "scope": ["OUT1"], "accepted": True, "metrics": self.metrics,
                    "improvement": 1, "removed": 2}
        stages = [dict(base, name="pfr", improvement=100), dict(base, accepted=False, improvement=99),
                  dict(base, scope=["OUT1", "OUT2"], improvement=7), base]
        self.assertIs(revision.select(stages), base)
        self.assertIsNone(revision.select(stages[:2]))
        self.assertEqual(revision.select(stages + [dict(base, improvement=2)])["improvement"], 2)

    def test_html_and_invalid_configuration(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            bad = folder / "rules.json"
            bad.write_text('{"pairs":[],"pairs":[]}')
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                for _ in range(2):
                    self.assertEqual(cli.main(["placement", str(EX / "signals.kicad_pcb"), "--out-dir",
                                               str(folder / "test"), "-c", str(bad)]), 2)
            self.assertIn("duplicate", json.loads((folder / "test/result.json").read_text())["error"])
            revision_report.save(folder, {"operation": "placement", "board": "<script>", "status": "failed"})
            self.assertNotIn("<script>", (folder / "report.html").read_text())


if __name__ == "__main__":
    unittest.main()
