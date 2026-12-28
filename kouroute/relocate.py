# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""Independent placement proposals. Preserve all wiring and leave rerouting to the designer."""
import math
import sys
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

try:
    import shapely as s
    from shapely.affinity import rotate, translate
except ImportError:
    s = None

from . import __version__, geometry, placement
from .board import Board, BoardError
from .cli import copy_rules
from .jsonio import read_json
from .sexpr import Node

EPS = placement.EPS


def settings(data):
    options = {"radius_mm": 2, "step_mm": .25, "top": 3, "turns_deg": [0, 90, 180, 270],
               "courtyard_gap_mm": 0, "edge_gap_mm": 0}
    if not isinstance(data, dict) or set(data) - set(options) - {"movable", "pairs"}:
        raise ValueError("unknown relocation option or invalid object")
    options.update(data)
    names = options.get("movable")
    if (not isinstance(names, list) or not names or not all(isinstance(n, str) and n.strip() for n in names)
            or len(names) != len(set(names))):
        raise ValueError("movable must list distinct reference designators")
    turns = options["turns_deg"]
    if (not isinstance(turns, list) or not turns or any(type(v) is not int or v not in (0, 90, 180, 270)
                                                        for v in turns) or len(turns) != len(set(turns))):
        raise ValueError("turns_deg must be a subset of [0, 90, 180, 270]")
    for key in ("radius_mm", "step_mm", "courtyard_gap_mm", "edge_gap_mm"):
        v = options[key]
        if type(v) not in (int, float) or not 0 <= v <= sys.float_info.max:
            raise ValueError(f"invalid {key}")
    if options["step_mm"] < 1e-6 or options["radius_mm"] / options["step_mm"] > 100:
        raise ValueError("use a grid of at least 1 nm with at most 100 steps per radius")
    if type(options["top"]) is not int or not 1 <= options["top"] <= 20:
        raise ValueError("top must be between 1 and 20 per component")
    if "pairs" in options:
        pairs = options["pairs"]
        if not isinstance(pairs, list) or any(not isinstance(p, dict) or set(p) != {"a", "b"} for p in pairs):
            raise ValueError("expected a list of pad pairs with a and b")
        placement.validate({"pairs": [dict(p, max_mm=0) for p in pairs]})
    return options


def _items(board):
    """Use the same courtyard and pad semantics as the placement report."""
    footprints, pads, courts = {}, {}, defaultdict(dict)
    pad_iter = iter(board.pads)
    for fp in board.root.all("footprint"):
        ref = placement._field(fp, "reference")
        if not ref or ref in footprints:
            raise ValueError(f"missing or ambiguous reference: {ref}")
        footprints[ref] = fp
        pads[ref] = [(n, next(pad_iter)) for n in fp.all("pad")]
        by_face = defaultdict(list)
        for obj in fp[1:]:
            if isinstance(obj, Node) and obj:
                layer = board.names.get(obj.val("layer"), obj.val("layer"))
                if layer in ("F.CrtYd", "B.CrtYd"):
                    by_face[layer[0]].append(obj)
        for face, shapes in by_face.items():
            courts[face][ref] = placement._contour(board, shapes, placement._place(fp))
        if ref not in courts[board.layer(fp.val("layer"))[0]]:
            raise ValueError(f"{ref}: missing mounting-side courtyard")
    return footprints, pads, courts


def _pairs(board, cfg, pads):
    """Each list entry is oriented from a moving pad to a stationary pad."""
    indices = defaultdict(list)
    for ref, row in pads.items():
        for node, pad in row:
            if node[1]:
                indices[ref + "." + node[1]].append((ref, pad))

    pairs = cfg.get("pairs")
    if pairs is None:
        pairs = []
        caps = placement.assess(board)["capacitor_candidates"]
        for ref in cfg["movable"]:
            options = [c for c in caps if c["capacitor"] == ref and c["same_side"]]
            if options:
                best = min(options, key=lambda c: (c["max_mm"], c["ic"]))
                pairs.extend({"a": a, "b": b} for a, b in zip(best["capacitor_pads"], best["ic_pads"]))
    result = defaultdict(list)
    for row in pairs:
        a, b = row["a"], row["b"]
        if len(indices[a]) != 1 or len(indices[b]) != 1:
            raise ValueError(f"missing or ambiguous pad: {a}, {b}")
        (ra, pa), (rb, pb) = indices[a][0], indices[b][0]
        if ra == rb or not {ra, rb}.intersection(cfg["movable"]):
            raise ValueError("each pair must link two components including a movable one")
        for ref, x, y, p, q in ((ra, a, b, pa, pb), (rb, b, a, pb, pa)):
            result[ref].append((x, y, (p.x, p.y), (q.x, q.y)))
    return result


def _protected(board, fp, row, layer, grouped):
    if fp.flag("locked") or any(n.flag("locked") for n, _ in row):
        return "locked"
    if any(board._uid(n) in grouped for n in [fp, *(n for n, _ in row)]):
        return "grouped"
    if fp.get("transform") is not None or fp.get("zone") is not None or fp.get("group") is not None:
        return "unsupported"
    if not row or any(n[2] != "smd" or set(p.polys) != {layer} or p.drill for n, p in row):
        return "unsupported"
    for n in fp[1:]:
        if not isinstance(n, Node) or not n or n[0] == "pad":
            continue
        if board._layers(n) or board.names.get(n.val("layer"), n.val("layer")) == "Edge.Cuts":
            return "unsupported"
    return None


def _obstacles(board, layer, row, grouped):
    """Check against stationary copper, drills and keepouts. Pours need a subsequent refill."""
    moving = {p for _, p in row}
    pads = [(p, s.union_all([s.Polygon(a) for a in p.polys[layer]])) for _, p in row]
    if any(poly.is_empty or not poly.is_valid for _, poly in pads):
        raise ValueError("invalid moving pad geometry")
    solids, blocked, protected = [], [], False
    clearance = max(board.rules.min_clearance, *(board.rules.sizes(n)[1] for n in [*board.nets(), ""]))
    for other in board.pads:
        if other not in moving:
            solids.extend(s.Polygon(poly) for poly in other.polys.get(layer, []))
            if other.drill:
                solids.append(s.Point(other.x, other.y).buffer(other.drill / 2 + board.rules.hole))
    for layers, _, polys in board.drawings:
        if layer in layers:
            solids.extend(s.Polygon(poly) for poly in polys)
    for z in board.zones:
        if z.rule and layer in z.layers:
            blocked.extend(s.Polygon(r) for r in z.outline)
    own = defaultdict(list)
    for t in board.tracks:
        if not t.via and t.layer != layer:
            continue
        copper = s.union_all([s.Polygon(poly) for poly in t.polys()])
        if t.node.flag("locked") or t.uid in grouped:
            if any(copper.intersects(polygon) for _, polygon in pads):
                protected = True
            solids.append(copper)
        elif t.via or not t.net:
            solids.append(copper)
        else:
            own[t.net].append(copper)
    fixed = s.union_all(solids)
    barriers = {p.net: s.union_all([fixed, *(g for n, parts in own.items() if n != p.net for g in parts)])
                for p, _ in pads}
    return protected, pads, barriers, s.union_all(blocked), clearance


def _permitted(court, pads, material, stationary, block, barriers, clearance, rules, cfg):
    if not material.covers(court) or court.distance(material.boundary) + EPS < cfg["edge_gap_mm"]:
        return False
    if (court.intersects(block) or court.relate_pattern(stationary, "T********") or
            court.distance(stationary) + EPS < cfg["courtyard_gap_mm"]):
        return False
    for net, poly in pads:
        if (not material.covers(poly) or poly.distance(material.boundary) + EPS < rules.edge
                or poly.intersects(block) or poly.intersects(barriers[net])
                or poly.distance(barriers[net]) + EPS < clearance):
            return False
    return True


def _search(board, cfg, ref, pairs, fp, row, courts, material, grouped):
    x, y, angle = placement._place(fp)
    layer = board.layer(fp.val("layer"))
    out = {"ref": ref, "origin": [x, y, angle], "candidates": [], "tested": 0, "feasible_improvements": 0}
    skip = _protected(board, fp, row, layer, grouped)
    if skip or ref in courts[{"F": "B", "B": "F"}[layer[0]]] or not pairs:
        out["skip"] = skip or ("no pair" if not pairs else "unsupported")
        return out
    protected, pads, barriers, block, clearance = _obstacles(board, layer, row, grouped)
    if protected:
        out["skip"] = "protected copper"
        return out
    face = courts[layer[0]]
    stationary = s.union_all([p for n, p in face.items() if n != ref])
    before = [math.dist(p, q) for _, _, p, q in pairs]
    out["pads"] = [{"moving": a, "target": b, "before_mm": d} for (a, b, _, _), d in zip(pairs, before)]
    out["nets"] = sorted({p.net for _, p in row if p.net})
    radius, step = cfg["radius_mm"], cfg["step_mm"]
    bound = int(radius / step + EPS)
    for turn in cfg["turns_deg"]:
        base = [geometry.rotate(p[0] - x, p[1] - y, turn) for _, _, p, _ in pairs]
        court = rotate(face[ref], -turn, origin=(x, y))
        geometries = [(p.net, rotate(poly, -turn, origin=(x, y))) for p, poly in pads]
        for i in range(-bound, bound + 1):
            for j in range(-bound, bound + 1):
                tx, ty = round(x + i * step, 6), round(y + j * step, 6)
                dx, dy = tx - x, ty - y
                distance = math.hypot(dx, dy)
                if distance > radius + EPS or (not turn and distance <= EPS):
                    continue
                out["tested"] += 1
                after = [math.hypot(tx + vx - q[0], ty + vy - q[1])
                         for (vx, vy), (_, _, _, q) in zip(base, pairs)]
                if any(a > b + EPS for a, b in zip(after, before)) or sum(after) >= sum(before) - EPS:
                    continue
                shape = translate(court, dx, dy)
                moved = ((net, translate(g, dx, dy)) for net, g in geometries)
                if not _permitted(shape, moved, material, stationary, block, barriers, clearance, board.rules, cfg):
                    continue
                out["feasible_improvements"] += 1
                out["candidates"].append({"at": [tx, ty, (angle + turn + 180) % 360 - 180], "turn_deg": turn,
                                          "travel_mm": distance, "after_mm": after,
                                          "edge_gap_mm": shape.distance(material.boundary),
                                          "courtyard_gap_mm": None if stationary.is_empty else shape.distance(stationary)})
    out["candidates"].sort(key=lambda c: (round(max(c["after_mm"]), 9), round(sum(c["after_mm"]), 9),
                                          round(c["travel_mm"], 9), c["turn_deg"], c["at"]))
    out["candidates"] = out["candidates"][:cfg["top"]]
    return out


def propose(board, rules):
    cfg = settings(rules)
    parts, pads, courts = _items(board)
    if set(cfg["movable"]) - set(parts):
        raise ValueError("unknown movable reference")
    pairs = _pairs(board, cfg, pads)
    material = placement._region(board.outlines + board.holes)
    grouped = group_members(board)
    return [_search(board, cfg, r, pairs[r], parts[r], pads[r], courts, material, grouped) for r in cfg["movable"]]


def _preview(board, proposal, candidate, target):
    """Edit exactly one footprint. KiCad stores pad and text angles in board coordinates."""
    fp = next(n for n in board.root.all("footprint") if placement._field(n, "reference") == proposal["ref"])
    changes = []

    def at(node, values):
        prev = node.get("at")
        coords = " ".join(f"{v:.9f}".rstrip("0").rstrip(".") for v in values)
        changes.append((prev.start, prev.end, f"(at {coords})"))

    at(fp, candidate["at"])
    if candidate["turn_deg"]:
        for child in fp.all("pad") + fp.all("property") + fp.all("fp_text"):
            original = child.nums("at")
            if original:
                angle = original[2] if len(original) > 2 else 0
                at(child, [*original[:2], (angle + candidate["turn_deg"]) % 360])
    # Invalidate cached zone polygons after moving the pads. No zone boundary is edited.
    for zone in board.root.all("zone"):
        for key in ("filled_polygon", "fill_segments"):
            changes.extend((child.start, child.end, "") for child in zone.all(key))
    content = board.text
    for start, end, replacement in sorted(changes, reverse=True):
        content = content[:start] + replacement + content[end:]
    target.parent.mkdir(parents=True)
    target.write_text(content, encoding="utf-8")
    copy_rules(board.path, target)
    saved = Board(str(target))
    def copper(b):
        return Counter(b.text[t.node.start:t.node.end] for t in b.tracks)
    if copper(board) != copper(saved):
        raise ValueError("unexpected track changes in preview")
    if [(t.uid, t.node.flag("locked")) for t in board.tracks] != [(t.uid, t.node.flag("locked")) for t in saved.tracks]:
        raise ValueError("unexpected lock changes in preview")
    pairs = [{"a": p["moving"], "b": p["target"], "max_mm": p["before_mm"]} for p in proposal["pads"]]
    measured = placement.assess(saved, {"pairs": pairs})
    if any(abs(row["distance_mm"] - expected) > 1e-7
           for row, expected in zip(measured["pairs"], candidate["after_mm"])):
        raise ValueError("unexpected pad positions in preview")
    candidate["pcb_sha256"] = digest(target)



def group_members(board):
    members = set()
    for key in ("group", "generated"):
        for node in board.root.all(key):
            for entry in node.all("members"):
                if any(not isinstance(x, str) for x in entry[1:]):
                    raise ValueError("unsupported group member representation")
                members.update(entry[1:])
    return members


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def execute(args):
    placement.require_geometry()
    root = Path(args.out_dir).absolute()
    source = Path(args.board).resolve()
    cfg_path = Path(args.config).resolve()
    try:
        root.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 2
    result = {"version": __version__, "status": "failed", "board": source.name,
              "requires_rerouting": True}
    try:
        inputs = [source, cfg_path, source.with_suffix(".kicad_pro"), source.with_suffix(".kicad_dru")]
        def hashes():
            return [digest(p) if p.is_file() else None for p in inputs]
        before = hashes()
        cfg = settings(read_json(cfg_path))
        board = Board(str(source))
        proposals = propose(board, cfg)
        count = 0
        for proposal in proposals:
            for candidate in proposal["candidates"]:
                count += 1
                target = Path("preview") / f"{count:03d}" / source.name
                _preview(board, proposal, candidate, root / target)
                candidate["preview"] = target.as_posix()
        if before != hashes():
            raise ValueError("source files changed during placement search")
        result.update(status="proposed" if count else "kept", proposals=proposals, preview_count=count,
                      inferred_pairs="pairs" not in cfg, pcb_sha256=before[0], config_sha256=before[1])
        return 0
    except (OSError, ValueError, BoardError, IndexError, TypeError, OverflowError, s.errors.GEOSException) as exc:
        result["error"] = str(exc)
        print(exc, file=sys.stderr)
        return 2
    finally:
        (root / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False,
                                                     allow_nan=False) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("board")
    ap.add_argument("-c", "--config", required=True)
    ap.add_argument("--out-dir", required=True, help="new directory for independent previews")
    args = ap.parse_args(argv)
    try:
        return execute(args)
    except (OSError, ValueError, BoardError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
