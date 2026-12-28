"""End-to-end selective rerouting with the external router and KiCad."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

from run_pipeline import ROOT, require

sys.path.insert(0, str(ROOT))
from kouroute.board import Board


def run(root, action, cfg, name, expected, *options):
    out = root / name
    cmd = [sys.executable, str(ROOT / "kouroute"), action, str(root / "input/signals.kicad_pcb"),
           "-c", str(root / "input" / cfg), "--out-dir", str(out), *map(str, options)]
    code = subprocess.run(cmd, cwd=ROOT, check=False).returncode
    result = json.loads((out / "result.json").read_text())
    require((out / "report.html").is_file() and "report_error" not in result, "missing report")
    require(result["status"] == expected and code == int(expected in ("blocked", "rejected")),
            f"{name}: unexpected {result['status']} ({code})")
    require((out / "selected").exists() == (expected == "selected"), "unexpected publication")
    return result


def main(root):
    source = root / "input"
    shutil.copytree(ROOT / "examples/pipeline/revision", source)
    initial = {f: f.read_bytes() for f in source.iterdir() if f.is_file()}
    policy = ["--policy", source / "policy.json"]
    run(root, "placement", "placement.json", "geometry", "assessed")
    mask = run(root, "revise", "plan.json", "plan", "planned", *policy, "--plan-only")
    require(mask["editable"] == ["OUT1"] and mask["editable_items"] == 4, "incorrect ranking")
    edited = Board(str(root / "plan/edit/signals.kicad_pcb"))
    require(sum(t.node.flag("locked") for t in edited.tracks) == 3, "existing lock lost")
    tight = json.loads((source / "policy.json").read_text())
    tight["placement"]["edge_gap_mm"] = 3
    (root / "tight.json").write_text(json.dumps(tight))
    fail = run(root, "revise", "plan.json", "tight", "blocked", "--policy", root / "tight.json")
    require(fail["placement"]["violations"] and not fail["stages"], "placement gate ignored")
    result = run(root, "revise", "plan.json", "routes", "selected", *policy, "--compare")
    require(result["selected"] == "01/krt" and result["changed"] == ["OUT1"] and result["fixed"] == 3,
            "unexpected scope")
    require(result["search_complete"] and len(result["stages"]) == 4, "missing trials")
    require(result["stages"][0]["improvement"] > 2.48, "detour not shortened")
    require(not any(s["accepted"] for s in result["stages"] if s["scope"] == ["OUT2"]), "no gain")
    chosen = root / "routes/selected/signals.kicad_pcb"
    checked = run(root, "revise", "plan.json", "check", "checked", *policy, "--check-board", chosen)
    require(checked["reviewed"] == ["OUT1"], "wrong changed nets")
    # Unchanged, originally free tracks can be saved unlocked. An input lock cannot.
    routed = Board(str(chosen))
    unlocked = chosen.read_text()
    for trace in sorted(routed.tracks, key=lambda t: t.node.start, reverse=True):
        if trace.net == "OUT2":
            node = trace.node.get("locked")
            unlocked = unlocked[:node.start] + unlocked[node.end:]
    partial = root / "partial.kicad_pcb"
    partial.write_text(unlocked)
    run(root, "revise", "plan.json", "partial", "checked", *policy, "--check-board", partial)
    lost = root / "lost.kicad_pcb"
    lost.write_text(unlocked.replace("(locked yes)", ""))
    fail = run(root, "revise", "plan.json", "lock", "rejected", *policy, "--check-board", lost)
    require("lock" in fail["error"], "input lock lost")
    tampered = Board(str(chosen))
    tampered.tracks = [t for t in tampered.tracks if t.net != "PWM"]
    tampered.save(str(root / "bad.kicad_pcb"))
    rejected = run(root, "revise", "plan.json", "outside", "rejected", *policy,
                   "--check-board", root / "bad.kicad_pcb")
    require("PWM" in rejected["error"], "missing protected trace undetected")
    require(all(f.read_bytes() == data for f, data in initial.items()), "changed source")
    print("PASS selective rerouting")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
