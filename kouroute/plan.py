"""Reviewable net scope, common KiCad input, and immutable board data."""
import re
import sys
from collections import Counter

from . import flight_audit
from .jsonio import read_json, unique as unique
from .reroute import grouped
from .sexpr import Node

KEYS = {"auto", "manual", "planes", "power", "grid_mm", "via_cost", "smooth", "audit"}


def load(path, board):
    data = read_json(path)
    check(data, board)
    return data


def check(data, board):
    if not isinstance(data, dict) or set(data) != KEYS:
        raise ValueError(f"plan requires exactly {sorted(KEYS)}")
    flight_audit.validate(data["audit"])
    for key in ("auto", "manual", "power"):
        ns = data[key]
        if (not isinstance(ns, list) or
                any(not isinstance(n, str) or not n or re.search(r"^-(?![0-9])|[\x00-\x20\s*?\[\],:!]", n) for n in ns)
                or len(ns) != len(set(ns))):
            raise ValueError(f"{key} must list unique literal KRT-compatible nets")
    auto, manual, power = (set(data[k]) for k in ("auto", "manual", "power"))
    nets = set(board.nets())
    if not auto or auto & manual or auto | manual != nets:
        raise ValueError(f"partition all nets once: missing {sorted(nets-auto-manual)}, "
                         f"extra {sorted((auto|manual)-nets)}, both {sorted(auto&manual)}")
    if not manual <= {t.net for t in board.tracks}:
        raise ValueError("manual nets require existing tracks or vias")
    widths = data["audit"].get("widths_mm", {})
    if not power <= auto.intersection(widths):
        raise ValueError("every power net must be automatic with a width in audit.widths_mm")
    required = set(widths)
    for rule in data["audit"].get("separation_mm", []):
        required.update(rule["a"] + rule["b"])
    for rule in data["audit"].get("reference", []):
        required.update(rule["nets"] + [rule["net"]])
        if (rule["layer"] not in board.copper or rule["plane"] not in board.copper or
                abs(board.copper.index(rule["layer"]) - board.copper.index(rule["plane"])) != 1):
            raise ValueError("reference layers must be present and adjacent")
    if required - nets:
        raise ValueError(f"unknown audit nets {sorted(required-nets)}")
    planes = data["planes"]
    if (not isinstance(planes, dict) or not set(planes) <= power or
            any(lay not in board.copper[1:-1] for lay in planes.values()) or
            len(set(planes.values())) != len(planes)):
        raise ValueError("assign at most one power net to each inner plane")
    for n, layer in planes.items():
        if any(not z.rule and layer in z.layers and z.net != n for z in board.zones):
            raise ValueError(f"conflicting zone on {layer}")
    for rule in data["audit"].get("reference", []):
        if not (planes.get(rule["net"]) == rule["plane"] or any(
                not z.rule and rule["plane"] in z.layers and z.net == rule["net"] for z in board.zones)):
            raise ValueError(f"missing reference zone for {rule['net']} on {rule['plane']}")
    if type(data["smooth"]) is not bool or type(data["via_cost"]) is not int or data["via_cost"] < 1:
        raise ValueError("expected boolean smooth and positive integer via_cost")
    grid = data["grid_mm"]
    if type(grid) not in (int, float) or not 0 < grid <= sys.float_info.max:
        raise ValueError("expected positive grid_mm")
    from .krt import check_geometry
    check_geometry()
    import shapely as s
    # Edge.Cuts uses nesting parity. Union(outlines) - union(holes) loses
    # board islands inside cutouts. Crossing rings must not be auto-repaired.
    surface = s.Polygon()
    for loop in board.outlines + board.holes:
        ring = s.Polygon(loop)
        if not ring.is_valid or ring.is_empty or ring.boundary.intersects(surface.boundary):
            raise ValueError("invalid or intersecting board outlines")
        surface = surface.symmetric_difference(ring)
    if not surface.is_valid or surface.is_empty:
        raise ValueError("invalid board outline")
    s.prepare(surface)
    for pad in board.pads:
        if not surface.covers(s.Point(pad.x, pad.y)):
            raise ValueError(f"pad centre outside board material: {pad.net} at {pad.x}, {pad.y}")
    if not board.rules.found:
        raise ValueError("the original .kicad_pro is required")


def lock(board, destination, *, editable=()):
    """Protect initial copper. Only explicitly editable, originally unlocked items stay free."""
    text = board.text
    for t in sorted(board.tracks, key=lambda x: x.node.start, reverse=True):
        if t.node.flag("locked") or t.uid in editable:
            continue
        old = t.node.get("locked")
        begin, end = (old.start, old.end) if old else (t.node.end - 1, t.node.end - 1)
        text = text[:begin] + " (locked yes)" + text[end:]
    destination.write_text(text, encoding="utf-8")


def _signature(t):
    # Compare geometry in either travel direction. Keep the actual arc
    # midpoint, not just its polyline, as well as non-geometric attributes
    # such as zone layer connections, solder mask and via tenting.
    node = t.node
    kind = node[0] if node is not None else ("via" if t.via else "segment")
    attrs = ()
    if node is not None:
        geometry = {"at", "start", "end", "width", "size", "drill", "layer", "net", "locked", "uuid", "tstamp"}
        attrs = tuple(_key(v) for v in node[1:] if not (
            isinstance(v, Node) and v[0] in geometry or v == "locked"))
    return t.net, t.layer, t.size, t.drill, min(tuple(t.pts), tuple(reversed(t.pts))), kind, attrs


def _key(node):
    if not isinstance(node, Node):
        return node
    # New zones and legacy footprint fields receive fresh UUIDs on each import.
    omit = {"filled_polygon", "fill_segments", "uuid"} if node[0] == "zone" else (
        {"uuid"} if node[0] == "property" else set())
    return tuple(_key(v) for v in node if not (isinstance(v, Node) and v[0] in omit))


def _structure(board):
    """KiCad-canonical S-expressions, ignoring track order and recalculated zone fills."""
    return Counter(_key(v) for v in board.root[1:] if isinstance(v, Node)
                   and v[0] not in ("segment", "arc", "via", "generator", "generator_version"))


def _uniform_via(t):
    n = t.node
    return (n is not None and 0 < t.drill < t.size and n.nums("size") and n.nums("drill")
            and list(n.get("layers") or [])[1:] == ["F.Cu", "B.Cu"]
            and not any(n.flag(flag) for flag in ("blind", "micro", "buried", "remove_unused_layers"))
            and n.get("padstack") is None)


def verify_start(raw, saved):
    """Validate the original copper before using KiCad's refilled copy as a baseline."""
    if any(not t.node.flag("locked") for t in saved.tracks):
        raise ValueError("KiCad did not preserve track locks")
    if Counter(map(_signature, raw.tracks)) != Counter(map(_signature, saved.tracks)):
        raise ValueError("KiCad changed existing copper while preparing the board")
    if _group_members(raw) != _group_members(saved):
        raise ValueError("KiCad changed grouped copper while preparing the board")


def _group_members(board):
    """Group and length-tuning records refer to tracks by their IDs."""
    ids = grouped(board)
    return Counter((t.uid, _signature(t)) for t in board.tracks if t.uid in ids)


def invariant(base, candidate, data):
    errors = []
    if _structure(base) != _structure(candidate):
        errors.append("non-routing board data changed (placement, pads, zones, outline or setup)")
    if any(t.via and not _uniform_via(t) for t in candidate.tracks):
        errors.append("only uniform through vias supported")
    old = Counter(_signature(t) for t in base.tracks)
    locked = Counter(_signature(t) for t in candidate.tracks if t.node is not None and t.node.flag("locked"))
    if old - locked:
        errors.append("existing copper moved, unlocked, resized, modified or deleted")
    if _group_members(base) != _group_members(candidate):
        errors.append("group or tuning pattern members changed")
    extra = Counter(_signature(t) for t in candidate.tracks) - old
    for net, layer, *_ in extra:
        if net not in data["auto"]:
            errors.append(f"added copper on unapproved net {net}")
        if layer in data["planes"].values():
            errors.append(f"track on reserved plane {layer}")
    return sorted(set(errors))
