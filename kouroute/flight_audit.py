"""Geometric checks on a KiCad-refilled Board. All distances in mm.

Use Board's polygonal approximations to pads and arcs. Vias are modelled
as through vias. Reference checks use the trace centreline and, optionally,
its width over filled zones. They do not model return current or impedance.
"""
import math
import sys
from collections import defaultdict

from .reference import EPS, _fill, _reference
from .stats import net_stats


def validate(policy):
    """Validate the audit configuration independently of board and router."""
    def name(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("expected a nonempty net or layer name")

    def number(value, label, minimum=0, maximum=sys.float_info.max):
        if (type(value) not in (int, float) or not minimum <= value <= maximum
                or not math.isfinite(value)):
            raise ValueError(f"invalid {label}: {value!r}")

    def names(values):
        if not isinstance(values, list) or not values:
            raise ValueError("expected a nonempty list of exact net names")
        for value in values:
            name(value)
        if len(set(values)) != len(values):
            raise ValueError(f"duplicate net in {values!r}")

    fields = {"separation_mm": {"a", "b", "min"},
              "reference": {"nets", "layer", "plane", "net", "min_percent", "max_vias"}}
    if not isinstance(policy, dict):
        raise ValueError("audit must be an object")
    for key, value in policy.items():
        if key == "via_pad_gap_mm":
            number(value, key)
        elif key == "widths_mm":
            if not isinstance(value, dict) or not value:
                raise ValueError("widths_mm must map exact net names to minimum widths")
            for net, width in value.items():
                name(net)
                number(width, key)
                if width == 0:
                    raise ValueError("minimum width must be positive")
        elif key in fields:
            if not isinstance(value, list) or not value:
                raise ValueError(f"{key} must be a nonempty list of checks")
            for rule in value:
                optional = {"margin_mm", "cover_width"} if key == "reference" else set()
                if not isinstance(rule, dict) or set(rule) - optional != fields[key]:
                    raise ValueError(f"{key} requires {sorted(fields[key])}, optional {sorted(optional)}")
                if key == "separation_mm":
                    names(rule["a"])
                    names(rule["b"])
                    if set(rule["a"]).intersection(rule["b"]):
                        raise ValueError("separation_mm requires disjoint nets")
                    number(rule["min"], "minimum separation")
                else:
                    if type(rule.get("cover_width", False)) is not bool:
                        raise ValueError("cover_width must be a boolean")
                    if rule.get("cover_width") and rule["min_percent"] != 100:
                        raise ValueError("cover_width requires min_percent 100")
                    if "margin_mm" in rule:
                        number(rule["margin_mm"], "margin_mm")
                        if rule["min_percent"] != 100:
                            raise ValueError("margin_mm requires min_percent 100")
                    names(rule["nets"])
                    for k in ("layer", "plane", "net"):
                        name(rule[k])
                    if rule["net"] in rule["nets"] or rule["layer"] == rule["plane"]:
                        raise ValueError("reference must use a distinct net and layer")
                    number(rule["min_percent"], "min_percent", 0, 100)
                    if type(rule["max_vias"]) is not int or rule["max_vias"] < 0:
                        raise ValueError("max_vias must be a nonnegative integer")
        else:
            raise ValueError(f"unknown audit key {key!r}")


def _shapes(board, nets=None, kind=None, *, fills=True):
    """Group centrelines/points/polygons by layer and radius for exact offsets."""
    import shapely as s
    result = defaultdict(list)
    if kind != "smd":
        for t in board.tracks:
            if (kind == "via" and not t.via) or (nets is not None and t.net not in nets):
                continue
            if t.via:
                for layer in board.copper:
                    result[layer, t.size / 2].append(s.Point(t.pts[0]))
            else:
                result[t.layer, t.size / 2].append(s.LineString(t.pts))
    if kind != "via":
        for p in board.pads:
            if p.npth or (kind == "smd" and p.drill) or (nets is not None and p.net not in nets):
                continue
            for layer, polys in p.polys.items():
                result[layer, 0].extend(s.Polygon(poly) for poly in polys)
    if kind is None:
        for z in board.zones:
            if fills and not z.rule and z.net in nets:
                for layer, polys in z.fills.items():
                    result[layer, 0].extend(_fill(poly) for poly in polys)
        for layers, net, polys in board.drawings:
            if net in nets:
                for layer in layers:
                    result[layer, 0].extend(s.Polygon(poly) for poly in polys)
    return result


def _gap(a, b):
    """Smallest edge separation on common layers. Negative means overlap."""
    import shapely as s
    distances = []
    for (layer, radius), objects in a.items():
        tree = s.STRtree(objects)
        for (other, offset), targets in b.items():
            if other == layer and targets and objects:
                _, d = tree.query_nearest(targets, return_distance=True, all_matches=False)
                distances.append((float(d.min()) - radius - offset, layer))
    return min(distances, default=(None, None))


def outside_pads(board, lines):
    """Centreline lengths outside same-net pads, so pad entry style biases results less."""
    import shapely as s
    pads = defaultdict(list)
    for pad in board.pads:
        if not pad.npth:
            for layer, polys in pad.polys.items():
                pads[pad.net, layer].extend(s.Polygon(p).buffer(0) for p in polys)
    masks = {key: s.union_all(polys) for key, polys in pads.items()}
    lengths = defaultdict(float)
    for t in lines:
        line = s.LineString(t.pts)
        mask = masks.get((t.net, t.layer))
        lengths[t.net] += (line if mask is None else line.difference(mask)).length
    return dict(sorted(lengths.items()))


def audit(board, policy, *, fixed_only=False):
    """Return JSON-ready metrics and violations. No common layer means no same-layer gap."""
    validate(policy)
    errors = []
    lines = [t for t in board.tracks if not t.via]
    nets = net_stats(board)
    metrics = dict(total_mm=math.fsum(n["length_mm"] for n in nets.values()),
                   segments=len(lines), vias=len(board.tracks) - len(lines), net_stats=nets,
                   widths_mm={}, separation_mm=[], reference=[], via_pad_gap_mm=None)
    metrics["outside_by_net_mm"] = outside_pads(board, lines)
    metrics["outside_mm"] = sum(metrics["outside_by_net_mm"].values())
    known = {t.net for t in board.tracks} | {p.net for p in board.pads if p.polys and not p.npth}
    known.update(z.net for z in board.zones if not z.rule and any(z.fills.values()))
    known.update(n for _, n, p in board.drawings if p)
    requested = set(policy.get("widths_mm", {}))
    for rule in policy.get("reference", []):
        requested.update(rule["nets"] + [rule["net"]])
    for rule in policy.get("separation_mm", []):
        requested.update(rule["a"] + rule["b"])
    for name in sorted(requested - known):
        errors.append(f"unknown net or no copper: {name}")
    for net, target in policy.get("widths_mm", {}).items():
        width = nets.get(net, {}).get("min_width_mm")
        metrics["widths_mm"][net] = width
        if width is None:
            errors.append(f"{net}: no routed trace for width check")
        elif width + EPS < target:
            errors.append(f"{net}: minimum track width {width:.8g} < {target} mm")
    for rule in policy.get("separation_mm", []):
        d, layer = _gap(_shapes(board, rule["a"], fills=not fixed_only),
                        _shapes(board, rule["b"], fills=not fixed_only))
        metrics["separation_mm"].append(dict(min_mm=None if d is None else max(0.0, d), layer=layer))
        if d is not None and d + EPS < rule["min"]:
            errors.append(f"{rule['a']} to {rule['b']} on {layer}: gap {d:.8g} < {rule['min']} mm")
    if "via_pad_gap_mm" in policy:
        d, layer = _gap(_shapes(board, kind="via"), _shapes(board, kind="smd"))
        metrics["via_pad_gap_mm"] = None if d is None else max(0.0, d)
        if d is not None and d + EPS < policy["via_pad_gap_mm"]:
            errors.append(f"via to SMD on {layer}: gap {d:.8g} < {policy['via_pad_gap_mm']} mm")
    for rule in policy.get("reference", []):
        metrics["reference"].append(_reference(board, rule, errors))
    return {"violations": errors, "metrics": metrics}
