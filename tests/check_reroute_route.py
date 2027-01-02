"""Actual selective rerouting, including a DRC error outside routing_errors."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kouroute.board import Board
from kouroute.reroute import retained

def route(source, out, extra=()):
    return subprocess.run([sys.executable, "-m", "kouroute", "route", str(source),
                           "-c", "examples/demo_4layer.json", "-o", str(out),
                           "--no-render", *extra], cwd=ROOT).returncode

def result(out):
    return json.loads(out.with_name(out.stem + "_result.json").read_text())

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    source = folder / "full.kicad_pcb"
    assert route(ROOT / "examples/demo_4layer.kicad_pcb", source) == 0
    old = retained(Board(str(source)), {"ADC0"})
    source_bytes = source.read_bytes()
    settings_bytes = source.with_suffix(".kicad_pro").read_bytes()
    for name, expected in (("clean", 0), ("bad_length", 1)):
        if expected:
            source.with_suffix(".kicad_dru").write_text(
                '(version 1)\n(rule "ADC length" (condition "A.NetName == \'ADC0\'") (constraint length (max 0.1mm)))\n',
                encoding="utf-8")
        out = folder / (name + ".kicad_pcb")
        assert route(source, out, ("--reroute-net", "ADC0")) == expected
        assert old == retained(Board(str(out)), {"ADC0"})
        r = result(out)
        assert r["retained_tracks_and_vias"] == len(old)
        assert r["unconnected"] == r["routing_errors"] == 0
        assert r["other_errors"] == expected, r
        assert r["original_drc"]["other_errors"] == expected, r
        if expected:
            assert r["types"]["length_out_of_range"] == 1, r
        assert source.read_bytes() == source_bytes
        assert source.with_suffix(".kicad_pro").read_bytes() == settings_bytes
        print("ok:", name, "retained", len(old), "other errors", r["other_errors"], "status", expected)
