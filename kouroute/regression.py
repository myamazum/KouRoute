"""Compare refilled copies of a routed PCB, including neighbouring signals.

A reference percentage counts centreline over filled copper on the specified
adjacent layer. Each segment contributes to at most one mapping. Unmapped
layers count against coverage. The separate full-width test in flight_audit
is still needed to require continuous copper beneath an entire trace.
"""
import math
from itertools import combinations, product

from .flight_audit import EPS, _gap, _reference, _shapes
from .stats import net_stats


def _names(values, label, types=list):
    if (not isinstance(values, types) or
            any(not isinstance(n, str) or not n.strip() for n in values) or
            len(set(values)) != len(values)):
        raise ValueError(f"{label} must list distinct nonempty net names")
    return set(values)


def _copper_nets(board):
    names = {t.net for t in board.tracks}
    names.update(p.net for p in board.pads if not p.npth and p.polys)
    names.update(z.net for z in board.zones if not z.rule)
    names.update(n for _, n, p in board.drawings if p)
    return names


def validate(board, policy):
    """Check policy syntax and the original board before a routing trial."""
    if not isinstance(policy, dict) or set(policy) - {"watch", "separate_from", "protect_pairs", "reference"}:
        raise ValueError("expected comparison settings: watch, separate_from, protect_pairs, reference")
    if type(policy.get("protect_pairs", False)) is not bool:
        raise ValueError("protect_pairs must be boolean")
    watch = _names(policy.get("watch", []), "watch")
    other = _names(policy.get("separate_from", []), "separate_from")
    mapping = policy.get("reference", {})
    if not isinstance(mapping, dict) or ("reference" in policy and not mapping):
        raise ValueError("reference must map signal layers to reference layers")
    for layer, rule in mapping.items():
        if not isinstance(rule, dict) or set(rule) != {"layer", "net"}:
            raise ValueError("each reference needs layer and net")
        plane = rule["layer"]
        if (layer not in board.copper or plane not in board.copper or
                abs(board.copper.index(layer) - board.copper.index(plane)) != 1):
            raise ValueError("reference layers must exist and be adjacent")
        other.update(_names([rule["net"]], "reference"))
    if watch & other:
        raise ValueError("watched signals must differ from separation and reference nets")
    missing = (watch | other) - _copper_nets(board)
    if missing:
        raise ValueError(f"unknown comparison nets: {sorted(missing)}")


def _measure(board, nets, pairs, mapping, errors):
    stats = net_stats(board)
    data = {}
    for n in nets:
        row = stats.get(n, {})
        length = row.get("length_mm", 0)
        if length <= 0:
            errors.append(f"{n}: no routed trace to compare")
        data[n] = {"length_mm": length, "min_width_mm": row.get("min_width_mm"),
                   "vias": row.get("vias", 0), "coverage_percent": None}

    if mapping:
        # _reference normalizes by the entire net length, not just this layer.
        checks = [_reference(board, {"nets": nets, "layer": layer, "plane": r["layer"], "net": r["net"],
                                     "min_percent": 0, "max_vias": len(board.tracks)}, errors)
                  for layer, r in mapping.items()]
        if all(checks):
            for n in nets:
                if data[n]["length_mm"] > 0:
                    coverage = math.fsum(c["by_net"][n]["percent"] for c in checks)
                    data[n]["coverage_percent"] = min(100.0, max(0.0, coverage))

    shapes = {n: _shapes(board, {n}) for n in sorted({n for pair in pairs for n in pair})}
    for n, group in shapes.items():
        if not any(group.values()):
            errors.append(f"{n}: no copper to compare separation")
    gaps = [_gap(shapes[a], shapes[b]) for a, b in pairs]
    return data, gaps


def compare(base, candidate, changed, policy):
    """Report regressions against the original, without ranking by length.

    EPS (1e-9 mm or percentage points) tolerates geometry roundoff, not a
    routing-grid step. A pair with no common copper layer has gap None.
    Creating a previously absent same-layer exposure is a regression.
    """
    validate(base, policy)
    if base.copper != candidate.copper:
        raise ValueError("comparison requires identical layer stacks")
    nets = _names(changed, "changed", (list, tuple, set, frozenset))
    nets.update(policy.get("watch", []))
    mapping = policy.get("reference", {})
    other = sorted(policy.get("separate_from", []))
    if nets.intersection(other) or nets.intersection(r["net"] for r in mapping.values()):
        raise ValueError("changed signals must differ from separation and reference nets")
    if not nets or nets - _copper_nets(base):
        raise ValueError("comparison requires known signals")
    nets = sorted(nets)
    pairs = list(product(nets, other))
    if policy.get("protect_pairs", False):
        pairs.extend(combinations(nets, 2))

    errors, metrics = [], {"nets": {}, "gaps": []}
    before, after = [], []
    old, old_gaps = _measure(base, nets, pairs, mapping, before)
    new, new_gaps = _measure(candidate, nets, pairs, mapping, after)
    errors.extend("baseline " + e for e in dict.fromkeys(before))
    errors.extend("candidate " + e for e in dict.fromkeys(after))
    for n in nets:
        a, b = old[n], new[n]
        metrics["nets"][n] = {"before": a, "after": b}
        if b["vias"] > a["vias"]:
            errors.append(f"{n}: vias increased from {a['vias']} to {b['vias']}")
        for field in ("min_width_mm", "coverage_percent"):
            x, y = a[field], b[field]
            if x is not None and y is not None and y + EPS < x:
                errors.append(f"{n}: {field} decreased from {x:.10g} to {y:.10g}")
    for (a, b), (x, old_layer), (y, new_layer) in zip(pairs, old_gaps, new_gaps):
        metrics["gaps"].append({"a": a, "b": b, "before_mm": x, "after_mm": y,
                                "before_layer": old_layer, "after_layer": new_layer})
        if y is not None and x is None:
            errors.append(f"{a} to {b}: now share a copper layer ({new_layer})")
        elif y is not None and y + EPS < x:
            errors.append(f"{a} to {b}: gap decreased from {x:.10g} to {y:.10g} mm on {new_layer}")
    return {"violations": errors, "metrics": metrics}
