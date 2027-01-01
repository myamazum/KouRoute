"""Geometric loop proxy from actual pads, copper, barrels and the filled planes."""

import heapq
import math
from collections import defaultdict
from itertools import pairwise

import numpy as np
import shapely as s

from kouroute.flight_audit import outside_pads
from kouroute.loop_search import nm, signed_sum
from kouroute.reference import _fill


def xy(q):
    return (round(q.x, 6), round(q.y, 6))


def pt(a):
    return tuple(round(float(x), 6) for x in a)


def distance(a, b):
    return math.dist(a, b)


def centerline(b, net, layer):
    polys = [
        _fill(poly)
        for z in b.zones
        if z.net == net and not z.rule
        for poly in z.fills.get(layer, [])
    ]
    assert polys, net
    return s.union_all(polys)


def plane_path(plane, b, start, end, pitch=0.05):
    # Choose a repeatable path on the refilled plane. Only the two via ports
    # themselves are referenced at the drill centre.
    a, z = pt(start), pt(end)
    if a == z:
        return [a]
    for margin in (1.8, 4.0, 10.0):
        x0, y0 = np.minimum(a, z) - margin
        x1, y1 = np.maximum(a, z) + margin
        boundary = s.box(x0, y0, x1, y1)
        holes = [
            s.Point(t.pts[0]).buffer(t.drill / 2 + 0.001, quad_segs=24)
            for t in b.tracks
            if t.via
            and pt(t.pts[0]) not in (a, z)
            and boundary.intersects(s.Point(t.pts[0]))
        ]
        region = plane.intersection(boundary).difference(s.union_all(holes))
        s.prepare(region)

        def clear(p, q, region=region):
            return region.covers(s.LineString([p, q]))

        if clear(a, z):
            return [a, z]
        if not region.covers(s.Point(a)) or not region.covers(s.Point(z)):
            raise ValueError(("plane port outside fill", a, z))
        # All neighbour segments are contained since a pixel is further than
        # half a diagonal from the boundary. Verify every shortcut as well.
        x = np.arange(x0, x1, pitch)
        y = np.arange(y0, y1, pitch)
        ok = s.contains_xy(region.buffer(-pitch * 0.72), x[None, :], y[:, None])

        def index(p, x0=x0, y0=y0):
            return (round((p[0] - x0) / pitch), round((p[1] - y0) / pitch))

        src, goal = index(a), index(z)

        def pos(p, x=x, y=y):
            return (float(x[p[0]]), float(y[p[1]]))

        if not ok[src[1], src[0]] or not ok[goal[1], goal[0]]:
            continue
        heap = [(0, 0, src)]
        best = {src: 0}
        prev = {}
        while heap:
            _, cost, p = heapq.heappop(heap)
            if cost > best[p]:
                continue
            if p == goal:
                break
            for dx, dy in (
                (0, 1),
                (0, -1),
                (1, 0),
                (-1, 0),
                (1, 1),
                (-1, 1),
                (1, -1),
                (-1, -1),
            ):
                i, j = q = (p[0] + dx, p[1] + dy)
                if not (0 <= i < len(x) and 0 <= j < len(y)) or not ok[j, i]:
                    continue
                v = cost + math.hypot(dx, dy)
                if v < best.get(q, math.inf):
                    prev[q] = p
                    best[q] = v
                    heapq.heappush(heap, (v + distance(q, goal), v, q))
        if goal not in best:
            continue
        path = [z]
        p = goal
        while p != src:
            path.append(pt(pos(p)))
            p = prev[p]
        path.extend([pt(pos(src)), a])
        line = [a]
        while line[-1] != z:
            k = next((k for k, t in enumerate(path[:-1]) if clear(line[-1], t)), None)
            if k is None:
                break
            line.append(path[k])
            path = path[: k + 1]
        if line[-1] != z:
            continue
        assert region.covers(s.LineString(line))
        return line
    raise ValueError(("no path in fill", a, z))


def polygon_metrics(points):
    line = s.LineString(points)
    assert points[0] == points[-1]
    # Sum unsigned face areas with winding multiplicity so opposite lobes
    # do not cancel in multisurface projections.
    faces = s.get_parts(s.polygonize(s.get_parts(s.node(line))))
    tot = 0
    oriented = 0
    for face in faces:
        p = face.representative_point()
        x, y = p.x, p.y
        wind = 0
        for (u, v), (U, V) in pairwise(points):
            if (v <= y < V or V <= y < v) and u + (y - v) * (U - u) / (V - v) > x:
                wind += 1 if V > v else -1
        tot += abs(wind) * face.area
        oriented += wind * face.area
    signed = signed_sum([nm(p) for p in points]) / (2 * 10**12)
    assert abs(oriented - signed) < 1e-6, (oriented, signed)
    return {
        "area_mm2": round(tot, 9),
        "signed_mm2": signed,
        "abs_signed_mm2": abs(signed),
        "faces": len(faces),
        "perimeter_xy_mm": line.length,
    }


def loops(b, meta, paths=None, pitch=0.05):
    ground = centerline(b, "GND", "In1.Cu")
    supply = centerline(b, "VBAT", "In4.Cu")
    out = {}
    for n, t in meta.items():
        g = plane_path(ground, b, t["after"][-1], t["cap"][0], pitch)
        v = plane_path(supply, b, t["cap"][-1], t["before"][0], pitch)
        tail = [
            pt(p)
            for p in t["post"] + t["after"] + g + t["cap"] + v + t["before"] + t["pre"]
        ]
        var = [pt(p) for p in (paths[n] if paths else [t["pre"][-1], t["post"][0]])]
        ring = var + tail
        assert var[0] == tail[-1] and var[-1] == tail[0]
        out[n] = dict(
            **polygon_metrics(ring),
            ground=g,
            supply=v,
            tail=tail,
            variable=var,
            parts=[t[k] for k in "hlrc"],
            leg_mm=s.LineString(var).length,
            fet_mm=s.LineString(t["pre"] + var + t["post"]).length,
            plane_mm=sum(s.LineString(p).length if len(p) > 1 else 0 for p in (g, v)),
        )
    return out


def board_stats(b):
    tracks = [t for t in b.tracks if not t.via]
    d = defaultdict(float)
    for t in tracks:
        d[t.net] += s.LineString(t.pts).length
    out = outside_pads(b, tracks)
    return {
        "traces": len(tracks),
        "vias": len(b.tracks) - len(tracks),
        "total_mm": math.fsum(d.values()),
        "outside_mm": math.fsum(out.values()),
        "by_net": d,
        "outside_by_net": out,
    }


def width(b, ref):
    result = {}

    def key(a, b):
        return tuple(sorted((pt(a), pt(b))))

    holes = [(s.Point(t.pts[0]), t.drill / 2) for t in b.tracks if t.via] + [
        (s.Point(q.x, q.y), q.drill / 2) for q in b.pads if q.drill
    ]
    for n, pts in ref.items():
        required = {key(a, c) for a, c in pairwise(pts)}
        subset = [
            t
            for t in b.tracks
            if t.layer == "F.Cu" and t.net == n and key(*t.pts) in required
        ]
        assert len(subset) == len(required) == len({key(*t.pts) for t in subset}), n
        if any(t.size != 2 for t in subset):
            raise ValueError(f"{n}: non-2 mm trunk segment")
        w = 2.0
        line = s.LineString(pts)
        gap = min(line.distance(o) - r - w / 2 for o, r in holes)
        npth = min(
            line.distance(s.Point(q.x, q.y)) - q.drill / 2 - w / 2
            for q in b.pads
            if q.npth
        )
        result[n] = {
            "width_mm": w,
            "length_mm": line.length,
            "hole_gap_mm": gap,
            "npth_gap_mm": npth,
            "segments": len(subset),
        }
    return result
