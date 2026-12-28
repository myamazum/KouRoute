"""Contract tests for the routing plan and the KiCadRoutingTools interface."""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import krt, plan
from kouroute.board import Board
from kouroute.sexpr import parse

EX = ROOT / "examples" / "pipeline" / "drone_sensor.kicad_pcb"


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.board = Board(str(EX))
        self.cfg = plan.load(EX.with_suffix(".json"), self.board)

    def test_shape_and_grid_errors(self):
        for bad in (None, {}, dict(self.cfg, unexpected=True), dict(self.cfg, grid_mm=10**400)):
            with self.assertRaises(ValueError):
                plan.check(bad, self.board)

    def test_negative_supply_and_reserved_tokens(self):
        for name in ("-3V3", "--all", "-bad", "V\x00X"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                board = Path(temp) / "test.kicad_pcb"
                board.write_text(EX.read_text().replace("VCC", name))
                board.with_suffix(".kicad_pro").write_text(EX.with_suffix(".kicad_pro").read_text())
                cfg = json.loads(json.dumps(self.cfg).replace('"VCC"', json.dumps(name)))
                if name != "-3V3":
                    with self.assertRaisesRegex(ValueError, "literal"):
                        plan.check(cfg, Board(str(board)))
                    continue
                plan.check(cfg, Board(str(board)))
                for mode in ("route", "rails"):
                    args = krt.arguments(cfg, self.board.copper, mode)
                    self.assertEqual(args.count(name), 2)
                    self.assertIn("!MOTOR", args)
                    start = args.index("--layer-costs") + 1
                    self.assertEqual(args[start:start + 4], ["1", "-1", "-1", "1"])

    def test_missing_reference_zone(self):
        self.cfg["planes"].pop("GND")
        with self.assertRaisesRegex(ValueError, "missing reference zone"):
            plan.check(self.cfg, self.board)

    def test_island_and_invalid_outline(self):
        self.board.outlines = [[(90, 90), (118, 90), (118, 110), (90, 110)],
                               [(91, 91), (117, 91), (117, 109), (91, 109)]]
        self.board.holes = [[(90.5, 90.5), (117.5, 90.5), (117.5, 109.5), (90.5, 109.5)]]
        plan.check(self.cfg, self.board)
        for ring in ([(89, 91), (93, 91), (93, 92), (89, 92)],
                     [(99, 92), (101, 94), (99, 94), (101, 92)]):
            self.board.holes = [ring]
            with self.assertRaisesRegex(ValueError, "outlines"):
                plan.check(self.cfg, self.board)

    def test_preserve_existing_copper_options(self):
        candidate = copy.deepcopy(self.board)
        candidate.tracks[0].pts.reverse()
        self.assertEqual(plan.invariant(self.board, candidate, self.cfg), [])
        candidate.tracks[0].node.append(parse("(solder_mask_margin 0.1)"))
        self.assertTrue(plan.invariant(self.board, candidate, self.cfg))

    def test_refill_cannot_redefine_fixed_copper(self):
        saved = copy.deepcopy(self.board)
        plan.verify_start(self.board, saved)
        saved.tracks[0].size += 0.02
        with self.assertRaisesRegex(ValueError, "existing copper"):
            plan.verify_start(self.board, saved)
        saved.tracks.clear()
        with self.assertRaisesRegex(ValueError, "existing copper"):
            plan.verify_start(self.board, saved)

    def test_group_member_cannot_be_replaced_by_a_copy(self):
        self.board.root.append(parse(f'(group (members "{self.board.tracks[0].uid}"))'))
        candidate = copy.deepcopy(self.board)
        candidate.tracks[0].uid = "replacement"
        with self.assertRaisesRegex(ValueError, "grouped copper"):
            plan.verify_start(self.board, candidate)
        self.assertIn("group or tuning pattern members changed", plan.invariant(self.board, candidate, self.cfg))

    def test_via_model(self):
        for option in ("", "blind", "micro", "(remove_unused_layers yes)", "(padstack (mode custom))"):
            with self.subTest(option=option):
                node = parse(f'(via {option} (at 100 100) (size 0.6) (drill 0.3) '
                             '(layers "F.Cu" "B.Cu") (net "VCC"))')
                candidate = copy.deepcopy(self.board)
                candidate.tracks.append(candidate._track(node))
                messages = plan.invariant(self.board, candidate, self.cfg)
                self.assertEqual(bool(messages), bool(option))


class KrtTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.pcb = Path(td.name) / EX.name
        self.brief = self.pcb.with_suffix(".design-brief.json")
        self.policy = {"separation_mm": [{"a": ["SCL"], "b": ["SENS1"], "min": 1.0}]}
        self.report = self.pcb.parent / "router.json"

    def test_dependencies_and_archive_diagnostics(self):
        with patch.object(krt.platform, "machine", return_value="x86_64"), patch.object(krt.sys, "platform", "linux"):
            with self.assertRaisesRegex(ValueError, "not found"):
                krt.check_archive(self.pcb)
            with patch.object(krt, "check_geometry"), patch.object(krt.importlib, "import_module",
                    side_effect=[object(), ImportError("scipy missing")]):
                with self.assertRaisesRegex(ValueError, "scipy.*requirements-pipeline"):
                    krt.check_router()
        with patch.object(krt.platform, "machine", return_value="other"):
            with self.assertRaisesRegex(ValueError, "Linux x86_64"):
                krt.check_archive(self.pcb)
        for version, geos in [("1.8", (3, 11)), ("2.0", (3, 9))]:
            mock = SimpleNamespace(__version__=version, geos_version=geos)
            with patch.object(krt, "_dependency", return_value=mock), self.assertRaisesRegex(ValueError, "GEOS"):
                krt.check_geometry()

    def test_archive_extraction_requires_empty_folder(self):
        self.report.write_text("keep")
        with patch.object(krt, "check_archive", return_value=b""), patch.object(krt, "check_router"):
            with self.assertRaisesRegex(ValueError, "empty"):
                krt.unpack("test", self.pcb.parent)
        self.assertEqual(self.report.read_text(), "keep")

    def test_child_search_path_does_not_include_output_directory(self):
        plugins = self.pcb.parent / "plugins"
        with patch.dict(os.environ, PYTHONPATH=os.pathsep + "relative"), patch.object(krt, "run_process") as run:
            krt.run(plugins, "smooth", EX, self.pcb, {}, [], 10)
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep),
                         [str(plugins / "rust_router"), os.path.abspath("relative")])

    def test_brief_merges_by_rule_and_keeps_notes(self):
        original = {"keep_away": [{"rule": "SCL:SENS1:1", "why": "test"}], "other": True}
        self.brief.write_text(json.dumps(original))
        self.assertEqual(krt.brief(self.pcb, self.policy), original)
        self.assertEqual(self.brief.read_text(), json.dumps(original))
        for value in (None, "unknown"):
            self.brief.write_text(json.dumps({"keep_away": value}))
            self.assertEqual(krt.brief(self.pcb, {})["keep_away"], value)
            self.assertEqual(krt.brief(self.pcb, self.policy)["keep_away"], ["SCL:SENS1:1.0"])

    def test_brief_ambiguous_rules(self):
        for rows in (["SCL:A:1", "SCL:A:1.0"], [None], ["SCL:A:0"], ["SCL:A:12"],
                     ["SCL:A:1;X:B:2"], [{"rule": "SCL:A:1", "wrong": 1}]):
            self.brief.write_text(json.dumps({"keep_away": rows}))
            with self.assertRaises(ValueError):
                krt.brief(self.pcb, {})
        self.brief.write_text("{}")
        for name in ("class=logic", "SCL;SDA"):
            self.policy["separation_mm"][0]["a"] = [name]
            with self.assertRaisesRegex(ValueError, "literal net name"):
                krt.brief(self.pcb, self.policy)

    def test_duplicate_and_nonfinite_json(self):
        for raw in ('{"x":{"a":1,"a":2}}', '{"x":NaN}', '{"x":1e999}', '{"x":-Infinity}'):
            self.brief.write_text(raw)
            with self.assertRaises(ValueError):
                krt.brief(self.pcb, {})

    def test_design_rule_report(self):
        change = {"kind": "track_width", "net_name": "VCC", "requested": 0.25, "delivered": 0.2, "count": 2}
        rules = {"narrowed": [change], "count": 2, "escalation_policy": "off",
                 "unsupported_rules": [], "fab_tier_escalations": 0}
        self.report.write_text(json.dumps({"design_rules": rules}))
        self.assertTrue(krt.repairable(krt.read_report(self.report), ["VCC"]))
        for bad in (None, {}, dict(rules, count=1), dict(rules, escalation_policy="auto"),
                    dict(rules, narrowed=[None]), dict(rules, fab_tier_escalations=False),
                    dict(rules, narrowed=[dict(change, delivered=0.3)]), dict(rules, unsupported_rules=None)):
            self.report.write_text(json.dumps({"design_rules": bad}))
            with self.assertRaisesRegex(ValueError, "design_rules"):
                krt.read_report(self.report)
        for bad in (None, {}, {"design_rules": None}, {"design_rules": dict(rules, narrowed=[None])}):
            self.assertFalse(krt.repairable(bad, ["VCC"]))


if __name__ == "__main__":
    unittest.main()
