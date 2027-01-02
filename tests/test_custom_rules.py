"""Check structural rule errors without invoking an external tool."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kouroute import cli, custom_rules
from kouroute.board import BoardError


class RulesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = Path(tmp.name) / "example.kicad_pcb"
        self.rules = self.board.with_suffix(".kicad_dru")

    def check(self, source):
        self.rules.write_text(source, encoding="utf-8")
        custom_rules.validate(self.board)

    def test_no_file_and_empty_rules(self):
        custom_rules.validate(self.board)
        self.check("(version 1)")

    def test_valid_multiple_rules(self):
        self.check("""\ufeff# header
(version 1) # comment
(rule "V#BUS"
  (condition "A.NetName == 'V#BUS'")
  (constraint track_width (min 0.3mm) (max 1mm))
  (constraint clearance (min 0.2mm))
  (severity error))
(rule "second"
  (layer outer)
  (constraint disallow via track))
""")

    def test_invalid_structure(self):
        for text in (
            "", "(version 2)", "(version 1) (version 1)", "(version 1)) (rule x (constraint y))",
            "(version 1) (rule x)", "(version 1) (rule x (condition y))",
            '(version 1) (rule "x (constraint y))', "(version 1) (rule x (constraint))",
            "(version 1) (rule x (constraint (min 1)))", "(version 1) (rule x (constraint y) (other z))",
            "(version 1) (rule x (constraint y)) stray", '(version 1) (rule "" (constraint y))',
            "(version 1) (rule x (constraint y)", "(version 1) (rule x (constraint y)) (",
        ):
            with self.subTest(text=text), self.assertRaises(BoardError):
                self.check(text)

    def test_structure_only(self):
        # A structural check is not a second KiCad rule evaluator.
        self.assertFalse(custom_rules.validate(self.board))
        for text in ('(version 1) (rule "x" (constraint not_a_real_constraint (min 1mm)))',
                     '(version 1) (rule "x" (condition "A.NoSuchMember == 0") (constraint track_width (min 1mm)))'):
            self.rules.write_text(text)
            self.assertTrue(custom_rules.validate(self.board))
            with patch.object(cli, "cmd_route", return_value=0), contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(["route", str(self.board)]), 0)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("structure checked only", err.getvalue())
        self.rules.write_bytes(b"\xff")
        with self.assertRaisesRegex(BoardError, "UTF-8"):
            custom_rules.validate(self.board)

    def test_cli_early_failure(self):
        self.rules.write_text("(version 1) (rule x)")
        with patch.object(cli, "KiCad", side_effect=AssertionError("unexpected KiCad invocation")), \
                patch.object(cli, "cmd_route", side_effect=AssertionError("unexpected routing")):
            for cmd in ("route", "place", "drc"):
                with self.subTest(cmd=cmd), self.assertRaises(SystemExit) as error:
                    cli.main([cmd, str(self.board)])
                self.assertIn("malformed", str(error.exception))


if __name__ == "__main__":
    unittest.main()
