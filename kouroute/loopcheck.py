"""Measure declared switching loops from KiCad 10 straight tracks. Does not run DRC."""

import argparse
import hashlib
import json
import math
from collections import defaultdict
from itertools import combinations, pairwise
from pathlib import Path

from shapely import LineString, Polygon, box
from shapely.affinity import rotate

from .jsonio import unique
from .sexpr import parse


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def children(e, k):
    return e.all(k)


def one(e, k, default=None):
    vals = children(e, k)
    require(len(vals) <= 1, f"repeated {k}")
    if vals:
        return vals[0]
    if default is None:
        raise ValueError(f"missing {k}")
    return default


def attr(e, k, default=None):
    return one(e, k, [k, default] if default is not None else None)[1]


def number(n):
    n = float(n) if isinstance(n, str) else n
    require(
        type(n) in (int, float) and math.isfinite(n),
        "nonfinite or nonnumeric coordinate",
    )
    return n


def xy(item):
    return tuple(round(number(item[i]), 6) for i in (1, 2))


def pos(part, pad):
    at = one(part, "at")
    x, y = xy(at)
    angle = -math.radians(number(at[3]) if len(at) > 3 else 0)
    u, v = xy(one(pad, "at"))
    return round(x + u * math.cos(angle) - v * math.sin(angle), 6), round(
        y + u * math.sin(angle) + v * math.cos(angle), 6
    )


def ref(part):
    found = [str(v[2]) for v in children(part, "property") if v[1] == "Reference"]
    require(len(found) == 1 and found[0], "expected a unique Reference field")
    return found[0]


def named(item):
    name = attr(item, "net", "")
    require(type(name) is str, "expected KiCad 10 named nets")
    return name


def read_pads(board, net, layer):
    pads = {}
    refs = set()
    for fp in children(board, "footprint"):
        selected = [p for p in children(fp, "pad") if named(p) == net]
        if not selected:
            continue
        r = ref(fp)
        require(
            r not in refs and attr(fp, "layer") == layer,
            f"{r}: duplicate reference or different side",
        )
        refs.add(r)
        require(not children(fp, "net_tie_pad_groups"), f"{r}: net tie")
        for p in selected:
            tag = r + "." + str(p[1])
            require(
                str(p[2]) == "smd"
                and str(p[3]) in ("rect", "roundrect", "oval", "circle")
                and layer in one(p, "layers")
                and not children(p, "offset"),
                f"{tag}: unsupported pad",
            )
            require(tag not in pads, f"{tag}: multiple physical pads")
            pt = pos(fp, p)
            w, h = xy(one(p, "size"))
            require(min(w, h) > 0, "invalid pad size")
            x, y = pt
            ang = one(p, "at")
            # Conservative local bounding rectangle for oval and rounded pads.
            shape = rotate(
                box(x - w / 2, y - h / 2, x + w / 2, y + h / 2),
                -number(ang[3]) if len(ang) > 3 else 0,
                origin=pt,
            )
            pads[tag] = (pt, shape)
    return pads


def path(board, leg, layer):
    n, a, b = (leg[k] for k in ("net", "start", "end"))
    # A tree has one simple path between any two of its vertices.
    for group in [board] + children(board, "footprint"):
        for obj in group[1:]:
            if not isinstance(obj, list) or not obj:
                continue
            kind = str(obj[0])
            if kind in ("pad", "segment", "footprint", "net"):
                continue
            if children(obj, "net") and named(obj) == n:
                raise ValueError(f"{n}: unsupported {kind} on loop net")
            if kind.startswith(("fp_", "gr_")) and str(attr(obj, "layer", "")).endswith(
                ".Cu"
            ):
                raise ValueError(f"{n}: copper graphics require review")
    pads = read_pads(board, n, layer)
    require(
        a in pads and b in pads, f"{n}: check pad names and net assignments {a}, {b}"
    )
    graph = defaultdict(set)
    lines = []
    for s in children(board, "segment"):
        if named(s) != n:
            continue
        require(attr(s, "layer") == layer, f"{n}: other copper layer")
        u, v = xy(one(s, "start")), xy(one(s, "end"))
        width = number(attr(s, "width"))
        require(
            u != v and width > 0 and v not in graph[u], f"{n}: zero or duplicate edge"
        )
        graph[u].add(v)
        graph[v].add(u)
        lines.append(({u, v}, LineString([u, v]), width / 2))
    require(lines, f"{n}: no trace")
    for (ends, g, r), (other, t, s) in combinations(lines, 2):
        if ends & other:
            require(g.intersection(t).geom_type == "Point", f"{n}: overlapping traces")
        else:
            require(
                g.distance(t) > r + s + 1e-9,
                f"{n}: contact away from a shared endpoint",
            )
    for (pt, g), (qt, t) in combinations(pads.values(), 2):
        require(g.disjoint(t), f"{n}: overlapping pad envelopes")
    for tag, (pt, g) in pads.items():
        require(pt in graph, f"{tag}: pad centre is not a segment endpoint")
        for ends, line, r in lines:
            if pt not in ends:
                require(
                    g.distance(line) > r + 1e-9,
                    f"{tag}: extra contact with pad envelope",
                )
    start, end = pads[a][0], pads[b][0]
    parent = {start: None}
    stack = [start]
    while stack:
        u = stack.pop()
        for v in graph[u]:
            if v not in parent:
                parent[v] = u
                stack.append(v)
    require(len(parent) == len(graph), f"{n}: disconnected geometry")
    require(len(lines) == len(graph) - 1, f"{n}: cycle or parallel paths")
    route = [end]
    while route[-1] != start:
        route.append(parent[route[-1]])
    route.reverse()
    return dict(
        leg,
        xy_mm=route,
        trace_mm=LineString(route).length,
        unused_segments=len(lines) - len(route) + 1,
    )


def measure(pts):
    require(len(pts) >= 4 and pts[0] == pts[-1], "open contour")
    require(all(a != b for a, b in pairwise(pts)), "zero-length link")
    poly = Polygon(pts)
    require(
        poly.is_valid and poly.area > 0,
        "self-contact, self-crossing or degenerate contour",
    )
    # Exact doubled area in nm² after snapping each point to KiCad's 1 nm grid.
    vertices = [(round(x * 1e6), round(y * 1e6)) for x, y in pts]
    twice = sum(x * v - y * u for (x, y), (u, v) in pairwise(vertices))
    area = abs(twice) / 2e12
    require(
        area > 0 and math.isclose(area, poly.area, abs_tol=1e-8), "inconsistent area"
    )
    return area


def validate_loop(spec):
    require(
        set(spec) in ({"id", "legs"}, {"id", "legs", "max_area_mm2"}),
        "unknown or missing loop fields",
    )
    legs = spec["legs"]
    require(
        isinstance(legs, list) and len(legs) >= 2,
        "at least two routed legs are required",
    )
    for leg in legs:
        require(
            isinstance(leg, dict)
            and set(leg) == {"net", "start", "end"}
            and all(type(v) is str and v for v in leg.values()),
            "invalid leg",
        )
    require(len({l["net"] for l in legs}) == len(legs), "repeated net")
    for l, t in zip(legs, legs[1:] + legs[:1]):
        require(
            l["end"].rpartition(".")[0] == t["start"].rpartition(".")[0]
            and l["end"] != t["start"],
            "component link must join different pads on the same part",
        )
    if "max_area_mm2" in spec:
        limit = spec["max_area_mm2"]
        require(
            type(limit) in (float, int) and number(limit) > 0,
            "max_area_mm2 must be positive",
        )


def inspect_loop(board, layer, spec):
    validate_loop(spec)
    legs = spec["legs"]
    for tag in (leg[key] for leg in legs for key in ("start", "end")):
        r, sep, pin = tag.rpartition(".")
        require(r and sep and pin, f"{tag}: expected Reference.Pad")
        choices = [
            fp
            for fp in children(board, "footprint")
            if any(v[1:3] == ["Reference", r] for v in children(fp, "property"))
        ]
        require(
            len(choices) == 1
            and sum(str(p[1]) == pin for p in children(choices[0], "pad")) == 1,
            f"{tag}: missing or ambiguous physical terminal",
        )
    paths = [path(board, l, layer) for l in legs]
    vertices = [v for p in paths for v in p["xy_mm"]]
    vertices.append(vertices[0])
    area = measure(vertices)
    limit = spec.get("max_area_mm2")
    return dict(
        id=spec["id"],
        status=(
            "measured" if limit is None else "within" if area <= limit else "exceeds"
        ),
        area_mm2=area,
        max_area_mm2=limit,
        closed_xy_mm=vertices,
        trace_mm=math.fsum(p["trace_mm"] for p in paths),
        perimeter_mm=LineString(vertices).length,
        legs=paths,
    )


def check(pcb, config):
    text = pcb.decode("utf-8")
    board = parse(text)
    require(
        not text[: board.start].strip() and not text[board.end :].strip(),
        "expected a single board",
    )
    require(
        str(board[0]) == "kicad_pcb" and attr(board, "version") == "20260206",
        "expected KiCad file revision 20260206",
    )
    cfg = json.loads(config, object_pairs_hook=unique)
    require(
        set(cfg) == {"layer", "loops"} and cfg["layer"] == "F.Cu",
        "expected layer F.Cu and loops",
    )
    loops = cfg["loops"]
    require(
        isinstance(loops, list)
        and loops
        and all(
            isinstance(t, dict) and type(t.get("id")) is str and t["id"] for t in loops
        ),
        "invalid loop list",
    )
    require(len({s["id"] for s in loops}) == len(loops), "duplicate loop id")
    results = []
    for spec in loops:
        try:
            results.append(inspect_loop(board, cfg["layer"], spec))
        except ValueError as e:
            results.append(
                dict(id=spec["id"], status="unresolved", area_mm2=None, reason=str(e))
            )
    status = {r["status"] for r in results}
    code = 2 if "unresolved" in status else int("exceeds" in status)
    return code, dict(
        metric="simple planar centreline area; pad-centre component chords",
        pcb_sha256=hashlib.sha256(pcb).hexdigest(),
        spec_sha256=hashlib.sha256(config).hexdigest(),
        layer=cfg["layer"],
        loops=results,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pcb", type=Path)
    parser.add_argument("spec", type=Path)
    args = parser.parse_args()
    try:
        code, result = check(args.pcb.read_bytes(), args.spec.read_bytes())
        print(json.dumps(result, indent=2, allow_nan=False))
        return code
    except Exception as e:
        print(
            json.dumps(dict(status="error", reason=str(e), error_type=type(e).__name__))
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
