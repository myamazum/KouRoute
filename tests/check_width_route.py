"""Optional integration test: routing succeeds but a requested width can fail."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    settings = json.loads((ROOT / "examples/demo_4layer.json").read_text())
    for name, required, expected in (("pass", .1, 0), ("fail", 1.0, 1)):
        cfg = directory / (name + ".json")
        cfg.write_text(json.dumps(dict(settings, min_widths_mm={"PWM2": required})))
        out = directory / (name + ".kicad_pcb")
        run = subprocess.run([sys.executable, "-m", "kouroute", "route",
                              "examples/demo_4layer.kicad_pcb", "-c", str(cfg),
                              "-o", str(out), "--no-render"], cwd=ROOT)
        assert run.returncode == expected
        result = json.loads((directory / (name + "_result.json")).read_text())
        assert result["unconnected"] == result["routing_errors"] == 0
        check = result["width_checks"]["PWM2"]
        assert check["required_mm"] == required and check["actual_mm"] == .15
        assert check["passed"] == result["width_checks_passed"] == (expected == 0)
print("ok: both width decisions on DRC-clean boards")
