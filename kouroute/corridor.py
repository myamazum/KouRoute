"""Whole-segment constraints for single-layer repairs on a KiCad-refilled PCB.

All values are millimetres. The fill is a snapshot. Refill and check the complete
candidate, including the component count of every reference net, after routing.
"""
import math
from collections import defaultdict

import numpy as np
import shapely as s

from . import flight_audit, regression
from .flight_audit import EPS, _gap, _shapes
from .reference import reference_copper
from .placement import _region


def _edges(region):
    rings = s.get_rings(s.get_parts(region))
    xy, index = s.get_coordinates(rings, return_index=True)
    same_ring = index[1:] == index[:-1]
    return s.linestrings(np.stack((xy[:-1][same_ring], xy[1:][same_ring]), axis=1))


class _Surface:
    """A segment stays in a patch if it starts inside and avoids every boundary."""

    def __init__(self, region, margin):
        if region.is_empty or not region.is_valid or region.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError("expected valid polygonal copper or board material")
        s.prepare(region)
        self.region = region
        self.tree = s.STRtree(_edges(region))
        if not math.isfinite(margin) or margin <= EPS:
            raise ValueError("invalid surface margin")
        # dwithin includes equality. Accept a trace just at the audit tolerance.
        self.distance = math.nextafter(margin - EPS, 0)

    def contains(self, start, lines):
        valid = s.contains_xy(self.region, start[:, 0], start[:, 1])
        # Distances include segment interiors and end caps, even on a short
        # diagonal near the corner of a cutout. Never sample along the trace.
        ix, _ = self.tree.query(lines, predicate="dwithin", distance=self.distance)
        valid[ix] = False
        return valid


def _minimums(board, net, layer, audit, guards):
    """Minimum gaps to other nets, including measured pairwise distances."""
    limits = defaultdict(float)
    for rule in audit.get("separation_mm", []):
        for a, b in (("a", "b"), ("b", "a")):
            if net in rule[a]:
                for name in rule[b]:
                    limits[name] = max(limits[name], rule["min"])
    watch = set(guards.get("separate_from", []))
    if guards.get("protect_pairs", False):
        watch.update(guards.get("watch", []))
    source = _shapes(board, {net})
    for other in sorted(watch - {net}):
        opposite = _shapes(board, {other})
        gap, _ = _gap(source, opposite)
        if gap is None and any(face == layer and objects for (face, _), objects in opposite.items()):
            raise ValueError(f"{net} and {other} would newly share {layer}")
        if gap is not None:
            limits[other] = max(limits[other], gap)
    return limits


def _obstacles(board, net, layer, audit, guards):
    """Yield geometry and effective obstacle radius before adding the trace radius."""
    rules = board.rules
    limits = _minimums(board, net, layer, audit, guards)

    def clearance_for(name):
        value = rules.sizes(name)[1]
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"invalid clearance for {name}")
        return value

    if any(not math.isfinite(gap) or gap < 0 for gap in (rules.edge, rules.hole, rules.min_clearance)):
        raise ValueError("invalid project clearance")
    common = max(rules.min_clearance, clearance_for(net))
    for other in sorted(regression._copper_nets(board) - {net}):
        clearance = max(common, clearance_for(other), limits[other])
        for (face, radius), shapes in _shapes(board, {other}).items():
            if face == layer:
                for shape in shapes:
                    yield shape, radius + clearance
    for pad in board.pads:
        if pad.drill and (pad.npth or pad.net != net):
            gap = max(common, rules.hole) if pad.npth else rules.hole
            yield s.Point(pad.x, pad.y), gap + pad.drill / 2
    for t in board.tracks:
        if t.via and t.net != net:
            yield s.Point(t.pts[0]), rules.hole + t.drill / 2
    for z in board.zones:
        if z.keep_tracks and layer in z.layers:
            yield _region(z.outline), 0


class Corridor:
    """Check possible centreline edges against full-width reference and fixed copper."""

    def __init__(self, board, net, layer, width, audit, guards):
        flight_audit.validate(audit)
        regression.validate(board, guards)
        if (type(width) not in (float, int) or not math.isfinite(width) or width <= 2 * EPS or
                width + EPS < audit.get("widths_mm", {}).get(net, 0)):
            raise ValueError("invalid trace width or narrower than the specified minimum")
        if layer not in board.copper:
            raise ValueError("unknown routing layer")
        rules = [r for r in audit.get("reference", []) if net in r["nets"]]
        self.plane = None
        if rules:
            if len(rules) != 1 or rules[0]["layer"] != layer or not rules[0].get("cover_width"):
                raise ValueError("expected one full-width reference rule for this signal and layer")
            errors = []
            ground = reference_copper(board, rules[0], errors)
            if errors:
                raise ValueError(errors[0])
            self.plane = _Surface(ground, max(width / 2, rules[0].get("margin_mm", 0)))
        self.material = _Surface(_region(board.outlines + board.holes), width / 2 + board.rules.edge)
        items = list(_obstacles(board, net, layer, audit, guards))
        self.objects = np.asarray([g for g, _ in items], dtype=object)
        self.offsets = np.asarray([r + width / 2 for _, r in items])
        if not s.is_valid(self.objects).all() or not np.isfinite(self.offsets).all():
            raise ValueError("invalid obstacle geometry or clearance")
        # Bounding boxes are only a spatial filter. Test the exact distance
        # against the original points, lines and polygons, without buffering.
        x, y, xx, yy = s.bounds(self.objects).T
        r = self.offsets
        self.tree = s.STRtree(s.box(x - r, y - r, xx + r, yy + r))

    def _check(self, a, b, plane_only):
        a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        if (a.shape != b.shape or a.ndim != 2 or a.shape[1] != 2 or
                not np.isfinite(a).all() or not np.isfinite(b).all()):
            raise ValueError("expected two arrays of finite XY endpoints")
        # Batch spatial joins to bound memory on fine grids and dense boards.
        if len(a) > 4096:
            return np.concatenate([self._check(a[i:i+4096], b[i:i+4096], plane_only)
                                   for i in range(0, len(a), 4096)])
        lines = s.linestrings(np.stack((a, b), axis=1))
        point = np.all(a == b, axis=1)
        if point.any():
            lines[point] = s.points(a[point])
        valid = self.plane.contains(a, lines) if self.plane else np.ones(len(a), dtype=bool)
        if plane_only:
            return valid
        valid &= self.material.contains(a, lines)
        ix, j = self.tree.query(lines)
        conflict = s.distance(lines[ix], self.objects[j]) + EPS < self.offsets[j]
        valid[ix[conflict]] = False
        return valid

    def valid_many(self, a, b):
        """Boolean vector for rows of two N x 2 arrays. Zero length checks a point."""
        return self._check(a, b, False)

    def valid(self, a, b):
        return bool(self.valid_many([a], [b])[0])

    def plane_valid(self, a, b):
        return bool(self._check([a], [b], True)[0])
