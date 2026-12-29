import copy
import itertools
import json
import random
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from examples.pipeline.pareto_demo import FAMILIES, build, generate, variants
from kouroute import flight_audit
from kouroute import loopcheck as lc
from kouroute import pareto as pc
from kouroute.board import Board
from kouroute.pareto_view import render


def setUpModule():
    global boards, runs
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    boards = Path(tmp.name) / "boards"
    runs = Path(tmp.name) / "runs"
    generate(boards)
    # Real board geometry and length, with local synthetic pipeline metadata.
    for family in FAMILIES:
        source = boards / family
        inputs = {
            p.name: pc.digest(p.read_bytes()) for p in (source / "base").iterdir()
        }
        for key in variants(family):
            target = runs / family / key
            shutil.copytree(source / key, target / "review")
            pcb = target / "review/power.kicad_pcb"
            stage = dict(
                name="review",
                accepted=key != "thin",
                violations=["width"] if key == "thin" else [],
                pcb_sha256=pc.digest(pcb.read_bytes()),
                drc=dict(
                    unconnected=0,
                    excluded=0,
                    other_errors=0,
                    routing_errors=int(key == "thin"),
                    warnings=0,
                ),
                metrics=flight_audit.audit(Board(str(pcb)), {})["metrics"],
            )
            report = dict(
                status="checked" if key != "thin" else "rejected",
                operation="review",
                version="test",
                kicad="10",
                board=pcb.name,
                with_schematic=False,
                inputs=inputs,
                plan_sha256=pc.digest((source / "plan.json").read_bytes()),
                stages=[stage],
            )
            (target / "result.json").write_text(json.dumps(report))


def row(k, x, *areas):
    return dict(
        id=k, outside_mm=x, areas_mm2=dict(zip(("a", "b"), areas)), exclusions=[]
    )


class FrontTests(unittest.TestCase):
    def test_dominance(self):
        self.assertTrue(pc.dominates((1, 2), (1, 3)))
        self.assertTrue(pc.dominates((1, 2), (2, 2)))
        self.assertTrue(pc.dominates((1, 2), (2, 3)))
        self.assertFalse(pc.dominates((1, 3), (1, 3)))
        self.assertFalse(pc.dominates((1, 3), (2, 2)))
        with self.assertRaises(ValueError):
            pc.dominates((1, 3), (1,))

    def test_duplicate_vectors_and_order(self):
        data = [row("a", 1, 3), row("b", 1, 3), row("c", 1, 4), row("d", 2, 2)]
        for ss in itertools.permutations(data):
            self.assertEqual(
                pc.front(ss, ["a"]),
                {
                    "front": ["a", "b", "d"],
                    "objectives": ["outside_mm", "area_mm2:a"],
                    "dominated_by": {"a": [], "b": [], "d": [], "c": ["a", "b"]},
                },
            )

    def test_round_length_only(self):
        rows = [row("first", 1, 1.0000000001), row("second", 1.0000001, 1)]
        self.assertEqual(pc.front(rows, ["a"])["front"], ["second"])
        rows[1]["outside_mm"] = 1.0000009
        self.assertEqual(pc.front(rows, ["a"])["front"], ["first", "second"])

    def test_multiple_objectives(self):
        data = [row("a", 1, 4, 2), row("b", 2, 2, 5), row("c", 2, 3, 3)]
        self.assertEqual(set(pc.front(data, ["a", "b"])["front"]), {"a", "b", "c"})
        self.assertEqual(pc.front(data, ["b"])["front"], ["a"])
        self.assertEqual(pc.front(data, ["a"])["front"], ["a", "b"])

    def test_invalid_numbers(self):
        for x in (float("nan"), float("inf"), -1, True, None):
            with self.assertRaises(ValueError):
                pc.front([row("a", 1, x)], ["a"])
        with self.assertRaises(ValueError):
            pc.read('{"a":1,"a":2}')

    def test_json_overflow(self):
        with self.assertRaises(ValueError):
            pc.read('{"outside_mm":1e999}')

    def test_random_integer_oracle(self):
        rng = random.Random(141)
        for _ in range(100):
            points = [tuple(rng.randrange(7) for _ in range(2)) for _ in range(25)]
            result = pc.front([row(str(i), *p) for i, p in enumerate(points)], ["a"])
            # A separate sweep over length budgets, retaining all ties for least area.
            truth = set()
            for x in set(v[0] for v in points):
                a = min(y for u, y in points if u <= x)
                l = min(u for u, y in points if y <= a)
                truth.update(str(i) for i, q in enumerate(points) if q == (l, a))
            self.assertEqual(set(result["front"]), truth)


class ResultsTests(unittest.TestCase):
    def setUp(self):
        self.spec = (boards / "buck/loop.json").read_bytes()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "work"
        shutil.copytree(runs / "buck/straight", self.path)
        self.doc = pc.read((self.path / "result.json").read_bytes())

    def compare(self):
        (self.path / "result.json").write_text(json.dumps(self.doc))
        return pc.compare(self.spec, [("temp", self.path)])

    def test_measured_fronts(self):
        for f, (w, h, d, *_) in FAMILIES.items():
            labels = variants(f)
            a = pc.compare(
                (boards / f / "loop.json").read_bytes(),
                [(tag, (runs / f / tag)) for tag in labels],
            )
            self.assertEqual(
                a["joint"]["front"], [k + "/review" for k in labels[: d + 1]]
            )
            self.assertEqual(
                a["joint"]["dominated_by"]["outward/review"], a["joint"]["front"]
            )
            by = {r["id"].split("/")[0]: r for r in a["rows"]}
            for i, k in enumerate(labels[: d + 1]):
                self.assertEqual(by[k]["areas_mm2"][f], w * h - i * (w - 4 - i))
                self.assertAlmostEqual(
                    by[k]["outside_mm"] - by["straight"]["outside_mm"],
                    2 * i * (2**0.5 - 1),
                )
            self.assertEqual(by["outward"]["areas_mm2"][f], w * h + d * (w - 4 - d))
            self.assertAlmostEqual(
                by["inward"]["outside_mm"], by["outward"]["outside_mm"]
            )

    def test_excluded(self):
        data = pc.compare(
            self.spec, [(k, (runs / "buck" / k)) for k in ("thin", "parallel")]
        )
        self.assertEqual(data["joint"]["front"], [])
        self.assertEqual(data["rows"][0]["exclusions"], ["unresolved"])
        self.assertIsNone(data["rows"][0]["areas_mm2"]["buck"])
        self.assertEqual(data["rows"][1]["exclusions"], ["rejected"])
        self.assertEqual(data["rows"][1]["areas_mm2"]["buck"], 120)
        self.assertIn("比較できる候補がありません", render([data]))

    def test_tampered_board(self):
        with (self.path / "review/power.kicad_pcb").open("ab") as out:
            out.write(b" ")
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.compare()

    def test_mixed_board_plan_version(self):
        for key in ("version", "inputs", "plan_sha256", "with_schematic"):
            doc = self.doc.copy()
            doc[key] = {
                "version": "x",
                "inputs": dict(doc["inputs"], extra="a" * 64),
                "plan_sha256": "b" * 64,
                "with_schematic": True,
            }[key]
            (self.path / "result.json").write_text(json.dumps(doc))
            with self.assertRaisesRegex(ValueError, "different base"):
                pc.compare(self.spec, [("a", (runs / "buck/inward")), ("b", self.path)])

    def test_drc_gate(self):
        for k in (
            "unconnected",
            "excluded",
            "parity",
            "other_errors",
            "routing_errors",
        ):
            stage = self.doc["stages"][0]
            old = stage["drc"].copy()
            stage["drc"][k] = 1
            self.assertEqual(self.compare()["joint"]["front"], [])
            stage["drc"] = old
        stage["drc"]["warnings"] = 1
        self.assertEqual(self.compare()["joint"]["front"], ["temp/review"])

    def test_limit(self):
        s = json.loads(self.spec)
        for v, eligible in [(120, True), (119, False)]:
            s["loops"][0]["max_area_mm2"] = v
            self.spec = json.dumps(s).encode()
            self.assertEqual(bool(self.compare()["joint"]["front"]), eligible)

    def test_empty_stages_and_duplicate_labels(self):
        with self.assertRaises(ValueError):
            pc.compare(self.spec, [("t", self.path)] * 2)
        self.doc["stages"] = []
        with self.assertRaises(ValueError):
            self.compare()

    def test_ordinary_pipeline_stage_layout(self):
        # Synthetic stage metadata only. No router is invoked here.
        self.doc.update(operation="compare", status="accepted", selected="krt")
        a = self.doc["stages"][0]
        stages = [dict(a, name=k) for k in ("krt", "krt_smooth", "pfr")]
        for stage in stages:
            shutil.copytree(self.path / "review", self.path / stage["name"])
        stages.append(
            dict(name="krt_rails", accepted=False, violations=["test rejection"])
        )
        self.doc["stages"] = stages
        r = self.compare()
        self.assertEqual(r["joint"]["front"], ["temp/krt", "temp/krt_smooth"])
        self.assertIn("comparison_only", r["rows"][-1]["exclusions"])
        self.assertEqual(
            [x["id"] for x in r["rows"] if x["was_selected"]], ["temp/krt"]
        )

    def test_no_overwrite_and_escape(self):
        s = json.loads(self.spec)
        s["loops"][0]["id"] = "<script>bad()</script>"
        self.spec = json.dumps(s).encode()
        data = self.compare()
        dest = self.path / "reports"
        pc.save(data, dest)
        self.assertNotIn("<script>bad()", (dest / "pareto.html").read_text())
        with self.assertRaises(FileExistsError):
            pc.save(data, dest)
        self.assertEqual(
            json.loads(json.dumps(data)), pc.read((dest / "pareto.json").read_bytes())
        )

    def test_cli_codes(self):
        import subprocess
        import sys

        for case, code in [
            ("straight", 0),
            ("parallel", 1),
            ("thin", 1),
            ("missing", 2),
        ]:
            p = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "kouroute",
                    "pareto",
                    "--loops",
                    boards / "buck/loop.json",
                    "--out-dir",
                    self.path / case,
                    "run=" + str(runs / "buck" / case),
                ],
                cwd=ROOT,
                capture_output=True,
            )
            self.assertEqual(p.returncode, code, p.stderr)

    def test_malformed_spec(self):
        for value in (False, "0", 0, -1, None):
            spec = json.loads(self.spec)
            spec["loops"][0]["max_area_mm2"] = value
            with self.assertRaises(ValueError):
                pc.compare(json.dumps(spec).encode(), [("a", self.path)])

    def test_audit_reads_start(self):
        self.doc.update(operation="audit")
        self.doc["stages"][0]["name"] = "audit"
        (self.path / "review").rename(self.path / "start")
        self.assertEqual(self.compare()["joint"]["front"], ["temp/audit"])

    def test_extra_board_data(self):
        with self.assertRaises(ValueError):
            lc.check(
                (self.path / "review/power.kicad_pcb").read_bytes() + b"(other)",
                self.spec,
            )


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.pcb = build("buck", "straight")
        self.cfg = json.loads((boards / "buck/loop.json").read_text())
        self.spec = self.cfg["loops"][0]

    def run_check(self):
        return lc.check(self.pcb.encode(), json.dumps(self.cfg).encode())

    def result(self, code=0):
        c, res = self.run_check()
        self.assertEqual(c, code, res)
        t = res["loops"][0]
        if c == 2:
            self.assertIsNone(t["area_mm2"])
        return t

    def add(self, s):
        self.pcb = self.pcb.rstrip()[:-1] + s + ")"

    def test_rectangle_and_branch(self):
        t = self.result()
        self.assertEqual(
            (t["area_mm2"], t["perimeter_mm"], t["trace_mm"]), (120, 52, 42)
        )
        self.assertEqual(t["legs"][1]["unused_segments"], 1)

    def test_limit_equality(self):
        self.spec["max_area_mm2"] = 120
        self.assertEqual(self.result()["status"], "within")
        self.spec["max_area_mm2"] = 119.999
        self.assertEqual(self.result(1)["status"], "exceeds")

    def test_no_hidden_default(self):
        self.spec["max_area_mm2"] = False
        self.result(2)

    def test_mixed_batch(self):
        other = copy.deepcopy(self.spec)
        other["id"] = "other"
        other["legs"][0]["start"] = "C1.11"
        self.cfg["loops"].append(other)
        c, res = self.run_check()
        self.assertEqual(c, 2)
        self.assertEqual(
            [t["status"] for t in res["loops"]], ["measured", "unresolved"]
        )

    def test_reverse_loop(self):
        legs = self.spec["legs"]
        legs.reverse()
        for leg in legs:
            leg["start"], leg["end"] = leg["end"], leg["start"]
        self.assertEqual(self.result()["area_mm2"], 120)

    def test_pad_rotation(self):
        self.pcb = self.pcb.replace("(at 100 80)", "(at 100 80 90)").replace(
            "(at 0 6)", "(at -6 0 90)"
        )
        self.assertEqual(self.result()["area_mm2"], 120)

    def test_routing_order(self):
        lines = self.pcb.splitlines()

        def reverse(line):
            return re.sub(
                r"\(start ([^)]*)\) \(end ([^)]*)\)", r"(start \2) (end \1)", line
            )

        edges = [reverse(line) for line in lines if line.startswith("(segment ")]
        self.assertEqual(len(edges), 5)
        self.pcb = "\n".join(
            [line for line in lines[:-1] if not line.startswith("(segment ")]
            + edges[::-1]
            + [")"]
        )
        self.assertEqual(self.result()["area_mm2"], 120)

    def test_unknown_net(self):
        self.spec["legs"][1]["net"] = "sw"
        self.result(2)

    def test_wrong_pad(self):
        self.spec["legs"][1]["start"] = "Q1.1"
        self.result(2)

    def test_incorrect_order(self):
        self.spec["legs"].reverse()
        self.assertIn("component", self.result(2)["reason"])

    def test_duplicate_pad(self):
        self.pcb = self.pcb.replace('(pad "2"', '(pad "1"')
        self.result(2)

    def test_no_trace(self):
        self.pcb = build("buck", "base")
        self.assertIn("no trace", self.result(2)["reason"])

    def test_remote_fragment(self):
        self.add(
            '(segment (start 101 92) (end 118 92) (width 0.6) (layer "F.Cu") (net "PGND"))'
        )
        self.assertIn("disconnected", self.result(2)["reason"])

    def test_cycle(self):
        for a, b in (("120 86", "118 90"), ("118 90", "102 90"), ("102 90", "100 86")):
            self.add(
                f'(segment (start {a}) (end {b}) (width 0.6) (layer "F.Cu") (net "PGND"))'
            )
        self.assertIn("cycle", self.result(2)["reason"])

    def test_unmodelled_copper(self):
        for k in ("zone", "arc", "via", "gr_line"):
            with self.subTest(kind=k):
                self.pcb = build("buck", "straight")
                self.add(f'({k} (net "PGND"))')
                self.assertIn("unsupported", self.result(2)["reason"])

    def test_off_layer(self):
        self.pcb = self.pcb.replace(
            '(layer "F.Cu") (net "PGND")', '(layer "B.Cu") (net "PGND")'
        )
        self.result(2)

    def test_unmodelled_contact(self):
        self.add(
            '(segment (start 110 86) (end 110 90) (width 0.6) (layer "F.Cu") (net "PGND"))'
        )
        self.assertIn("contact", self.result(2)["reason"])

    def test_translation_and_reflection(self):
        for i in range(1, 11):
            p = [(0, 0), (4, 0), (3, 2), (0, 2), (0, 0)]
            self.assertEqual(
                lc.measure([(123.25 - i * x, y * i - 65.25) for x, y in p]), 7 * i * i
            )

    def test_reject_crossing_degenerate_open(self):
        for xy in (
            [(0, 0), (4, 3), (0, 4), (2, 0), (0, 0)],
            [(0, 0), (1, 0), (2, 0), (0, 0)],
            [(0, 0), (4, 0), (1, 3), (1, 1)],
        ):
            with self.assertRaises(ValueError):
                lc.measure(xy)

    def test_duplicate_config_key(self):
        with self.assertRaises(ValueError):
            lc.check(self.pcb.encode(), b'{"loops":[],"loops":[]}')


if __name__ == "__main__":
    unittest.main()
