"""Check traces against an adjacent layer of saved KiCad zone fills."""
import argparse
import json
import math
import sys

from .board import Board, BoardError

EPS = 1e-9


def _fill(points):
    """KiCad connects the outer ring and holes by zero-width bridges."""
    import shapely as s
    raw = s.Polygon(points)
    filled = raw.buffer(0)
    if filled.is_empty or abs(filled.area - raw.area) > 1e-5:
        raise ValueError("cannot restore filled zone rings")
    return filled


def _drill(x, y, diameter):
    """Enclose the drill with 256 tangent sides, including axial tangents.

    A normal point buffer inscribes its chords in the circle and can leave
    apparent reference copper inside a hole. The outer approximation adds
    at most (sec(pi/256) - 1) times the radius at a vertex.
    """
    import shapely as s
    from shapely.affinity import rotate
    sides = 256
    ring = s.Point(x, y).buffer(diameter / (2 * math.cos(math.pi / sides)), quad_segs=sides // 4)
    return rotate(ring, 180 / sides, origin=(x, y))


def reference_copper(board, rule, errors):
    """Return the refilled adjacent copper minus all drills for audit and search."""
    import shapely as s
    layer, plane, net = rule["layer"], rule["plane"], rule["net"]
    if layer not in board.copper or plane not in board.copper or abs(
            board.copper.index(plane) - board.copper.index(layer)) != 1:
        errors.append(f"reference layers {layer} and {plane} must exist and be adjacent")
        return None
    zones = [_fill(p) for z in board.zones if z.net == net and not z.rule
             for p in z.fills.get(plane, [])]
    if not zones:
        errors.append(f"no filled {net} zone on {plane}")
        return None
    # Board records the larger diameter for an oval hole. Use it conservatively.
    holes = [_drill(p.x, p.y, p.drill) for p in board.pads if p.drill]
    holes += [_drill(*t.pts[0], t.drill) for t in board.tracks if t.via and t.drill]
    return s.union_all(zones).difference(s.union_all(holes))


def _reference(board, rule, errors):
    import shapely as s
    layer, net = rule["layer"], rule["net"]
    ground = reference_copper(board, rule, errors)
    if ground is None:
        return None
    by_net = {}
    lines = {n: [] for n in rule["nets"]}
    widths = {n: [] for n in rule["nets"]} if rule.get("cover_width") else None
    for signal in rule["nets"]:
        # KiCad can reorder segments on save. Stabilize sums and ties for the closest point.
        tracks = sorted((t for t in board.tracks if t.net == signal),
                        key=lambda t: (t.layer or "", t.pts, t.size))
        vias = sum(t.via for t in tracks)
        total = off = void = 0.0
        for t in tracks:
            if t.via:
                continue
            line = s.LineString(t.pts)
            total += line.length
            if t.layer == layer:
                lines[signal].append(line)
                if widths is not None:
                    widths[signal].append(t.size)
                void += line.difference(ground).length
            else:
                off += line.length
        percent = 100 * (1 - (off + void) / total) if total else None
        by_net[signal] = dict(percent=percent, vias=vias, off_layer_mm=off, void_mm=void, total_mm=total)
        if percent is None:
            errors.append(f"{signal}: no routed trace for reference check")
        elif rule["min_percent"] == 100 and off > EPS:
            errors.append(f"{signal}: {off:.8g} mm outside requested layer {layer}")
        elif percent + EPS < rule["min_percent"]:
            errors.append(f"{signal}: {net} coverage {percent:.8g}% < {rule['min_percent']}%")
    stats = {k: sum(item[k] for item in by_net.values())
             for k in ("vias", "off_layer_mm", "void_mm", "total_mm")}
    if stats["vias"] > rule["max_vias"]:
        errors.append(f"{rule['nets']}: {stats['vias']} vias > {rule['max_vias']}")
    length = stats["total_mm"]
    missed = stats["off_layer_mm"] + stats["void_mm"]
    if "margin_mm" in rule or widths is not None:
        from .return_path import inspect
        inspection = inspect(ground, lines, rule.get("margin_mm", 0), widths_by_net=widths)
        errors.extend(inspection["violations"])
        stats["reference_components"] = inspection["reference_components"]
        for n, detail in inspection["by_net"].items():
            by_net[n]["plane"] = detail
    return dict(stats, by_net=by_net, percent=100 * (1 - missed / length) if length else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", help="board saved after refilling zones in KiCad")
    parser.add_argument("--layer", required=True, help="signal layer, e.g. F.Cu")
    parser.add_argument("--plane", required=True, help="adjacent reference layer, e.g. In1.Cu")
    parser.add_argument("--reference", required=True, help="exact reference net name")
    parser.add_argument("--net", action="append", required=True, help="exact signal net name (repeatable)")
    parser.add_argument("--margin-mm", type=float, default=0.0,
                        help="minimum centreline distance from a plane edge, at least half the trace width")
    args = parser.parse_args(argv)
    try:
        from shapely import geos_version
        from shapely.errors import GEOSException
    except ImportError:
        parser.error("this check requires Shapely 2.x")
    if geos_version < (3, 10):
        parser.error("this check requires GEOS 3.10 or later")

    rule = dict(layer=args.layer, plane=args.plane, net=args.reference, nets=args.net,
                margin_mm=args.margin_mm, cover_width=True, min_percent=100, max_vias=0)
    try:
        if not math.isfinite(args.margin_mm) or args.margin_mm < 0:
            raise ValueError("--margin-mm must be finite and nonnegative")
        names = args.net + [args.reference]
        if not all(n.strip() for n in names) or len(set(names)) != len(names):
            raise ValueError("signal and reference nets must have distinct, nonempty names")
        board = Board(args.board)
        known = set(board.nets()) | {t.net for t in board.tracks}
        missing = set(args.net) - known
        if missing:
            raise ValueError(f"unknown signal nets: {sorted(missing)}")
        errors = []
        report = _reference(board, rule, errors)
        if report is None:
            raise ValueError(errors[0])
        print(json.dumps(dict(report, rule=rule, violations=errors), indent=2, allow_nan=False))
        return 1 if errors else 0
    except (BoardError, OSError, ValueError, GEOSException, TypeError, IndexError, KeyError, AttributeError) as e:
        print(json.dumps({"error": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
