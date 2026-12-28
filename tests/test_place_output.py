"""Publication and copper-removal checks for the stock placer."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from test_place import SMALL

from kouroute import cli
from kouroute.board import Board

TRACE = '(segment (start 4 5) (end 4 9) (width 0.2) (layer "F.Cu") (net "A") (uuid "T1"))'
VIA = '(via (at 4 9) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "A") (uuid "V1"))'


class PlaceOutputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "input.kicad_pcb"
        self.out = self.root / "input_placed.kicad_pcb"
        self.work = self.root / "input_placed_kouroute"
        self.src.with_suffix(".kicad_pro").write_text("{}")
        self.src.with_suffix(".kicad_dru").write_text("(version 1)")
        self.board(TRACE + VIA)
        self.args = ["place", str(self.src), "--drop-tracks", "--seeds", "1", "--moves", "500"]

    def board(self, copper):
        self.src.write_text(SMALL % ("20260206", "(at 5 5)", "(at 9 5)", copper))

    def test_drop_only_in_new_copy(self):
        files = {p: p.read_bytes() for p in self.root.iterdir()}
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            self.assertEqual(cli.main(self.args + ["--no-render"]), 0)
        self.assertEqual(files, {p: p.read_bytes() for p in files})
        self.assertFalse(Board(str(self.out)).tracks)
        for ext in (".kicad_pro", ".kicad_dru"):
            self.assertEqual(self.out.with_suffix(ext).read_bytes(), files[self.src.with_suffix(ext)])
        self.assertNotIn(".svg", text.getvalue())
        self.assertFalse(self.out.with_suffix(".svg").exists())
        result = json.loads((self.root / "input_placed_result.json").read_text())
        self.assertEqual(result["dropped_tracks_and_vias"], 2)

    def test_protected_copper(self):
        for copper in (TRACE[:-1] + " (locked yes))", VIA[:-1] + " locked)",
                       TRACE + "(group (members T1))", "(generated (members T1))"):
            self.board(copper)
            before = self.src.read_bytes()
            with self.assertRaisesRegex(SystemExit, "cannot discard"):
                cli.main(self.args)
            self.assertEqual(before, self.src.read_bytes())
            self.assertFalse(self.work.exists())
            self.assertFalse(self.out.exists())

    def test_existing_outputs_and_work(self):
        for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_prl", ".svg", "_result.json"):
            path = self.root / ("input_placed" + ext)
            path.write_bytes(b"preserve")
            with self.assertRaisesRegex(SystemExit, "new output"):
                cli.main(self.args)
            self.assertEqual(path.read_bytes(), b"preserve")
            path.unlink()
        self.work.mkdir()
        with self.assertRaisesRegex(SystemExit, "work directory"):
            cli.main(self.args)
        self.assertFalse(list(self.work.iterdir()))

    def test_failed_preview_does_not_publish(self):
        with patch("kouroute.place.render_placement", side_effect=OSError("preview failed")), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit, "preview failed"):
            cli.main(self.args)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.out.with_suffix(".kicad_pro").exists())
        self.assertFalse((self.root / "input_placed_result.json").exists())


if __name__ == "__main__":
    unittest.main()
