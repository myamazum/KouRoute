"""Generate and check nondominated F.Cu routes for one missing loop leg."""

import argparse
import math
import sys
from itertools import pairwise
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from shapely import LineString

from . import config, drc, flight_audit, loopcheck, pareto, pipeline
from .board import Board, BoardError, Track
from .corridor import Corridor
from .loop_search import NM, Grid, Incomplete, mm, nm, optimize, signed_sum
from .pareto import require
from .path_search import compact


def size(value):
    require(
        math.isfinite(value) and value >= 0 and round(value, 6) == value,
        "expected a nonnegative dimension in whole nm",
    )
    return round(value * NM)


def read_loop(spec, net):
    cfg = pareto.read(spec)
    require(
        isinstance(cfg, dict)
        and set(cfg) == {"layer", "loops"}
        and cfg["layer"] == "F.Cu"
        and isinstance(cfg["loops"], list)
        and len(cfg["loops"]) == 1,
        "expected one loop on F.Cu",
    )
    loop = cfg["loops"][0]
    require(
        isinstance(loop, dict)
        and isinstance(loop.get("id"), str)
        and loop["id"].strip(),
        "expected a loop ID",
    )
    loopcheck.validate_loop(loop)
    require(net in [leg["net"] for leg in loop["legs"]], "net missing from loop")
    return loop


def problem(job, loop, args):
    net = args.net
    board = job.base
    require(
        net in job.cfg["auto"]
        and not any(t.net == net for t in board.tracks)
        and not any(z.net == net and not z.rule for z in board.zones),
        "choose an open automatic net without existing traces, vias or zones",
    )
    require(job.result["before"]["unconnected"] == 1, "expected one missing connection")
    legs = loop["legs"]
    i = next(i for i, l in enumerate(legs) if l["net"] == net)
    leg = legs[i]
    pads = loopcheck.read_pads(board.root, net, "F.Cu")
    require(
        len(pads) == 2 and set(pads) == {leg["start"], leg["end"]},
        "expected exactly two distinct pads on the open net",
    )
    a, b = [pads[leg[k]][0] for k in ("start", "end")]
    back = [b]
    for other in legs[i + 1 :] + legs[:i]:
        back.extend(loopcheck.path(board.root, other, "F.Cu")["xy_mm"])
    back.append(a)
    require(
        LineString(back).is_simple and all(x != y for x, y in pairwise(back)),
        "invalid fixed part of the loop",
    )

    audit = job.cfg["audit"]
    width = args.width_mm
    if width is None:
        width = max(board.rules.sizes(net)[0], audit.get("widths_mm", {}).get(net, 0))
    require(
        size(width) > 0 and float(f"{width:g}") == width,
        "unsupported trace width precision",
    )
    corridor = Corridor(board, net, "F.Cu", width, audit, {})
    pitch = size(args.pitch_mm if args.pitch_mm is not None else job.cfg["grid_mm"])
    require(pitch >= 10, "pitch must be at least 10 nm")
    axis = int(abs(b[1] - a[1]) > abs(b[0] - a[0]))
    radius = max(shape.bounds[axis + 2] - p[axis] for p, shape in pads.values())
    # Once past either straight lead, no further edge can re-enter its pad.
    lead = max(
        (size(args.lead_mm) + pitch - 1) // pitch,
        math.floor(((radius + width / 2) * NM + 0.001) / pitch) + 1,
    )
    band = (
        size(args.band_mm) // pitch
        if args.band_mm is not None
        else max(abs(x - y) for x, y in zip(nm(a), nm(b))) // pitch
    )
    grid = Grid(nm(a), nm(b), pitch, lead, band)
    return grid, back, width, corridor


def search(args, root, log):
    require(
        min(args.max_checks, args.max_states, args.max_expansions) > 0,
        "expected positive budgets",
    )
    spec = Path(args.loops).read_bytes()
    loop = read_loop(spec, args.net)
    opts = argparse.Namespace(
        **vars(args),
        audit_only=False,
        check_board=None,
        prepare_only=False,
        compare=False,
        timeout=300,
    )
    job = pipeline.Job(opts, root)
    job.prepare()
    job.verify_inputs()
    grid, back, width, corridor = problem(job, loop, args)
    log.update(
        objectives=["outside_mm", "area_mm2:" + loop["id"]],
        base=pareto.signature(job.result),
        loop_spec_sha256=pareto.digest(spec),
        loop=loop["id"],
        max_area_mm2=loop.get("max_area_mm2"),
        net=args.net,
        grid={
            "pitch_mm": grid.pitch / NM,
            "lead_steps": grid.lead,
            "band_steps": grid.band,
            "axis": "xy"[grid.axis],
            "steps": grid.n,
            "width_mm": width,
        },
        budgets={
            "checks": args.max_checks,
            "states": args.max_states,
            "expansions": args.max_expansions,
        },
        checks=[],
        stats={},
        geometry_rejections=0,
    )
    (root / "loop.json").write_bytes(spec)
    runs = []
    accepted = []
    # The fixed board and the masked portions of both straight leads contribute
    # the same offset to outside_mm for every path.
    fixed_tracks = [t for t in job.base.tracks if not t.via]
    step = grid.pitch / NM
    leads = [
        Track(args.net, [mm(grid.point(i, j)), mm(grid.point(k, j))], width, "F.Cu")
        for i, k, j in [(0, grid.lead, 0), (grid.n - grid.lead, grid.n, grid.target)]
    ]
    offset = (
        sum(flight_audit.outside_pads(job.base, fixed_tracks + leads).values())
        - 2 * grid.lead * step
    )

    def accept(points, d, predicted):
        route = compact([mm(p) for p in points])
        try:
            measured = loopcheck.measure(route + back[1:])
        except ValueError:
            log["geometry_rejections"] += 1
            return False
        require(measured == predicted, "area disagrees with search")
        if not all(corridor.valid(a, b) for a, b in pairwise(route)):
            log["geometry_rejections"] += 1
            return False
        if len(runs) >= args.max_checks:
            raise Incomplete("candidate DRC budget exhausted")
        label = f"r{len(runs) + 1:04d}"
        dest = root / "candidates" / label
        pcb = dest / "review" / job.src.name
        pcb.parent.mkdir(parents=True)
        board = Board(str(job.start))
        for a, b in pairwise(route):
            uid = str(uuid5(NAMESPACE_URL, f"KouRoute/{args.net}/{a}/{b}/{width}"))
            board.tracks.append(Track(args.net, [a, b], width, "F.Cu", uid=uid))
        board.save(str(pcb))
        raw = pipeline.digest(pcb)
        stage = {"name": "review", "accepted": False, "violations": []}
        job.evaluate(pcb, stage, True)
        job.verify_inputs()
        doc = dict(
            job.result,
            operation="review",
            status="checked" if stage["accepted"] else "rejected",
            stages=[stage],
            review_sha256=raw,
        )
        pipeline.write(dest / "result.json", doc)
        runs.append((label, dest))
        row = pareto.collect(label, dest, doc, stage, spec, [loop["id"]])
        log["checks"].append(
            {
                "id": row["id"],
                "board": str(pcb.relative_to(root)),
                "path_mm": route,
                "diagonals": d,
                "outside_mm": row["outside_mm"],
                "area_mm2": row["areas_mm2"][loop["id"]],
                "exclusions": row["exclusions"],
                "violations": row["violations"],
            }
        )
        if row["exclusions"]:
            return False
        expected = offset + step * (grid.n + (math.sqrt(2) - 1) * d)
        require(
            abs(row["outside_mm"] - expected) < 1e-7
            and row["areas_mm2"][loop["id"]] == predicted,
            "saved PCB metrics disagree with search",
        )
        accepted.append(row["id"])
        return True

    optimize(
        grid,
        corridor.valid_many,
        signed_sum([nm(q) for q in back]),
        accept,
        log["stats"],
        max_states=args.max_states,
        max_expansions=args.max_expansions,
        max_area=loop.get("max_area_mm2"),
    )
    job.verify_inputs()
    require(
        Path(args.loops).read_bytes() == spec, "loop definition changed during search"
    )
    if accepted:
        result = pareto.compare(spec, runs)
        require(result["joint"]["front"] == accepted, "Pareto verification failed")
        pareto.save(result, root / "front")
    log.update(
        front=accepted, complete=True, status="complete" if accepted else "no_solution"
    )
    return 0 if accepted else 1


def execute(args):
    root = Path(args.out_dir).resolve()
    try:
        root.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 2
    log = {
        "schema": 1,
        "complete": False,
        "status": "failed",
        "domain": "single open F.Cu leg, monotone grid",
    }
    try:
        return search(args, root, log)
    except Incomplete as exc:
        log.update(status="incomplete", error=str(exc))
        print(exc, file=sys.stderr)
        return 3
    except (
        ValueError,
        TypeError,
        OverflowError,
        BoardError,
        config.ConfigError,
        OSError,
        drc.KiCadError,
        ImportError,
    ) as exc:
        log.update(error=str(exc))
        print(exc, file=sys.stderr)
        return 2
    finally:
        pipeline.write(root / "search.json", log)
        print(log["status"], root / "search.json")
