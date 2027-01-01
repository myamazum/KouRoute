"""Generate and check nondominated F.Cu routes for one or more open loop legs."""

import argparse
import math
import sys
from itertools import combinations, pairwise
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from shapely import LineString

from . import config, drc, flight_audit, loopcheck, pareto, pipeline
from .board import Board, BoardError, Track
from .corridor import Corridor
from .joint_search import optimize_joint
from .loop_search import NM, Grid, Incomplete, mm, nm, optimize, signed_sum
from .pareto import require
from .path_search import compact


def size(value):
    require(
        math.isfinite(value) and value >= 0 and round(value, 6) == value,
        "expected a nonnegative dimension in whole nm",
    )
    return round(value * NM)


def read_loops(spec, nets):
    cfg = pareto.read(spec)
    require(
        isinstance(cfg, dict)
        and set(cfg) == {"layer", "loops"}
        and cfg["layer"] == "F.Cu"
        and isinstance(cfg["loops"], list)
        and cfg["loops"],
        "expected loops on F.Cu",
    )
    loops = cfg["loops"]
    ids = set()
    used = set()
    for loop in loops:
        require(
            isinstance(loop, dict)
            and type(loop.get("id")) is str
            and loop["id"].strip()
            and loop["id"] not in ids,
            "expected unique loop IDs",
        )
        ids.add(loop["id"])
        loopcheck.validate_loop(loop)
        used.update(l["net"] for l in loop["legs"])
    require(
        nets and len(set(nets)) == len(nets) and set(nets) <= used,
        "expected distinct automatic nets present in the loops",
    )
    return loops


def read_loop(spec, net):
    loops = read_loops(spec, [net])
    require(len(loops) == 1, "expected one loop on F.Cu")
    return loops[0]


def make_grid(job, leg, args):
    net = leg["net"]
    board = job.base
    require(
        net in job.cfg["auto"]
        and not any(t.net == net for t in board.tracks)
        and not any(z.net == net and not z.rule for z in board.zones),
        "choose an open automatic net without existing traces, vias or zones",
    )
    pads = loopcheck.read_pads(board.root, net, "F.Cu")
    require(
        len(pads) == 2 and set(pads) == {leg["start"], leg["end"]},
        "expected exactly two distinct pads on the open net",
    )
    a, b = [pads[leg[k]][0] for k in ("start", "end")]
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
    return grid, width, corridor


def contours(board, loops, nets, grids):
    """Decompose each polygon into constant chords/tracks and signed open paths."""
    fixed, signs, templates = [], [], []
    for loop in loops:
        template = []
        row = [0] * len(nets)
        total = 0
        ends = []
        for leg in loop["legs"]:
            name = leg["net"]
            if name in nets:
                k = nets.index(name)
                pads = loopcheck.read_pads(board.root, name, "F.Cu")
                require(
                    set(pads) == {leg["start"], leg["end"]}, "inconsistent shared leg"
                )
                a, b = [pads[leg[t]][0] for t in ("start", "end")]
                row[k] = 1 if nm(a) == grids[k].a else -1
                template.append((k, row[k], None))
            else:
                path = loopcheck.path(board.root, leg, "F.Cu")["xy_mm"]
                total += signed_sum(list(map(nm, path)))
                a, b = path[0], path[-1]
                template.append((None, 0, path))
            ends.append((nm(a), nm(b)))
        for (_, end), (start, _) in pairwise(ends + ends[:1]):
            total += signed_sum([end, start])
        fixed.append(total)
        signs.append(row)
        templates.append(template)
    return fixed, signs, templates


def polygon(template, routes):
    vertices = []
    for k, sign, path in template:
        vertices.extend(path if k is None else routes[k][::sign])
    return vertices + vertices[:1]


def search(args, root, log):
    require(
        min(args.max_checks, args.max_states, args.max_expansions) > 0,
        "expected positive budgets",
    )
    spec = Path(args.loops).read_bytes()
    nets = [args.net] if isinstance(args.net, str) else args.net
    loops = read_loops(spec, nets)
    ids = [l["id"] for l in loops]
    caps = [l.get("max_area_mm2") for l in loops]
    single = len(nets) == len(loops) == 1
    if not single:
        log.update(
            schema=2,
            domain="joint open F.Cu legs, monotone grids",
            nets=nets,
            loops=ids,
        )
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
    require(
        job.result["before"]["unconnected"] == len(nets),
        "expected one open connection per requested net",
    )
    legs = [
        next(leg for l in loops for leg in l["legs"] if leg["net"] == net)
        for net in nets
    ]
    grids, widths, corridors = zip(*(make_grid(job, l, args) for l in legs))
    fixed, signs, templates = contours(job.base, loops, nets, grids)
    if single:
        back = polygon(templates[0], [[mm(grids[0].a), mm(grids[0].b)]])
        # Remove the open edge from the ring before checking the fixed chain.
        i = back.index(mm(grids[0].a))
        back = back[i + 1 :] + back[1 : i + 1]
        require(
            LineString(back).is_simple and all(x != y for x, y in pairwise(back)),
            "invalid fixed part of the loop",
        )
    params = {
        net: dict(
            pitch_mm=g.pitch / NM,
            lead_steps=g.lead,
            band_steps=g.band,
            axis="xy"[g.axis],
            steps=g.n,
            width_mm=w,
        )
        for net, g, w in zip(nets, grids, widths)
    }
    if single:
        log.update(loop=ids[0], net=nets[0], max_area_mm2=caps[0], grid=params[nets[0]])
    else:
        log.update(grids=params, max_area_mm2=dict(zip(ids, caps)), incidence=signs)
    log.update(
        objectives=["outside_mm", *["area_mm2:" + i for i in ids]],
        base=pareto.signature(job.result),
        loop_spec_sha256=pareto.digest(spec),
        before=job.result["before"],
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
    step = grids[0].pitch / NM
    leads = [
        Track(net, [mm(g.point(i, j)), mm(g.point(k, j))], w, "F.Cu")
        for net, g, w in zip(nets, grids, widths)
        for i, k, j in [(0, g.lead, 0), (g.n - g.lead, g.n, g.target)]
    ]
    offset = (
        sum(flight_audit.outside_pads(job.base, fixed_tracks + leads).values())
        + sum(g.n - 2 * g.lead for g in grids) * step
    )
    rules = job.base.rules
    gaps = {
        (i, j): (widths[i] + widths[j]) / 2
        + max(rules.min_clearance, rules.sizes(nets[i])[1], rules.sizes(nets[j])[1])
        for i, j in combinations(range(len(nets)), 2)
    }

    def accept(paths, d, predicted):
        routes = [compact([mm(p) for p in points]) for points in paths]
        lines = list(map(LineString, routes))
        if any(
            lines[i].distance(lines[j]) + flight_audit.EPS < gap
            for (i, j), gap in gaps.items()
        ):
            log["geometry_rejections"] += 1
            return False
        try:
            measured = tuple(loopcheck.measure(polygon(t, routes)) for t in templates)
        except ValueError:
            log["geometry_rejections"] += 1
            return False
        require(measured == predicted, "area disagrees with search")
        if not all(
            c.valid(a, b)
            for c, route in zip(corridors, routes)
            for a, b in pairwise(route)
        ):
            log["geometry_rejections"] += 1
            return False
        if len(runs) >= args.max_checks:
            raise Incomplete("candidate DRC budget exhausted")
        label = f"r{len(runs) + 1:04d}"
        dest = root / "candidates" / label
        pcb = dest / "review" / job.src.name
        pcb.parent.mkdir(parents=True)
        board = Board(str(job.start))
        for net, route, width in zip(nets, routes, widths):
            for a, b in pairwise(route):
                uid = str(uuid5(NAMESPACE_URL, f"KouRoute/{net}/{a}/{b}/{width}"))
                board.tracks.append(Track(net, [a, b], width, "F.Cu", uid=uid))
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
        row = pareto.collect(label, dest, doc, stage, spec, ids)
        log["checks"].append(
            {
                "id": row["id"],
                "board": str(pcb.relative_to(root)),
                "path_mm": routes[0] if single else dict(zip(nets, routes)),
                "diagonals": d,
                "outside_mm": row["outside_mm"],
                "area_mm2": row["areas_mm2"][ids[0]] if single else row["areas_mm2"],
                "drc": stage["drc"],
                "exclusions": row["exclusions"],
                "violations": row["violations"],
            }
        )
        if row["exclusions"]:
            return False
        expected = offset + step * (math.sqrt(2) - 1) * d
        require(
            abs(row["outside_mm"] - expected) < 1e-7
            and tuple(row["areas_mm2"][i] for i in ids) == predicted,
            "saved PCB metrics disagree with search",
        )
        accepted.append(row["id"])
        return True

    budgets = dict(max_states=args.max_states, max_expansions=args.max_expansions)
    if single:
        optimize(
            grids[0],
            corridors[0].valid_many,
            fixed[0],
            lambda path, d, a: accept([path], d, (a,)),
            log["stats"],
            max_area=caps[0],
            **budgets,
        )
    else:
        optimize_joint(
            grids,
            [c.valid_many for c in corridors],
            fixed,
            signs,
            caps,
            accept,
            log["stats"],
            **budgets,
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
