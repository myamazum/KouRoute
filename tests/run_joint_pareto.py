"""KiCad integration and independent brute-force comparison for the ESC fixture."""

import argparse
import itertools
import json
import math
import subprocess
import sys
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from shapely import LineString

from run_pipeline import ROOT, require

sys.path.insert(0, str(ROOT))
from examples.pipeline.pareto_demo import HEADER, PRO, footprint, save, uid
from examples.pipeline.pareto_phases import generate
from kouroute import loopcheck, pipeline
from kouroute.board import Board, Track

NETS = ["PH_U", "PH_V", "PH_W"]


def paths(n):
    # No Grid, search tables, shortcut tests or joint pruning in this reference.
    for steps in itertools.product((-1, 0, 1), repeat=n - 2):
        s = (0, *steps, 0)
        y = list(itertools.accumulate(s, initial=0))
        if (
            y[-1]
            or max(map(abs, y)) > 1
            or any(abs(a - b) > 1 for a, b in itertools.pairwise(s))
        ):
            continue
        yield s, y


def nondominated(vectors):
    return sorted(
        p
        for p in set(vectors)
        if not any(q != p and all(x <= y for x, y in zip(q, p)) for q in vectors)
    )


def exhaustive(src, out, clearance=0.5):
    out.mkdir()
    args = argparse.Namespace(
        board=src / "base/power.kicad_pcb",
        config=src / "plan.json",
        audit_only=False,
        check_board=None,
        prepare_only=False,
        compare=False,
        timeout=300,
        with_schematic=False,
    )
    job = pipeline.Job(args, out)
    job.prepare()
    choices = [list(paths(n)) for n in (7, 5, 5)]
    rows = []
    for index, group in enumerate(itertools.product(*choices)):
        pcb = job.path(f"case{index:03d}")
        board = Board(str(job.start))
        lines = []
        for net, x, (steps, offsets) in zip(NETS, (100, 103, 106), group):
            pts = [
                (x + v, 80 + i)
                for i, v in enumerate(offsets)
                if i == 0 or i == len(steps) or steps[i - 1] != steps[i]
            ]
            lines.append(LineString(pts))
            for a, b in itertools.pairwise(pts):
                uid = str(uuid5(NAMESPACE_URL, f"reference/{net}/{a}/{b}"))
                board.tracks.append(Track(net, [a, b], 0.6, "F.Cu", uid=uid))
        board.save(str(pcb))
        stage = {"name": "review", "violations": []}
        job.evaluate(pcb, stage, True)
        job.verify_inputs()
        code, measured = loopcheck.check(
            pcb.read_bytes(), (src / "loop.json").read_bytes()
        )
        d = [sum(map(abs, s)) for s, y in group]
        areas = [
            round(base + sign * sum(y), 6)
            for (s, y), base, sign in zip(group, [16.5, 16.5, 49.5], [-1, 1, 1])
        ]
        length = round(18.2 + (math.sqrt(2) - 1) * sum(d), 6)
        require(
            round(stage["metrics"]["outside_mm"], 6) == length, "length vs closed form"
        )
        require(
            code == 0 and [r["area_mm2"] for r in measured["loops"]] == areas,
            "area vs trapezoids",
        )
        gap = min(a.distance(b) for a, b in itertools.combinations(lines, 2)) - 0.6
        require(stage["accepted"] == (gap >= clearance), "geometric gap vs DRC")
        rows.append(
            dict(
                case=index,
                min_track_gap_mm=gap,
                steps=[s for s, y in group],
                vector=[length, *areas],
                local=list(zip(d, areas)),
                accepted=stage["accepted"],
                drc=stage["drc"],
                violations=stage["violations"],
            )
        )
    local = [nondominated([r["local"][i] for r in rows]) for i in range(3)]
    for r in rows:
        r["independent"] = all(t in f for t, f in zip(r["local"], local))
    ok = [r for r in rows if r["accepted"]]
    report = dict(
        counts=list(map(len, choices)),
        total=len(rows),
        accepted=len(ok),
        independent_total=sum(r["independent"] for r in rows),
        independent_accepted=sum(r["independent"] for r in ok),
        independent_front=nondominated(
            [tuple(r["vector"]) for r in ok if r["independent"]]
        ),
        front=nondominated([tuple(r["vector"]) for r in ok]),
        rows=rows,
    )
    save(out / "oracle.json", report)
    print({k: v for k, v in report.items() if k != "rows"})
    return report


def run(src, dest, nets=NETS, extra=(), code=0):
    cmd = [
        sys.executable,
        "-m",
        "kouroute",
        "pareto-route",
        src / "base/power.kicad_pcb",
        "-c",
        src / "plan.json",
        "--loops",
        src / "loop.json",
        "--pitch-mm",
        "1",
        "--band-mm",
        "1",
        "--out-dir",
        dest,
    ]
    for net in nets:
        cmd.extend(["--net", net])
    proc = subprocess.run(cmd + list(extra), cwd=ROOT)
    require(proc.returncode == code, f"{dest}: exit {proc.returncode}")
    log = json.loads((dest / "search.json").read_text())
    require(
        log["complete"] == (code in (0, 1))
        and (dest / "front").exists() == (code == 0),
        "completion",
    )
    if code:
        return
    result = json.loads((dest / "front/pareto.json").read_text())
    require(log["front"] == result["joint"]["front"], "front mismatch")
    points = []
    for row in result["rows"]:
        if row["id"] in log["front"]:
            stage = json.loads(
                (
                    dest / "candidates" / row["id"].split("/")[0] / "result.json"
                ).read_text()
            )["stages"][0]
            require(
                stage["accepted"] and not any(stage["drc"].values()), "unexpected DRC"
            )
            points.append((round(row["outside_mm"], 6), *row["areas_mm2"].values()))
    return sorted(points)


def shared(src, dest):
    # Two contours cross the same middle conductor in opposite directions.
    # Each conductor is open. Count the common trace once in total length.
    base = src / "base"
    base.mkdir(parents=True)
    pads = [(0, "A"), (3, "B"), (6, "C")]
    board = [
        HEADER,
        footprint("J1", 100, 80, pads),
        footprint("J2", 105, 80, pads),
        f'(gr_rect (start 97 77) (end 108 89) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts") {uid("edge")})',
        ")",
    ]
    (base / "power.kicad_pcb").write_text("\n".join(board) + "\n")
    save(base / "power.kicad_pro", PRO)
    save(
        src / "plan.json",
        dict(
            auto=list("ABC"),
            manual=[],
            power=[],
            planes={},
            grid_mm=0.05,
            via_cost=250,
            smooth=True,
            audit={},
        ),
    )
    loops = []
    for i, net in enumerate("AB", 1):
        loops.append(
            dict(
                id=net,
                legs=[
                    dict(net=net, start=f"J1.{i}", end=f"J2.{i}"),
                    dict(net="BC"[i - 1], start=f"J2.{i + 1}", end=f"J1.{i + 1}"),
                ],
            )
        )
    save(src / "loop.json", dict(layer="F.Cu", loops=loops))
    expected = nondominated(
        [
            (
                round(11.4 + 2 * (abs(a) + abs(b) + abs(c)) * (math.sqrt(2) - 1), 6),
                15 + 2 * (b - a),
                15 + 2 * (c - b),
            )
            for a, b, c in itertools.product((-1, 0, 1), repeat=3)
        ]
    )
    require(run(src, dest, list("ABC")) == expected, "shared leg length or orientation")


def main(out):
    out.mkdir(parents=True)
    src = out / "input"
    generate(src)
    oracle = exhaustive(src, out / "oracle")
    points = run(src, out / "joint")
    require(
        points == oracle["front"] and set(oracle["independent_front"]) < set(points),
        "joint vs exhaustive",
    )
    require(run(src, out / "reverse", NETS[::-1]) == points, "net order changed front")
    run(src, out / "limited", extra=["--max-checks", "1"], code=3)
    run(src, out / "duplicate", NETS + NETS[:1], code=2)
    require(
        (
            oracle["total"],
            oracle["accepted"],
            len(points),
            len(oracle["independent_front"]),
        )
        == (117, 89, 8, 6),
        "fixture changed",
    )
    limits = out / "limits"
    generate(limits)
    data = json.loads((limits / "loop.json").read_text())
    for loop, cap in zip(data["loops"], [14.5, 14.5, 47.5]):
        loop["max_area_mm2"] = cap
    save(limits / "loop.json", data)
    require(
        run(limits, out / "capped") == [(20.685281, 14.5, 14.5, 47.5)],
        "lost inclusive caps",
    )
    impossible = out / "impossible"
    generate(impossible)
    data["loops"][0]["max_area_mm2"] = 12.5
    save(impossible / "loop.json", data)
    run(impossible, out / "none", code=1)
    shared(out / "shared-input", out / "shared")
    print(
        "PASS joint ESC search vs exhaustive KiCad reference, caps and shared conductor"
    )


def control(out):
    """Same layout and grid, a separate synthetic 0.3 mm clearance project."""
    out.mkdir(parents=True)
    src = out / "input"
    generate(src, control=True)
    oracle = exhaustive(src, out / "oracle", clearance=0.3)
    points = run(src, out / "joint")
    require(
        oracle["accepted"] == 117
        and points == oracle["front"] == oracle["independent_front"],
        "independent product should be sufficient here",
    )
    print("PASS independent and joint fronts agree at 0.3 mm")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--control", action="store_true", help="run only the 0.3 mm control"
    )
    args = parser.parse_args()
    (control if args.control else main)(args.output.resolve())
