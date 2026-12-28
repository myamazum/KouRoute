"""Integration boundaries that can be exercised without KiCad or KRT."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import cli, pipeline, plan, report
from kouroute.board import Board


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.pcb = self.root / "sensor.kicad_pcb"
        self.cfg = self.root / "sensor.json"
        for ext in (".kicad_pcb", ".kicad_pro", ".json"):
            shutil.copy(ROOT / "examples/pipeline" / ("drone_sensor" + ext), self.pcb.with_suffix(ext))
        self.args = SimpleNamespace(board=str(self.pcb), config=str(self.cfg), check_board=None,
                                    audit_only=False, prepare_only=False, with_schematic=False, compare=False)

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(map(str, args)))

    def test_template_does_not_overwrite_or_infer_ratings(self):
        path = self.root / "候補 1" / "配線.json"
        self.assertEqual(self.cli("init-plan", self.pcb, "-o", path), 0)
        b = Board(str(self.pcb))
        data = plan.load(path, b)
        self.assertEqual(data["auto"], b.nets())
        self.assertFalse(any(data[k] for k in ["power", "planes", "manual", "audit"]))
        path.write_text("keep")
        self.assertEqual(self.cli("init-plan", self.pcb, "-o", path), 2)
        self.assertEqual(path.read_text(), "keep")
        self.assertEqual(self.cli("init-plan", self.pcb, "-o", self.pcb.with_suffix(".design-brief.json")), 2)

    def test_bad_project(self):
        for content in ('null', '{}', '{"board":1}', '{"board":{}, "board":{}}', '{"board":{"a":NaN}}'):
            self.pcb.with_suffix(".kicad_pro").write_text(content)
            path = self.root / "new.json"
            self.assertEqual(self.cli("init-plan", self.pcb, "-o", path), 2)
            self.assertFalse(path.exists())

    def test_missing_or_ambiguous_design_rules(self):
        pro = self.pcb.with_suffix(".kicad_pro")
        data = plan.read_json(pro)
        pro.unlink()
        with self.assertRaisesRegex(ValueError, "original project"):
            pipeline.read_board(self.pcb, require_project=True)
        # Placement-only reads do not require a KiCad project.
        self.assertTrue(pipeline.read_board(self.pcb).pads)
        for classes in ([], [{"name": "Other"}], [{"name": "Default"}] * 2):
            data["net_settings"]["classes"] = classes
            pro.write_text(json.dumps(data))
            with self.subTest(classes=classes), self.assertRaisesRegex(ValueError, "net class"):
                pipeline.read_board(self.pcb, require_project=True)
        pro.unlink()
        try:
            pro.symlink_to(ROOT / "examples/pipeline/drone_sensor.kicad_pro")
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symbolic links")
        with self.assertRaisesRegex(ValueError, "ambiguous project path"):
            pipeline.read_board(self.pcb, require_project=True)

    def test_trailing_board_data(self):
        self.pcb.write_text(self.pcb.read_text() + "(kicad_pcb)")
        with self.assertRaisesRegex(pipeline.BoardError, "outside the board"):
            pipeline.read_board(self.pcb)

    def test_existing_directory_untouched(self):
        existing = self.root / "result.json"
        existing.write_text("keep")
        self.assertEqual(self.cli("pipeline", self.pcb, "-c", self.cfg, "--out-dir", self.root), 2)
        self.assertEqual(existing.read_text(), "keep")

    def test_conflicting_operations(self):
        for op in (["--prepare-only"], ["--compare"], ["--check-board", self.pcb]):
            with self.assertRaises(SystemExit) as ctx:
                self.cli("pipeline", self.pcb, "-c", self.cfg, "--out-dir", "unused", "--audit-only", *op)
            self.assertEqual(ctx.exception.code, 2)

    def test_changed_inputs(self):
        self.args.check_board = str(self.root / "candidate.kicad_pcb")
        review = Path(self.args.check_board)
        shutil.copy(self.pcb, review)
        job = pipeline.Job(self.args, self.root)
        job.result.update(inputs=job.inputs(), plan_sha256=pipeline.digest(self.cfg), review_sha256=pipeline.digest(review))
        job.verify_inputs()
        for path in (self.cfg, self.pcb, self.pcb.with_suffix(".kicad_pro"), review):
            old = path.read_bytes()
            path.write_bytes(old + b" ")
            with self.assertRaisesRegex(ValueError, "changed"):
                job.verify_inputs()
            path.write_bytes(old)

    def test_wrong_or_incomplete_drc(self):
        sample = dict(violations=[], unconnected_items=[], coordinate_units="mm", source=self.pcb.name,
                      included_severities=["error", "warning", "exclusion"], ignored_checks=[], schematic_parity=[])
        result = SimpleNamespace(returncode=0, stderr="")
        path = self.root / "drc.json"
        def check(**fields):
            def fake(cmd):
                self.assertFalse(path.exists())
                path.write_text(json.dumps(dict(sample, **fields)))
                return result
            with patch.object(pipeline.drc, "run", fake):
                return pipeline.drc_check(SimpleNamespace(cmd=["fake"]), self.pcb, True)
        path.write_text("stale report")
        self.assertEqual(check()["parity"], 0)
        for bad in (dict(ignored_checks=None), dict(ignored_checks=[{}]), dict(source="another.kicad_pcb"),
                    dict(included_severities=["warning"]), dict(schematic_parity=None), dict(coordinate_units="in"),
                    dict(ignored_checks=[dict(key="clearance")]), dict(ignored_checks=[dict(key="net_conflict")])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check(**bad)

    def test_incomplete_copy_is_never_selected(self):
        job = pipeline.Job(self.args, self.root)
        job.args.krt, job.cfg, job.start = "fake", {"smooth": False}, self.pcb
        job.result.update(inputs=job.inputs(), plan_sha256=pipeline.digest(self.cfg))
        dest = job.path("krt")
        shutil.copy(self.pcb, dest)
        job.stages.append(dict(name="krt", accepted=True, exit=0, pcb_sha256=pipeline.digest(dest),
                               drc={"warnings": 0}, metrics=dict(vias=0, outside_mm=1, segments=1)))
        for mode in ("rewrite", "copy"):
            def broken(pcb):
                if mode == "copy":
                    raise OSError("interrupted")
                pcb.with_suffix(".kicad_pro").write_text("wrong rules")
            with patch.object(job, "prepare"), patch.object(job, "step", return_value=dest), \
                    patch.object(pipeline.krt, "unpack"), patch.object(job, "restore", broken):
                with self.assertRaises((ValueError, OSError)):
                    job.run()
            self.assertFalse((self.root / "selected").exists())

    def test_report_escapes_project_text(self):
        job = pipeline.Job(self.args, self.root)
        job.result["error"] = '<script>alert("x")</script>'
        report.save(self.root, job.result, None)
        page = (self.root / "report.html").read_text()
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("処理中止", page)
        self.assertIn("A&amp;B", report.table(["ネット"], [["A&B"]]))


if __name__ == "__main__":
    unittest.main()
