"""Project-local input selection and ERC report checks without calling KiCad."""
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
from kouroute import project
from kouroute.board import Board
from kouroute.sexpr import parse


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "project"
        shutil.copytree(ROOT / "examples/pipeline/hierarchy", self.root)
        self.pcb = self.root / "loop.kicad_pcb"
        self.sch = self.pcb.with_suffix(".kicad_sch")
        self.board = Board(str(self.pcb))

    def test_only_local_references(self):
        (self.root / "local.pretty" / "Unused.kicad_mod").write_text("unrelated")
        (self.root / "other.kicad_sch").write_text("unrelated")
        paths, external = project.assets(self.pcb, self.board)
        self.assertFalse(external)
        self.assertEqual(set(map(str, paths)), {"loop.kicad_sch", "parts/test.kicad_sch",
                         "local.kicad_sym", "sym-lib-table", "fp-lib-table", "local.pretty/Land.kicad_mod"})

    def test_unsupported_references(self):
        text = self.sch.read_text()
        for ref in ["loop.kicad_sch", "../escaped.kicad_sch", "/abs.kicad_sch",
                    "not_there.kicad_sch", "loop.kicad_pro"]:
            self.sch.write_text(text.replace("parts/test.kicad_sch", ref))
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                project.assets(self.pcb, self.board)

    def test_symlink_in_project(self):
        alias = self.root / "alias"
        try:
            alias.symlink_to(self.root / "parts", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symbolic links")
        self.sch.write_text(self.sch.read_text().replace("parts/test.kicad_sch", "alias/test.kicad_sch"))
        with self.assertRaisesRegex(ValueError, "ambiguous project path"):
            project.assets(self.pcb, self.board)

    def test_missing_local_footprint(self):
        (self.root / "local.pretty/Land.kicad_mod").unlink()
        with self.assertRaisesRegex(ValueError, "missing project input"):
            project.assets(self.pcb, self.board)

    def test_local_library_validation(self):
        for name in ("local.pretty/Land.kicad_mod", "local.kicad_sym"):
            path = self.root / name
            original = path.read_bytes()
            path.write_text("(wrong_file)")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "expected"):
                project.assets(self.pcb, self.board)
            path.write_bytes(original)
        table = self.root / "fp-lib-table"
        table.write_text(table.read_text().replace("(uri ", '(uri "other.pretty")(uri '))
        with self.assertRaisesRegex(ValueError, "ambiguous library entry"):
            project.assets(self.pcb, self.board)

    def test_model_and_external_reference(self):
        model = self.root / "land.step"
        model.write_text("test model")
        part = self.board.root.get("footprint")
        part.append(parse('(model "${KIPRJMOD}/land.step")'))
        part.append(parse('(model "${KICAD10_3DMODEL_DIR}/Lib.3dshapes/Land.wrl")'))
        paths, external = project.assets(self.pcb, self.board)
        self.assertIn(Path("land.step"), paths)
        self.assertEqual(external, ["${KICAD10_3DMODEL_DIR}/Lib.3dshapes/Land.wrl"])
        model.unlink()
        with self.assertRaisesRegex(ValueError, "missing project input"):
            project.assets(self.pcb, self.board)

    def test_library_tables(self):
        table = self.root / "fp-lib-table"
        original = table.read_text()
        for value in [original.replace("fp_lib_table", "sym_lib_table"),
                      original.replace("${KIPRJMOD}", "${KICAD10_SYMBOL_DIR}"),
                      original.replace("${KIPRJMOD}", "${KICAD10_FOOTPRINT_DIR}/.."),
                      original.replace('"KiCad"', '"Database"')]:
            table.write_text(value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                project.assets(self.pcb, self.board)

    def test_malformed_schematic(self):
        for data in ["()", "(pcb)", "(kicad_sch)", "(kicad_sch (uuid x)) (kicad_sch)"]:
            self.sch.write_text(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                project.assets(self.pcb, self.board)

    def test_rule_file(self):
        path = self.pcb.with_suffix(".kicad_dru")
        valid = ('(version 1)\n# (comment)\n(rule "#1" (layer outer) (severity error) '
                 '(constraint track_width (min 0.2mm)))\n')
        path.write_text(valid)
        project.validate_rules(self.pcb)
        for bad in ["(version 2)", valid + "(broken)", valid + "(rule ", valid + "(rule x (constraint))",
                    valid + '(rule x (constraint clearance (min 0.2mm)) (unknown true))']:
            path.write_text(bad)
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "loop.kicad_dru"):
                project.validate_rules(self.pcb)

    def report(self):
        doc = parse(self.sch.read_text())
        root = "/" + doc.val("uuid")
        ids = [root] + [root + "/" + sheet.val("uuid") for sheet in doc.all("sheet")]
        return {"source": self.sch.name, "included_severities": ["warning", "error", "exclusion"],
                "sheets": [{"uuid_path": uid, "violations": []} for uid in ids]}

    def check(self, data, status=0):
        def run(command):
            report = Path(command[command.index("-o") + 1])
            report.write_text(json.dumps(data))
            return SimpleNamespace(returncode=status, stderr="error")
        with patch("kouroute.project.drc.run", side_effect=run):
            try:
                return project.erc(SimpleNamespace(cmd=["kicad-cli"]), self.pcb)
            finally:
                (self.root / "erc.json").unlink(missing_ok=True)

    def test_erc_counts(self):
        doc = self.report()
        doc["sheets"][1]["violations"] = [{"severity": "error"}, {"severity": "warning"},
                                            {"severity": "exclusion"}, {"severity": "error", "excluded": True}]
        self.assertEqual(self.check(doc), {"sheets": 2, "errors": 1, "warnings": 1, "exclusions": 2})
        with self.assertRaisesRegex(ValueError, "KiCad ERC failed"):
            self.check(doc, status=5)

    def test_bad_erc_report(self):
        doc = self.report()
        page, child = doc["sheets"]
        for bad in [{}, {"sheets": []}, {"sheets": [{}]}, {"sheets": [page]}, {"sheets": [page, page]},
                    {"sheets": [page, dict(child, violations=[None])]},
                    {"sheets": [page, dict(child, violations=[{"severity": "error", "excluded": "no"}])]},
                    {"included_severities": ["error"]}, {"source": "other.kicad_sch"},
                    {"ignored_checks": [{"key": "pin_not_connected"}]}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.check(dict(doc, **bad) if bad else {})

    def test_repeated_child_requires_two_reports(self):
        text = self.sch.read_text()
        node = parse(text).get("sheet")
        extra = text[node.start:node.end].replace(node.val("uuid"), "5bcbb07e-7e1d-4719-aa23-f8b810189489")
        self.sch.write_text(text[:node.end] + extra + text[node.end:])
        paths, _ = project.assets(self.pcb, self.board)
        self.assertEqual(len([p for p in paths if p.suffix == ".kicad_sch"]), 2)
        doc = self.report()
        self.assertEqual(self.check(doc)["sheets"], 3)
        doc["sheets"].pop()
        with self.assertRaisesRegex(ValueError, "missing ERC sheet"):
            self.check(doc)


if __name__ == "__main__":
    unittest.main()
