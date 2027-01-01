"""Reproduce the controlled comparison on a routed copy of KouESC."""

import json
import shutil
import uuid
from functools import lru_cache
from itertools import combinations, pairwise

import shapely as s

from kouroute import drc, place
from kouroute.board import Board, Track
from kouroute.joint_search import optimize_joint
from kouroute.loop_search import Grid, mm, nm, signed_sum
from kouroute.path_search import compact

from .layout import SRC
from .measure import board_stats, loops, polygon_metrics, pt, width, xy


def geometry(b, names):
    obs = []
    for q in b.pads:
        for poly in q.polys.get("F.Cu", []):
            obs.append((s.Polygon(poly), q.net, 0.35))
    for t in b.tracks:
        if t.via:
            obs.append(
                (
                    s.Point(t.pts[0]),
                    t.net,
                    0.25 + max(t.size / 2 + 0.10, t.drill / 2 + 0.20),
                )
            )
        elif t.layer == "F.Cu":
            obs.append((s.LineString(t.pts), t.net, t.size / 2 + 0.35))
    tree = s.STRtree([p[0] for p in obs])

    def valid(n):
        @lru_cache(None)
        def ok(a, c):
            line = s.LineString([a, c])
            for i in tree.query(line, "dwithin", distance=1.5):
                shape, net, r = obs[i]
                if net != n and shape.distance(line) < r - 1.0e-8:
                    return False
            return True

        return lambda aa, cc: [ok(a, c) for a, c in zip(aa, cc)]

    return [valid(n) for n in names]


def candidates(g, free, tail):
    graph = g.graph(free, 600000)

    def visit(i, j, prev, d, pts):
        if i == g.n:
            path = [mm(p) for p in compact(pts)]
            yield dict(d=d, path=path, **polygon_metrics(path + tail))
        else:
            for k, _ in graph[i].get(j, []):
                if abs(k - prev) <= 1:
                    yield from visit(
                        i + 1, j + k, k, d + abs(k), pts + [g.point(i + 1, j + k)]
                    )

    return list(visit(0, 0, 0, 0, [g.a]))


def inspect(b, meta):
    """Enumerate each disjoint bridge corridor, retaining original branch taps."""
    names = list(meta)
    base = loops(b, meta)
    grids = [
        Grid(nm(t["pre"][-1]), nm(t["post"][0]), 225000, 2, 3) for t in meta.values()
    ]
    bounds = [
        s.box(*s.LineString([mm(g.a), mm(g.b)]).bounds).buffer(0.675) for g in grids
    ]
    assert min(a.distance(c) for a, c in combinations(bounds, 2)) > 0.60
    free = geometry(b, names)
    cand = {}
    for n, g, f in zip(names, grids, free):
        opts = candidates(g, f, base[n]["tail"])
        # Preserve every same-net trace/via endpoint that taps into the original bridge.
        original = s.LineString(base[n]["variable"])
        contacts = [
            s.Point(p)
            for t in b.tracks
            if t.net == n
            and (t.via or t.layer == "F.Cu")
            and t.uid not in meta[n]["ids"]
            for p in t.pts
            if s.Point(p).distance(original) <= 0.25000001
        ]
        opts = [
            o
            for o in opts
            if all(p.distance(s.LineString(o["path"])) <= 0.25000001 for p in contacts)
        ]
        assert any(x["d"] == 0 for x in opts), n
        cand[n] = opts
        print(
            n,
            len(opts),
            [
                (d, round(min(x["area_mm2"] for x in opts if x["d"] == d), 4))
                for d in sorted({x["d"] for x in opts})
            ],
        )
    return base, grids, cand


def write(p, o):
    p.write_text(json.dumps(o, ensure_ascii=False, indent=1))


def check(b, d, label):
    file = d / (label + ".kicad_pcb")
    pro = file.with_suffix(".kicad_pro")
    b.save(str(file))
    shutil.copy(SRC.with_suffix(".kicad_pro"), pro)
    result = drc.summary(
        drc.KiCad().check(str(file), str(d / (label + "_drc.json")), save=True)
    )
    shutil.copy(SRC.with_suffix(".kicad_pro"), pro)
    print(label, result)
    return Board(str(file)), result


def signature(t):
    return t.net, t.layer, t.size, t.drill, tuple(pt(a) for a in t.pts)


def validate(b, paths, ref, meta, trunks):
    old = {t.uid: signature(t) for t in ref.tracks}
    tracks = {t.uid: signature(t) for t in b.tracks}
    static = set(old) - {v["ids"][0] for v in meta.values()}
    assert all(tracks[i] == old[i] for i in static)
    for n, v in paths.items():
        for a, c in pairwise(v):
            assert any(
                t.net == n
                and t.layer == "F.Cu"
                and t.size == 0.5
                and [pt(x) for x in t.pts] == [pt(a), pt(c)]
                for t in b.tracks
            ), n

    def pads(board):
        return sorted(
            (p.ref, q.net, xy(q), tuple(q.polys))
            for p in place.parts(board)
            for q in p.pads
        )

    assert pads(ref) == pads(b)
    w = width(b, trunks)
    assert len(w) == 12 and all(
        t["width_mm"] == 2 and t["hole_gap_mm"] >= 0 and t["npth_gap_mm"] >= 1 - 1e-6
        for t in w.values()
    )
    return {"stats": board_stats(b), "trunks": w, "loops": loops(b, meta, paths)}


def run(src, d, meta, trunks):
    """Solve two epsilon-constrained problems and remeasure each saved result."""
    names = list(meta)
    ref_board = Board(str(d / "layout/core.kicad_pcb"))
    b, result = check(Board(str(src)), d, "reference")
    if any(result[k] for k in ("unconnected", "routing_errors", "other_errors")):
        raise RuntimeError("invalid reference board")
    base, grids, cand = inspect(b, meta)
    write(d / "candidates.json", cand)
    ref = validate(
        b, {n: x["variable"] for n, x in base.items()}, ref_board, meta, trunks
    )
    ref["drc"] = result
    write(d / "reference.json", ref)
    ids = {v["ids"][0] for v in meta.values()}
    fixed = [signed_sum([nm(p) for p in t["tail"]]) for t in base.values()]
    signs = [[int(i == j) for j in names] for i in names]
    for limit, label in [(2, "balanced"), (4, "area")]:
        # epsilon constraints on each unsigned area, from an independent finite scan.
        # Signed constraints are necessary conditions for satisfying these limits.
        targets = [
            min(x["area_mm2"] for x in cand[n] if x["d"] <= limit) for n in names
        ]
        valid_sets = [
            [x for x in opts if x["area_mm2"] <= cap]
            for opts, cap in zip(cand.values(), targets)
        ]
        caps = [max(t["abs_signed_mm2"] for t in xs) for xs in valid_sets]
        lower = sum(min(t["d"] for t in xs) for xs in valid_sets)
        stats = {}
        chosen = []

        def accept(
            paths,
            diags,
            scores,
            valid_sets=valid_sets,
            targets=targets,
            chosen=chosen,
            lower=lower,
            label=label,
            caps=caps,
        ):
            pp = {n: [mm(a) for a in compact(p)] for n, p in zip(names, paths)}
            actual = [polygon_metrics(pp[n] + base[n]["tail"]) for n in names]
            if not all(
                any(x["path"] == pp[n] for x in xs) for n, xs in zip(names, valid_sets)
            ):
                return False
            if any(t["area_mm2"] > a for t, a in zip(actual, targets)):
                return False
            assert [t["abs_signed_mm2"] for t in actual] == list(scores)
            trial = Board(str(d / "reference.kicad_pcb"))
            trial.tracks = [t for t in trial.tracks if t.uid not in ids]
            for n, path in pp.items():
                for a, c in pairwise(path):
                    trial.tracks.append(
                        Track(
                            n,
                            [a, c],
                            0.5,
                            "F.Cu",
                            uid=str(uuid.uuid5(uuid.NAMESPACE_URL, repr((n, a, c)))),
                        )
                    )
            board, summary = check(trial, d, label)
            if any(
                summary[k] > result[k]
                for k in ["unconnected", "routing_errors", "other_errors", "warnings"]
            ):
                return False
            assert {
                t.uid: signature(t) for t in b.tracks if t.uid not in ids
            }.items() <= {t.uid: signature(t) for t in board.tracks}.items()
            report = validate(board, pp, ref_board, meta, trunks)
            assert [x["area_mm2"] for x in report["loops"].values()] == [
                x["area_mm2"] for x in actual
            ]
            if diags != lower:
                raise RuntimeError("Individual lower bound not reached")
            report.update(
                drc=summary,
                diagonals=diags,
                independent_lower_bound=lower,
                targets=targets,
                signed_caps=caps,
            )
            chosen.append(report)
            return True

        # Exclude grid edges not contained in any path preserving the branch contacts.
        def mask(options):
            edges = [s.LineString(x["path"]) for x in options]

            def allowed(aa, cc):
                return [
                    any(
                        line.distance(s.Point(a)) < 1e-8
                        and line.distance(s.Point(c)) < 1e-8
                        for line in edges
                    )
                    for a, c in zip(aa, cc)
                ]

            return allowed

        optimize_joint(
            grids,
            [mask(x) for x in cand.values()],
            fixed,
            signs,
            caps,
            accept,
            stats,
            first_feasible=True,
        )

        print(label, stats)
        if not chosen:
            raise RuntimeError(f"No verified solution for {label}")
        chosen[0]["search"] = stats
        write(d / (label + ".json"), chosen[0])
