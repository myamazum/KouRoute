"""KiCad 10 integration. Start with a missing trace and check the full objective set."""

import json
import math
import subprocess
import sys
from pathlib import Path

from run_pipeline import ROOT, require

sys.path.insert(0, str(ROOT))
from examples.pipeline.pareto_demo import PRO, build, footprint, generate, save
from kouroute import loopcheck


def run(out, src, name, code=0, extra=(), rejected=()):
    dest = out / name
    pcb = src / "base/power.kicad_pcb"
    spec = src / "loop.json"
    inputs = {
        p: p.read_bytes()
        for p in [pcb, pcb.with_suffix(".kicad_pro"), spec, src / "plan.json"]
    }
    rules = pcb.with_suffix(".kicad_dru")
    if rules.exists():
        inputs[rules] = rules.read_bytes()
    cmd = [
        sys.executable,
        "-m",
        "kouroute",
        "pareto-route",
        pcb,
        "-c",
        src / "plan.json",
        "--loops",
        spec,
        "--net",
        "PGND",
        "--pitch-mm",
        "1",
        "--lead-mm",
        "2",
        "--out-dir",
        dest,
        *extra,
    ]
    proc = subprocess.run(cmd, cwd=ROOT, check=False)
    require(proc.returncode == code, f"{name} returned {proc.returncode}")
    require(
        all(p.read_bytes() == original for p, original in inputs.items()),
        "input changed",
    )
    log = json.loads((dest / "search.json").read_text())
    require(log["complete"] == (code in (0, 1)), "wrong completion flag")
    if code:
        require(not (dest / "front").exists(), "published invalid front")
        return
    front = json.loads((dest / "front/pareto.json").read_text())
    require(front["joint"]["front"] == log["front"], "front mismatch")
    points = []
    for item in log["checks"]:
        path = dest / item["board"]
        stage = json.loads((path.parents[1] / "result.json").read_text())["stages"][0]
        if item["id"] in rejected:
            require(
                stage["drc"]["types"].get("clearance", 0) > 0
                and item["id"] not in log["front"]
                and item["area_mm2"] == 105
                and not stage["accepted"],
                "missing clearance rejection",
            )
            continue
        require(
            not any(stage["drc"].values()) and stage["accepted"],
            "unexpected DRC or audit issue",
        )
        status, result = loopcheck.check(path.read_bytes(), inputs[spec])
        require(
            status == 0 and result["loops"][0]["area_mm2"] == item["area_mm2"],
            "area mismatch",
        )
        points.append((round(stage["metrics"]["outside_mm"], 6), item["area_mm2"]))
    require(
        len(points) == len(log["front"])
        and len(log["checks"]) == len(points) + len(rejected),
        "unexpected exclusion",
    )
    return points


def main(out):
    out.mkdir(parents=True, exist_ok=False)
    generate(out / "input")
    for family, w, h, base in [("buck", 20, 6, 42.8), ("esc", 24, 8, 52.8)]:
        src = out / "input" / family
        expected = [
            (round(base + 2 * d * (math.sqrt(2) - 1), 6), w * h - d * (w - 4 - d))
            for d in range(h)
        ]
        require(run(out, src, family) == expected, f"incorrect {family} frontier")
    src = out / "input/buck"

    def obstacle(folder, x, y):
        blocked = out / folder
        (blocked / "base").mkdir(parents=True)
        save(blocked / "base/power.kicad_pro", PRO)
        plan = json.loads((src / "plan.json").read_text())
        plan["auto"].append("BLOCK")
        save(blocked / "plan.json", plan)
        (blocked / "loop.json").write_bytes((src / "loop.json").read_bytes())
        board = (
            build("buck", "base").rstrip()[:-1]
            + footprint("TP2", x, y, [(0, "BLOCK")])
            + "\n)\n"
        )
        (blocked / "base/power.kicad_pcb").write_text(board)
        return blocked

    blocked = obstacle("blocked", 110, 86)
    points = run(out, blocked, "detour", extra=["--band-mm", "2"])
    require(points == [(44.456854, 92)], "missed obstacle or band limit")
    run(out, blocked, "none", 1, ["--band-mm", "1"])
    run(out, src, "limited", 3, ["--max-checks", "1"])
    # A custom KiCad rule is stricter than the project clearance used by the grid.
    # The shortest inward detour is illegal, but a route of equal length survives.
    custom = obstacle("custom", 102.5, 83)
    (custom / "base/power.kicad_dru").write_text("""(version 1)
(rule "Test point clearance"
 (condition "A.NetName == 'PGND' && B.NetName == 'BLOCK'")
 (constraint clearance (min 1.2mm)))
""")
    points = run(
        out, custom, "retry", extra=["--band-mm", "1"], rejected=["r0002/review"]
    )
    require(
        points == [(42.8, 120), (43.628427, 106)], "did not retry after KiCad rejection"
    )
    print("PASS generated Pareto routes, obstacle, empty grid and incomplete search")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
