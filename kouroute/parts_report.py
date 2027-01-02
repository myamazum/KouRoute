# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""JSON view of the existing part listing, with explicit XY pad-distance checks."""
import math
import sys
from collections import Counter, defaultdict

from .place import beside, listed_parts, part_value, single_pad_nets


def report(board, include_pads=False, checks=None):
    checks = {} if checks is None else checks
    if not isinstance(checks, dict) or set(checks) - {"pairs"}:
        raise ValueError("expected a JSON object with optional pairs")
    rules = checks.get("pairs", [])
    if not isinstance(rules, list):
        raise ValueError("pairs must be a list")
    components, by_pad, seen = [], defaultdict(list), set()
    parts = listed_parts(board)
    refs = Counter(p.ref for p in parts)
    for p in parts:
        row = dict(ref=p.ref, value=part_value(p), footprint=p.name, side="FB"[p.side],
                   center_mm=list(p.mid), size_mm=list(p.box), angle_deg=p.a % 360,
                   locked=p.node.flag("locked"), beside_board=beside(board, p),
                   pad_count=len(p.pads), drilled=any(q.drill for q in p.pads),
                   nets=sorted({q.net for q in p.pads if q.net}))
        pins = []
        for node, q in zip(p.node.all("pad"), p.pads):
            pin = dict(number=node[1], xy_mm=[q.x, q.y], net=q.net)
            pins.append(pin)
            if p.ref and node[1]:
                by_pad[p.ref + "." + node[1]].append((p, q))
        if include_pads:
            row["pads"] = pins
        components.append(row)

    def lookup(name):
        found = by_pad.get(name, [])
        if len(found) != 1 or refs[found[0][0].ref] != 1:
            raise ValueError("missing or ambiguous pad: " + name)
        return found[0]

    pairs = []
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - {"same_side"} != {"a", "b", "max_mm"}:
            raise ValueError("each pair requires a, b, max_mm and optional same_side")
        a, b, limit = rule["a"], rule["b"], rule["max_mm"]
        same = rule.get("same_side", False)
        if (any(not isinstance(n, str) or not n.strip() or "." not in n for n in (a, b))
                or type(limit) not in (int, float) or not 0 <= limit <= sys.float_info.max
                or type(same) is not bool):
            raise ValueError("expected exact pad names, a finite nonnegative max_mm and boolean same_side")
        key = frozenset((a, b))
        if len(key) != 2 or key in seen:
            raise ValueError("identical or duplicate pair")
        seen.add(key)
        pa, qa = lookup(a)
        pb, qb = lookup(b)
        distance = math.hypot(qa.x - qb.x, qa.y - qb.y)
        same_side = pa.side == pb.side
        pairs.append(dict(a=a, b=b, distance_mm=distance, max_mm=limit, same_side=same_side,
                          require_same_side=same, passed=distance <= limit + 1e-9 and (not same or same_side)))
    xs, ys = zip(*[v for o in board.outlines for v in o])
    return dict(bounds_mm=[min(xs), min(ys), max(xs), max(ys)], copper_layers=board.copper,
                parts=components, single_pad_nets=single_pad_nets(board), pairs=pairs)
