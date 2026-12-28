"""Verify the placement preview and the selective detour around a GND cutout."""
import json
import subprocess
import sys
from pathlib import Path

from run_pipeline import ROOT, require

sys.path.insert(0, str(ROOT))
from kouroute.board import Board


def run(root, label, expected, *args):
    dest = root / label
    cmd = [sys.executable, str(ROOT / "kouroute"), *map(str, args), "--out-dir", str(dest)]
    code = subprocess.run(cmd, cwd=ROOT, check=False).returncode
    result = json.loads((dest / "result.json").read_text())
    require(code == 0 and result["status"] == expected, f"{label} {code} {result['status']}")
    require((dest / "report.html").is_file() and not result.get("report_error"), "missing report")
    return result


def main(out):
    folder = ROOT / "examples/pipeline"
    ex = folder / "revision"
    d = folder / "partial"
    pcb = d / "gap.kicad_pcb"
    original = pcb.read_bytes()
    move = run(out, "move", "proposed", "relocate", ex / "signals.kicad_pcb", "-c", ex / "relocate.json")
    top = move["proposals"][0]["candidates"][0]
    require(top["after_mm"] == [12.0] and (out / "move" / top["preview"]).is_file(), "bad preview")
    args = ["revise", pcb, "-c", d / "plan.json", "--policy", d / "policy.json", "--partial"]
    edit = run(out, "plan", "planned", *args, "--plan-only")
    require(edit["editable_items"] == 1, "wrong window")
    copy = Board(str(out / "plan/edit/gap.kicad_pcb"))
    require(sum(t.node.flag("locked") for t in copy.tracks) == 4, "same-net stubs not protected")
    result = run(out, "search", "selected", *args)
    require(result["selected"] == "01/partial" and result["fixed"] == 4, "unexpected selection")
    stage = result["stages"][0]
    before = result["baseline"]["metrics"]["reference"][0]["by_net"]["OUT1"]
    after = stage["metrics"]["reference"][0]["by_net"]["OUT1"]
    require(before["void_mm"] > .99 and after["percent"] == 100, "missed cutout")
    require(after["plane"]["components"] == 1 and after["plane"]["limiting"]["slack_mm"] >= -1e-9,
            "reference edge")
    require(not any(stage["drc"].values()) and not stage["violations"], "DRC or comparison")
    run(out, "check", "checked", *args, "--check-board", out / "search/selected/gap.kicad_pcb")
    require(pcb.read_bytes() == original, "input changed")
    print("PASS partial and relocation")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
