"""Contract, invariant and candidate-selection tests, without external tools."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import flight_audit, krt, pipeline, plan
from kouroute.board import Board, Track

EX = ROOT / "examples" / "pipeline" / "drone_sensor.kicad_pcb"


def stage(name, ok, vias, mm):
    return {"name": name, "accepted": ok, "drc": {"warnings": 0},
            "metrics": {"vias": vias, "outside_mm": mm, "segments": 2}}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.b = Board(str(EX))
        self.c = plan.load(EX.with_suffix(".json"), self.b)

    def test_partition(self):
        for bad in ([], ["SCL"], ["MOTOR", "MOTOR"], ["motor"], ["*"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan.check(dict(self.c, manual=bad), self.b)

    def test_manual_requires_existing_copper(self):
        self.b.tracks.clear()
        with self.assertRaisesRegex(ValueError, "manual nets"):
            plan.check(self.c, self.b)

    def test_ambiguous_json(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            json.loads('{"MOTOR":0.6,"MOTOR":0.2}', object_pairs_hook=plan.unique)

    def test_require_project_and_known_rules(self):
        for key, invalid in [("smooth", "false"), ("via_cost", 0), ("grid_mm", True),
                             ("power", ["MOTOR"]), ("planes", {"GND":"B.Cu"}),
                             ("planes", {"GND":"In1.Cu", "VCC":"In1.Cu"}),
                             ("audit", {"widths_mm": {"UNKNOWN": 0.8, "VCC": 0.25, "GND": 0.25}})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                plan.check(dict(self.c, **{key: invalid}), self.b)
        self.b.rules.found = False
        with self.assertRaises(ValueError):
            plan.check(self.c, self.b)

    def test_cutout_and_concave_outline(self):
        p = self.b.pads[0]
        x, y = p.x, p.y
        self.b.holes = [[(x-0.5,y-0.5), (x+0.5,y-0.5), (x+0.5,y+0.5), (x-0.5,y+0.5)]]
        with self.assertRaisesRegex(ValueError, "outside board material"):
            plan.check(self.c, self.b)
        self.b.holes = []
        self.b.outlines = [[(90,90),(118,90),(118,110),(90,110),(90,y+0.5),
                           (x+0.5,y+0.5),(x+0.5,y-0.5),(90,y-0.5)]]
        with self.assertRaisesRegex(ValueError, "outside board material"):
            plan.check(self.c, self.b)

    def test_lock_unlocked_tracks_in_copy(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / EX.name
            for mark in ("", "(locked no)", "(locked yes)"):
                target.write_text(EX.read_text().replace("(locked yes)", mark))
                b = Board(str(target))
                plan.lock(b, target)
                self.assertEqual(plan.invariant(self.b, Board(str(target)), self.c), [])

    def test_move_existing_track(self):
        mod = copy.deepcopy(self.b)
        mod.tracks[0].pts[0] = (92.9, 108)
        self.assertTrue(plan.invariant(self.b, mod, self.c))

    def test_unapproved_copper(self):
        for net, layer in [("MOTOR", "F.Cu"), ("SCL", "In1.Cu")]:
            mod = copy.deepcopy(self.b)
            mod.tracks.append(Track(net, [(0,0), (1,1)], 0.2, layer))
            self.assertTrue(plan.invariant(self.b, mod, self.c))

    def test_pad_and_outline_protection(self):
        for key in ("footprint", "gr_rect"):
            mod = copy.deepcopy(self.b)
            mod.root.get(key).append("changed")
            self.assertTrue(plan.invariant(self.b, mod, self.c))

    def test_group_scope(self):
        args = krt.arguments(self.c, self.b.copper, "route")
        self.assertIn("!MOTOR", args)
        i = args.index("--layer-costs") + 1
        self.assertEqual(args[i:i + 4], ["1", "-1", "-1", "1"])
        self.assertIn("--strict-sizes", args)
        self.assertNotIn("--given", krt.arguments(self.c, self.b.copper, "smooth"))
        self.assertEqual(krt.brief(EX, self.c["audit"])["keep_away"],
                         ["SCL,SDA:SENS1,SENS2:1.0", "MOTOR:SENS1,SENS2:2.0"])

    def test_repair_only_for_width(self):
        for net, kind, count, ok in [("GND", "track_width", 0, True), ("VCC", "via", 0, False),
                                      ("SCL", "track_width", 0, False), ("GND", "track_width", 1, False)]:
            report = {"design_rules":{"fab_tier_escalations": count, "narrowed":[{"net_name":net, "kind":kind}]}}
            self.assertEqual(krt.repairable(report, self.c["power"]), ok)
        self.assertFalse(krt.repairable({}, self.c["power"]))

    def test_wrong_release(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(ValueError, "expected KiCadRoutingTools"):
            krt.unpack(EX, td)

    def test_selection_blocks_failed_smoothing_and_comparison(self):
        clean = stage("krt_rails", True, 12, 58)
        shorter = stage("krt_smooth", False, 12, 57)
        pfr = stage("pfr_smooth", True, 8, 50)
        self.assertIsNone(pipeline.select([shorter, pfr]))
        self.assertIs(pipeline.select([clean, shorter, pfr]), clean)
        shorter["accepted"] = True
        self.assertIs(pipeline.select([clean, shorter, pfr]), shorter)

    def test_length_excludes_same_net_pads(self):
        audited = flight_audit.audit(self.b, {})["metrics"]
        self.assertEqual(audited["total_mm"], 22)
        self.assertAlmostEqual(audited["outside_mm"], 20.5)


if __name__ == "__main__":
    unittest.main()
