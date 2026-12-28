# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""Read-only placement measurements. No package height, current or electrical model."""
import math
import re
import sys
from collections import Counter, defaultdict
from itertools import combinations

try:
    import shapely as s
except ImportError:
    s = None

from . import geometry
from .board import SHAPES, BoardError
from .sexpr import Node

EPS = 1e-9


def validate(rules):
    """Reject misspelled fields, duplicate selectors, and non-finite or negative limits."""
    def distance(d):
        if type(d) not in (int, float) or not 0 <= d <= sys.float_info.max:
            raise ValueError("expected a nonnegative finite placement distance in mm")

    if not isinstance(rules, dict) or set(rules) - {"pairs", "courtyard_gap_mm", "edge_gap_mm"}:
        raise ValueError("expected placement rules: pairs, courtyard_gap_mm or edge_gap_mm")
    for name in ("courtyard_gap_mm", "edge_gap_mm"):
        if name in rules:
            distance(rules[name])
    if "pairs" in rules and (not isinstance(rules["pairs"], list) or not rules["pairs"]):
        raise ValueError("placement pairs must be a nonempty list")
    seen = set()
    for item in rules.get("pairs", []):
        if not isinstance(item, dict) or set(item) - {"same_side"} != {"a", "b", "max_mm"}:
            raise ValueError("each pair requires a, b, max_mm and optionally same_side")
        distance(item["max_mm"])
        if type(item.get("same_side", False)) is not bool:
            raise ValueError("placement same_side must be boolean")
        for name in (item["a"], item["b"]):
            if not isinstance(name, str) or not re.fullmatch(r"\S+\.\S+", name):
                raise ValueError("expected a pad selector such as U1.2")
        key = frozenset((item["a"], item["b"]))
        if len(key) < 2 or key in seen:
            raise ValueError("identical or duplicate placement pair")
        seen.add(key)


def _field(fp, name):
    for n in fp.all("property") + fp.all("fp_text"):
        if len(n) > 2 and n[1].lower() == name:
            return n[2]
    return ""


def _place(fp):
    transform = fp.get("transform")
    if transform is not None:
        at = transform.nums("translate") + (transform.nums("rotate") or [0])
    else:
        at = fp.nums("at", [])
    if len(at) not in (2, 3) or not all(map(math.isfinite, at)):
        raise ValueError("missing or invalid footprint position")
    return (*at, 0) if len(at) == 2 else tuple(at)


def _region(loops):
    """Even-odd material rule, preserving holes and islands."""
    result = s.Polygon()
    for loop in loops:
        ring = s.Polygon(loop)
        if ring.is_empty or not ring.is_valid or result.boundary.intersects(ring.boundary):
            raise ValueError("invalid or intersecting contours")
        result = result.symmetric_difference(ring)
    if result.is_empty or not result.is_valid:
        raise ValueError("invalid or missing contours")
    return result


def _contour(board, drawings, at):
    lines = []
    for n in drawings:
        kind = n[0][3:]
        if (kind not in SHAPES or kind == "curve" or
                (kind == "poly" and any(part[0] != "xy" for part in n.get("pts")[1:]))):
            raise ValueError("unsupported courtyard primitive")
        line = board._line(n, kind)
        if len(line) < 2 or any(not math.isfinite(q) for p in line for q in p):
            raise ValueError("invalid courtyard coordinates")
        lines.append([board._place(x, y, at) for x, y in line])
    # Do not close missing segments at KiCad's more generous outline tolerance.
    return _region(geometry.chain(lines, tol=1e-7))


def _courtyards(board, footprints, rules, errors):
    material = _region(board.outlines + board.holes)
    minimum = rules.get("courtyard_gap_mm")
    edge_limit = rules.get("edge_gap_mm")
    missing, unsupported, outside, overlaps = [], [], [], []
    by_face = defaultdict(list)
    nearest = edge_min = None
    for fp, part, at in footprints:
        drawings = defaultdict(list)
        for n in fp[1:]:
            if isinstance(n, Node) and n:
                layer = board.names.get(n.val("layer"), n.val("layer"))
                if layer in ("F.CrtYd", "B.CrtYd"):
                    drawings[layer[0]].append(n)
        ref = part["ref"]
        if part["side"] not in drawings:
            missing.append(ref)
        for face, shapes in drawings.items():
            try:
                poly = _contour(board, shapes, at)
            except (ValueError, BoardError, IndexError, TypeError, s.errors.GEOSException) as exc:
                unsupported.append({"ref": ref, "side": face, "reason": str(exc)})
                continue
            by_face[face].append((part, poly))
            gap = material.boundary.distance(poly)
            inside = material.covers(poly)
            if not inside:
                outside.append({"ref": ref, "side": face})
                gap = 0.0
                if edge_limit is not None:
                    errors.append(f"{ref} ({face}): courtyard outside board material")
            elif edge_limit is not None and gap + EPS < edge_limit:
                errors.append(f"{ref} ({face}): courtyard to edge {gap:.8g} < {edge_limit} mm")
            part["courtyards"][face] = {"inside": inside, "edge_gap_mm": gap, "nearest": None, "gap_mm": None}
            if edge_min is None or gap < edge_min["gap_mm"]:
                edge_min = {"ref": ref, "side": face, "gap_mm": gap}
    if (missing or unsupported or not footprints) and (minimum is not None or edge_limit is not None):
        errors.append(f"incomplete courtyard check: {len(missing)} missing, "
                      f"{len(unsupported)} unsupported, {len(footprints)} components")
    for face, items in by_face.items():
        tree = s.STRtree([poly for _, poly in items])
        for i, (part, poly) in enumerate(items):
            ref = part["ref"]
            detail = part["courtyards"][face]
            # Include identical polygons explicitly. Exclusive nearest omits them.
            others = set(tree.query(poly, predicate="dwithin", distance=minimum or 0))
            others.update(tree.query_nearest(poly, exclusive=True))
            others.discard(i)
            for j in sorted(others):
                neighbor, region = items[j]
                other = neighbor["ref"]
                gap = poly.distance(region)
                if detail["gap_mm"] is None or gap < detail["gap_mm"]:
                    detail.update(nearest=other, gap_mm=gap)
                if i > j:
                    continue
                row = {"a": ref, "b": other, "side": face, "gap_mm": gap}
                if nearest is None or gap < nearest["gap_mm"]:
                    nearest = row
                if gap == 0 and poly.relate_pattern(region, "T********"):
                    overlaps.append(row)
                    if minimum is not None:
                        errors.append(f"{ref} and {other} ({face}): overlapping courtyards")
                elif minimum is not None and gap + EPS < minimum:
                    errors.append(f"{ref} and {other} ({face}): courtyard gap {gap:.8g} < {minimum} mm")
    return {"missing": missing, "unsupported": unsupported, "outside": outside, "overlaps": overlaps,
            "checked_regions": sum(map(len, by_face.values())), "nearest": nearest, "nearest_edge": edge_min,
            "min_gap_mm": nearest and nearest["gap_mm"], "min_edge_gap_mm": edge_min and edge_min["gap_mm"]}


def _net(pads):
    points = [(p.x, p.y) for p in pads]
    xs, ys = zip(*points)
    hull = s.get_coordinates(s.MultiPoint(points).convex_hull)
    span = max((math.dist(a, b) for a, b in combinations(hull, 2)), default=0.0)
    # A plated pad can join the faces without a separate via.
    faces = {layer for p in pads for layer in p.polys}
    via = {"F.Cu", "B.Cu"} <= faces and not any(p.drill for p in pads)
    return {"pin_count": len(pads), "span_mm": span, "hpwl_mm": max(xs) - min(xs) + max(ys) - min(ys),
            "min_vias": int(via)}


def _capacitors(parts, labels):
    """Candidates only. Never infer circuit function or assign a capacitor exclusively."""
    caps = defaultdict(list)
    for part, pads in parts:
        if re.fullmatch(r"C[0-9]+", part["ref"]) and len(pads) == 2 and pads[0].net != pads[1].net:
            ordered = sorted(pads, key=lambda p: p.net)
            caps[(ordered[0].net, ordered[1].net), part["value"]].append((part, ordered))
    results = []
    for ic, pads in parts:
        if not re.fullmatch(r"U[0-9]+", ic["ref"]):
            continue
        by_net = defaultdict(list)
        for p in pads:
            by_net[p.net].append(p)
        for (nets, _value), candidates in sorted(caps.items()):
            if all(n in by_net for n in nets):
                choices = []
                for cap, pair in candidates:
                    nearest = [min((math.hypot(p.x - c.x, p.y - c.y), labels[p]) for p in by_net[c.net])
                               for c in pair]
                    ds = [d for d, _ in nearest]
                    choices.append({"ic": ic["ref"], "capacitor": cap["ref"], "value": cap["value"],
                                    "nets": list(nets), "ic_pads": [pin for _, pin in nearest],
                                    "capacitor_pads": [labels[p] for p in pair], "distances_mm": ds,
                                    "same_side": ic["side"] == cap["side"], "max_mm": max(ds)})
                results.append(min(choices, key=lambda r: (r["max_mm"], r["capacitor"])))
    return results


def assess(board, rules=None):
    """Measure XY placement on a parsed Board. Only explicit limits generate violations."""
    rules = {} if rules is None else rules
    validate(rules)
    footprints, parts, pairs, errors = [], [], [], []
    names, nets, refs, labels = defaultdict(list), defaultdict(list), Counter(), {}
    # Board._footprint appends pad objects in file order, including NPTH and unnumbered pads.
    pads = iter(board.pads)
    for idx, fp in enumerate(board.root.all("footprint")):
        ref = _field(fp, "reference")
        refs[ref] += 1
        side = board.names.get(fp.val("layer"), fp.val("layer"))
        if side not in ("F.Cu", "B.Cu"):
            raise ValueError(f"invalid mounting side on {ref}")
        at = _place(fp)
        part = {"ref": ref or f"#{idx + 1}", "value": _field(fp, "value"), "side": side[0], "xy_mm": list(at[:2]),
                "angle_deg": at[2], "pad_count": len(fp.all("pad")), "locked": fp.flag("locked"), "courtyards": {}}
        footprints.append((fp, part, at))
        connected = []
        for node in fp.all("pad"):
            pad = next(pads)
            if not math.isfinite(pad.x) or not math.isfinite(pad.y):
                raise ValueError(f"invalid pad coordinates on {ref}")
            if ref and node[1]:
                names[ref + "." + node[1]].append((part, pad))
            if pad.net and pad.polys and not pad.npth:
                labels[pad] = ref + "." + node[1]
                connected.append(pad)
                nets[pad.net].append(pad)
        parts.append((part, connected))

    def pin(selector):
        entries = names.get(selector, [])
        if len(entries) != 1 or refs[entries[0][0]["ref"]] != 1:
            raise ValueError(f"missing or ambiguous placement pad {selector}")
        return entries[0]

    for rule in rules.get("pairs", []):
        a, b = rule["a"], rule["b"]
        (fa, pa), (fb, pb) = pin(a), pin(b)
        distance = math.hypot(pa.x - pb.x, pa.y - pb.y)
        same = fa["side"] == fb["side"]
        require = rule.get("same_side", False)
        limit = rule["max_mm"]
        passed = distance <= limit + EPS and (not require or same)
        pairs.append({"a": a, "b": b, "distance_mm": distance, "max_mm": limit, "same_side": same,
                      "require_same_side": require, "passed": passed, "net_a": pa.net, "net_b": pb.net,
                      "xy_a_mm": [pa.x, pa.y], "xy_b_mm": [pb.x, pb.y]})
        if distance > limit + EPS:
            errors.append(f"{a} to {b}: pad distance {distance:.8g} > {limit} mm")
        if require and not same:
            errors.append(f"{a} to {b}: footprints on opposite faces")
    courts = _courtyards(board, footprints, rules, errors)
    return {"components": [part for part, _ in parts], "nets": {n: _net(p) for n, p in sorted(nets.items())},
            "pairs": pairs, "courtyards": courts, "capacitor_candidates": _capacitors(parts, labels),
            "violations": errors,
            "limitations": ["XY pad anchors and bounding boxes do not measure routed length or noise.",
                            "Via floor assumes ordinary copper and plated holes without edge plating.",
                            "Courtyards use line centres and polygonal arcs. Missing contours are not checked.",
                            "U/C references and shared nets are only hints, not capacitor assignments."]}

def require_geometry():
    if s is None or not hasattr(s, "get_coordinates") or s.geos_version < (3, 10, 0):
        raise ValueError("placement review requires Shapely 2.x with GEOS 3.10 or later")


def main(argv=None):
    import argparse
    import json
    from pathlib import Path
    from .board import Board
    from .jsonio import read_json
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("board")
    ap.add_argument("-c", "--config", type=Path)
    args = ap.parse_args(argv)
    try:
        require_geometry()
        try:
            result = assess(Board(args.board), read_json(args.config) if args.config else {})
        except s.errors.GEOSException as exc:
            raise ValueError(str(exc)) from exc
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return int(bool(result["violations"]))
    except (OSError, ValueError, BoardError, IndexError, TypeError, OverflowError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
