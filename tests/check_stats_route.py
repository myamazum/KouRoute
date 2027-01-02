"""Check measurements of final boards produced by actual routing (requires KiCad)."""
from pathlib import Path
import subprocess
import sys
import tempfile

from test_stats import check_result

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    for name in ("demo_2layer", "demo_4layer"):
        out = Path(tmp) / (name + "_routed.kicad_pcb")
        subprocess.run([sys.executable, "-m", "kouroute", "route",
                        "examples/" + name + ".kicad_pcb", "-c", "examples/" + name + ".json",
                        "-o", str(out), "--no-render"], cwd=ROOT, check=True)
        check_result(str(out))
