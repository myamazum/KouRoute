"""Exact selection, obstacles and retained copper, without KiCad."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kouroute import clean, cli, config, reroute
from kouroute.board import Board
from kouroute.export_grid import export

A, B = "/left/D[0]", "/right/D[0]"
PCB = """(kicad_pcb (version 20260206)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (gr_rect (start 0 0) (end 15 10) (layer "Edge.Cuts"))
  (footprint "P" (layer "F.Cu") (at 0 0)
    (pad "1" smd rect (at 2 2) (size 1 1) (layers "F.Cu") (net "/left/D[0]"))
    (pad "2" smd rect (at 12 2) (size 1 1) (layers "F.Cu") (net "/left/D[0]"))
    (pad "3" smd rect (at 2 7) (size 1 1) (layers "F.Cu") (net "/right/D[0]"))
    (pad "4" smd rect (at 12 7) (size 1 1) (layers "F.Cu") (net "/right/D[0]")))
  (segment (start 2 2) (end 3 2) (width 0.2) (layer "F.Cu") (net "/left/D[0]") (uuid a) locked)
  (segment (start 3 2) (end 12 2) (width 0.2) (layer "F.Cu") (net "/left/D[0]") (uuid b))
  (arc (start 4 2) (mid 5 3) (end 6 2) (width 0.2) (layer "F.Cu") (net "/left/D[0]") (uuid c) (locked yes))
  (via (at 6 2) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/left/D[0]") (uuid d) (locked))
  (via (at 7 2) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/left/D[0]") (uuid e) (locked no))
  (segment (start 2 7) (end 3 7) (width 0.2) (layer "F.Cu") (net "/right/D[0]") (uuid f))
  %s)
"""


class TestSelection(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "input.kicad_pcb"
        self.cfg = config.load(None)

    def board(self, text=PCB % ""):
        self.path.write_text(text)
        return Board(str(self.path))

    def test_exact_name_and_retry(self):
        b = self.board()
        keep = reroute.prepare(b, {A}, self.cfg)
        self.assertEqual(set(keep), {"a", "c", "d", "f"})
        for retry in (False, True):
            info = export(b, self.path.parent, self.cfg, retry, only={A})
            self.assertEqual([v["name"] for v in info["nets"].values()], [A])
            clean.ripup(b, [(3, 2)], 20, [], set(keep))
            clean.strip(b, [{"type": "clearance", "items": [{"uuid": u} for u in keep]}], set(keep))
            reroute.verify(b, {A}, keep)
        out = self.path.with_name("out.kicad_pcb")
        b.save(str(out))
        reroute.verify(Board(str(out)), {A}, keep)
        self.assertEqual(self.path.read_text(), PCB % "")

    def test_multiple_nets(self):
        self.assertEqual(set(reroute.prepare(self.board(), {A, B}, self.cfg)), {"a", "c", "d"})

    def test_refuse_before_removal(self):
        for extra, changes, name in [
            ("", {}, "D[0]"), ("", {}, "*"), ("", {}, "unknown"),
            ("", {"skip_nets": ["/right/*"]}, B), ("", {"planes": {B: "B.Cu"}}, B),
            ("", {"pours": [{"net": B}]}, B), ("", {"planes": {"GND": "B.Cu"}}, B),
            ("(group (members f))", {}, B), ("(generated (members f))", {}, B),
        ]:
            b = self.board(PCB % extra)
            with self.assertRaises(ValueError):
                reroute.prepare(b, {A, name}, dict(self.cfg, **changes))
            self.assertEqual(b.tracks, b.original)

    def test_pairs_and_match_preserved(self):
        for first, second in (("USB_D+", "USB_D-"), ("CSI_P0", "CSI_N0"), ("USB_DP", "USB_DM")):
            b = self.board((PCB % "").replace(A, first).replace(B, second))
            for selected in ({first}, {second}, {first, second}):
                with self.assertRaisesRegex(ValueError, "differential pair"):
                    reroute.prepare(b, selected, self.cfg)
                self.assertEqual(b.tracks, b.original)
        for key in ("pairs", "match"):
            b = self.board()
            with self.assertRaisesRegex(ValueError, "pairs or match"):
                reroute.prepare(b, {A}, dict(self.cfg, **{key: [{"nets": [A, B]}]}))
            self.assertEqual(b.tracks, b.original)

    def test_other_errors_fail_selected_mode(self):
        import json
        self.board()
        out = self.path.with_name("output.kicad_pcb")
        work = self.path.with_name("work")

        def check(board, report, save=False):
            Path(report).write_text("{}")
            if Path(board).name == out.name:
                return [{"type": "length_out_of_range", "error": True, "items": []}]
            return []

        with patch.object(cli, "KiCad", return_value=SimpleNamespace(version="test", check=check)), \
                patch("kouroute.export_grid.export", return_value={"nets": []}), \
                contextlib.redirect_stdout(io.StringIO()):
            result = cli.main(["route", str(self.path), "--reroute-net", A, "-o", str(out),
                               "--work", str(work), "--no-render"])
        self.assertEqual(result, 1)
        self.assertTrue(out.is_file())  # available for diagnosis
        summary = json.loads(out.with_name("output_result.json").read_text())
        self.assertEqual(summary["original_drc"]["other_errors"], 0)
        self.assertEqual(summary["other_errors"], 1)
        self.assertEqual(summary["routing_errors"], 0)
        self.assertEqual(self.path.read_text(), PCB % "")

    def test_lock_and_identity(self):
        for new in ("(uuid b) (locked yes)", "(uuid a)", ""):
            with self.assertRaises(ValueError):
                reroute.prepare(self.board((PCB % "").replace("(uuid b)", new)), {A}, self.cfg)

    def test_detect_changes(self):
        keep = reroute.prepare(self.board(), {A}, self.cfg)
        for old, new in [("mid 5 3", "mid 5 4"), ("drill 0.3", "drill 0.4"), ("locked yes", "locked no"),
                         ("width 0.2", "width 0.25"), ("uuid f", "uuid g"), ("end 3 7", "end 4 7"),
                         ('layers "F.Cu" "B.Cu"', 'layers "F.Cu" "In1.Cu"'), (A, B)]:
            with self.assertRaises(ValueError):
                reroute.verify(self.board((PCB % "").replace(old, new)), {A}, keep)
        with self.assertRaises(ValueError):
            reroute.verify(self.board(PCB % '(via (at 6 6) (size 0.6) (drill 0.3) (uuid g))'), {A}, keep)

    def test_no_output_on_failed_retention(self):
        self.board()
        out = self.path.with_name("output.kicad_pcb")
        work = self.path.with_name("work")
        def check(board, report, save=False):
            Path(report).write_text("{}")
            return []
        with patch.object(cli, "KiCad", return_value=SimpleNamespace(version="test", check=check)), \
                patch("kouroute.export_grid.export", return_value={"nets": []}), \
                patch.object(reroute, "verify", side_effect=[None, reroute.RerouteError("retained copper changed")]):
            with self.assertRaises(SystemExit) as exc:
                cli.main(["route", str(self.path), "--reroute-net", A, "-o", str(out),
                          "--work", str(work), "--no-render"])
        self.assertIn("retained copper changed", str(exc.exception))
        self.assertFalse(list(self.path.parent.glob("output*")))
        self.assertTrue((work / "start.kicad_pcb").is_file())
        self.assertEqual(self.path.read_text(), PCB % "")

    def test_output_conflicts_and_rollback(self):
        from kouroute import output
        self.board()
        out = self.path.with_name("output.kicad_pcb")
        work = self.path.with_name("work")
        with self.assertRaisesRegex(Exception, "separate"):
            output.route_paths(self.path, out, out)
        sidecar = out.with_suffix(".kicad_prl")
        sidecar.write_text("existing")
        with self.assertRaisesRegex(Exception, "already exists"):
            output.route_paths(self.path, out, work)
        self.assertEqual(sidecar.read_text(), "existing")
        with self.assertRaises(FileExistsError):
            output.publish([(self.path, out), (self.path, sidecar)])
        self.assertFalse(out.exists())
        self.assertEqual(sidecar.read_text(), "existing")

    def test_mutually_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            cli.main(["route", "b", "--reroute-net", A, "--keep-tracks"])
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
