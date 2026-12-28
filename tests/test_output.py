"""The CLI must not replace a user's PCB, project or previous inspection outputs."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute import cli, output
from kouroute.sexpr import parse


class OutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "start.kicad_pcb"
        self.pro = self.src.with_suffix(".kicad_pro")
        for target in (self.src, self.pro):
            shutil.copyfile(ROOT / "examples" / ("demo_2layer" + target.suffix), target)
        self.out = self.root / "trial.kicad_pcb"

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}

    def rejected(self, *args):
        before = self.snapshot()
        with patch.object(cli, "KiCad") as kicad, self.assertRaises(SystemExit) as e:
            cli.main(list(map(str, args)))
        self.assertRegex(str(e.exception), "output|work directory")
        kicad.assert_not_called()
        self.assertEqual(before, self.snapshot())

    def test_existing_outputs(self):
        for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_prl", "_result.json", "_drc.json", ".svg"):
            path = self.root / ("trial" + ext)
            path.write_bytes(b"preserve")
            for mode in ([], ["--keep-tracks"], ["--reroute-net", "RX"]):
                self.rejected("route", self.src, "-o", self.out, *mode)
            path.unlink()
        self.assertFalse((self.root / "trial_kouroute").exists())

    def test_work_directory(self):
        # If --work points at the project, the first intermediate is the input PCB itself.
        for folder in (self.root, self.out, self.out.with_suffix(".kicad_pro"), self.out / "work"):
            self.rejected("route", self.src, "-o", self.out, "--work", folder)
        self.assertFalse(self.out.exists())

    def test_links(self):
        try:
            (self.root / "alias").symlink_to(self.root, target_is_directory=True)
            self.out.symlink_to(self.src)
        except OSError as e:
            self.skipTest(str(e))
        self.rejected("route", self.src, "-o", self.out)
        self.out.unlink()
        self.out.symlink_to(self.root / "missing")
        self.rejected("route", self.src, "-o", self.out)
        self.assertFalse((self.root / "missing").exists())
        self.rejected("route", self.src, "-o", self.root / "work" / self.out.name,
                      "--work", self.root / "alias" / "work")

    def test_input_as_output(self):
        self.rejected("route", self.src, "-o", self.src)
        self.rejected("render", self.src, self.src)
        self.rejected("drc", self.src, "-o", self.pro)

    def test_drc_on_temporary_copy(self):
        self.src.with_suffix(".kicad_dru").write_text("(version 1)")
        self.src.with_suffix(".kicad_prl").write_bytes(b"settings")
        before = self.snapshot()

        def check(board, report):
            board = Path(board)
            self.assertNotEqual(board.parent, self.root)
            self.assertEqual(board.name, self.src.name)
            for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
                path = board.with_suffix(ext)
                self.assertEqual(path.read_bytes(), before[path.name])
                path.write_bytes(b"changed by KiCad")
            board.with_suffix(".kicad_prl").write_bytes(b"changed")
            Path(report).write_text("{}")
            return []

        with patch.object(cli, "KiCad") as tool, contextlib.redirect_stdout(io.StringIO()) as stdout:
            tool.return_value.check.side_effect = check
            self.assertEqual(cli.main(["drc", str(self.src)]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["unconnected"], 0)
        self.assertEqual(self.snapshot(), {**before, "start_drc.json": b"{}"})
        self.rejected("drc", self.src)

    def test_local_footprint_uri(self):
        table = self.root / "fp-lib-table"
        table.write_text('(fp_lib_table (lib (uri "${KIPRJMOD}/local.pretty")) '
                         '(lib (uri "${KICAD10_FOOTPRINT_DIR}/shared.pretty")))')
        with tempfile.TemporaryDirectory() as tmp:
            output.stage_libraries(self.root, Path(tmp))
            libs = parse((Path(tmp) / table.name).read_text()).all("lib")
            self.assertEqual(libs[0].val("uri"), (self.root / "local.pretty").as_posix())
            self.assertEqual(libs[1].val("uri"), "${KICAD10_FOOTPRINT_DIR}/shared.pretty")

    def test_render_requires_new_svg(self):
        svg = self.root / "result.svg"
        self.assertEqual(cli.main(["render", str(self.src), str(svg)]), 0)
        self.assertTrue(svg.read_text().startswith("<svg"))
        self.rejected("render", self.src, svg)

    def test_collision_during_publish(self):
        before = self.snapshot()
        with self.assertRaises(FileExistsError):
            output.publish([(self.src, self.out), (self.src, self.pro)])
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
