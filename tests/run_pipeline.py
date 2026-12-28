"""Local integration tests. No network, KiCad GUI or hardware needed."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(source, cfg, out, args, expected=0):
    command = [sys.executable, str(ROOT / "kouroute"), "pipeline", str(source), "-c", str(cfg),
               "--out-dir", str(out), *map(str, args)]
    status = subprocess.run(command, cwd=ROOT, check=False).returncode
    report = json.loads((out / "result.json").read_text())
    require((out / "report.html").is_file() and "report_error" not in report, "missing HTML report")
    require(status == expected, f"{out}: exit {status}, expected {expected}")
    if expected:
        require(not (out / "selected").exists(), "rejected candidate published")
    return report


def test_case(name, directory):
    src = ROOT / "examples"
    source = (src / "pipeline" if name == "drone_sensor" else src) / (name + ".kicad_pcb")
    cfg = src / "pipeline" / (name + ".json")
    original = {p: p.read_bytes() for p in (source, source.with_suffix(".kicad_pro"), cfg)}
    work = directory / name
    report = run(source, cfg, work, ["--compare"])
    require(report["status"] == "accepted", "no accepted KRT route")
    result = work / "selected" / source.name
    stages = {s["name"]: s for s in report["stages"]}
    selected = stages[report["selected"]]
    require(selected["accepted"] and report["selected"].startswith("krt"), "selection failed")
    require(stages["pfr"]["accepted"], "PFR comparison failed")
    smooth = stages["pfr_smooth"]
    if name == "drone_sensor":
        # Two equal-length straightening choices have been observed. Only one
        # preserves the SENS1 reference-plane margin. Reject the other one.
        margin = smooth["metrics"]["reference"][0]["by_net"]["SENS1"]["plane"]["min_margin_mm"]
        if abs(margin - 0.206606702) < 1e-8:
            require(not smooth["accepted"] and smooth["violations"] == [
                "SENS1: plane margin 0.2066067 mm < 0.3 mm at trace width 0.2 mm"],
                "expected rejection of alternative SENS1 diagonal")
            require(not any(smooth["drc"].values()), "unexpected PFR smooth DRC findings")
        else:
            require(margin >= 0.3 and smooth["accepted"], "SENS1 straightening failed")
    else:
        require(smooth["accepted"], "PFR straightening failed")
    require(not any(selected["drc"][key] for key in
                    ("unconnected", "routing_errors", "other_errors", "warnings", "excluded")), "DRC")
    require(hashlib.sha256(result.read_bytes()).hexdigest() == selected["pcb_sha256"], "candidate altered")
    require(result.with_suffix(".kicad_pro").read_bytes() == original[source.with_suffix(".kicad_pro")],
            "rules changed")
    checked = run(source, cfg, directory / (name + "_review"), ["--check-board", result])
    require(checked["status"] == "checked", "independent reload failed")
    if name == "drone_sensor":
        audited = run(result, cfg, directory / "as_built", ["--audit-only"])
        require(audited["status"] == "checked" and audited["stages"][0]["name"] == "audit"
                and "krt" not in audited and not (directory / "as_built/selected").exists(), "audit-only rerouted")
        require(hashlib.sha256(result.read_bytes()).hexdigest() == selected["pcb_sha256"], "audit edited source")
        missing = run(source, cfg, directory / "missing_planes", ["--audit-only"], 2)
        require("no filled plane" in missing["error"], "audit silently added planes")
        ref = selected["metrics"]["reference"][0]
        require(report["fixed"] == 1 and ref["percent"] == 100 and ref["vias"] == 0, "fixture policy")
        require(all(v["plane"]["components"] == 1 and v["plane"]["min_margin_mm"] >= 0.3
                    and v["plane"]["limiting"]["slack_mm"] >= 0
                    for v in ref["by_net"].values()), "reference edge distance")
        # Simulate a user edit which still meets KiCad's 0.16 mm project minimum.
        copy = directory / "too_thin.kicad_pcb"
        data = result.read_text()
        require("(width 0.25)" in data, "expected power tracks")
        copy.write_text(data.replace("(width 0.25)", "(width 0.2)"))
        bad = run(source, cfg, directory / "width_review", ["--check-board", copy], 1)["stages"][0]
        require(bad["drc"]["routing_errors"] == 0 and any(
            "minimum track width" in v for v in bad["violations"]), "missed width error")
        data = json.loads(cfg.read_text())
        data["audit"]["separation_mm"][0]["min"] = 4.0
        impossible = directory / "impossible.json"
        impossible.write_text(json.dumps(data))
        bad = run(source, impossible, directory / "spacing", ["--prepare-only"], 2)
        require("fixed copper" in bad["error"], "missed fixed pad conflict")
    require(all(p.read_bytes() == raw for p, raw in original.items()), "input changed")
    print("PASS", name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("case", choices=("drone_sensor", "demo_2layer", "demo_4layer", "all"), default="all", nargs="?")
    args = parser.parse_args()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    for case in (["drone_sensor", "demo_2layer", "demo_4layer"] if args.case == "all" else [args.case]):
        test_case(case, dest)
