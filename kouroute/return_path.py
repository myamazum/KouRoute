"""Planar checks on a refilled reference layer. No cross-layer or impedance model."""
import math
import sys

import shapely as s

EPS = 1e-9  # mm


def _interval(a, b, radius):
    """Where on the x axis is distance to edge a-b strictly below radius?

    Intersect the axis with the two endpoint disks and the two parallel
    sides of their convex hull. This avoids polygonizing circles near slits.
    """
    (x, y), (u, v) = a, b
    if min(y, v) >= radius or max(y, v) <= -radius:
        return None
    hits = []
    for px, py in (a, b):
        if abs(py) < radius:
            half = math.sqrt((radius - abs(py)) * (radius + abs(py)))
            hits.extend((px - half, px + half))
    if v != y:
        dx, dy = u - x, v - y
        k = radius / math.hypot(dx, dy)
        for offset in (-k, k):
            t = -(y + offset * dx) / dy
            if 0 <= t <= 1:
                hits.append(x + t * dx - offset * dy)
    return (min(hits), max(hits)) if hits else None


def _near_edges(line, tree, margin):
    """Length of the covered line too close to any outer or inner boundary."""
    result = 0.0
    coords = list(line.coords)
    for a, b in zip(coords, coords[1:]):
        length = math.dist(a, b)
        if not length:
            continue
        dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length

        def local(x, y):
            # The trace segment runs from 0 to length on the local x axis.
            return ((x - a[0]) * dx + (y - a[1]) * dy,
                    (y - a[1]) * dx - (x - a[0]) * dy)

        spans = []
        for i in tree.query(s.LineString([a, b]), predicate="dwithin", distance=margin):
            p, q = tree.geometries[i].coords
            span = _interval(local(*p), local(*q), margin)
            if span:
                spans.append(span)
        end = 0.0
        for lo, hi in sorted(spans):
            result += max(0.0, min(length, hi) - max(end, lo))
            end = max(end, hi)
    return result


def inspect(reference_geometry, lines_by_net, margin_mm, *, widths_by_net=None):
    """Check a common filled component and isotropic clearance from its edges.

    Input lines are 2D trace centrelines on one signal layer in mm. The
    reference polygon(s) must already exclude holes. The margin includes
    endpoints. Violation length includes uncovered spans, counted once.
    Optional widths correspond one-to-one with the lines for each net.
    The closest approach to a plane edge and the least remaining clearance
    after accounting for width may occur on different trace segments.
    """
    if type(margin_mm) not in (float, int) or not 0 <= margin_mm <= sys.float_info.max:
        raise ValueError("margin_mm must be a nonnegative finite number")
    if widths_by_net is not None and (not isinstance(widths_by_net, dict) or
                                      widths_by_net.keys() != lines_by_net.keys()):
        raise ValueError("expected widths for exactly the nets being inspected")
    plane = reference_geometry
    if not plane.is_valid or (not plane.is_empty and plane.geom_type not in ("Polygon", "MultiPolygon")):
        raise ValueError("expected valid polygonal reference copper")
    polygons = [p for p in s.get_parts(plane) if not p.is_empty]
    copper = s.STRtree(polygons)
    edges = None
    errors, by_net = [], {}
    all_components = set()
    if not lines_by_net:
        errors.append("no signal nets for reference check")
    for net, lines in lines_by_net.items():
        components = set()
        total = covered = narrow = 0.0
        minimum = closest = limiting = None
        widths = None
        if widths_by_net is not None:
            widths = widths_by_net[net]
            if (not isinstance(widths, (list, tuple)) or len(widths) != len(lines) or
                    any(type(w) not in (float, int) or not 0 < w <= sys.float_info.max for w in widths)):
                raise ValueError(f"{net}: expected one positive finite width per line")
        for index, line in enumerate(lines):
            required = margin_mm if widths is None else max(margin_mm, widths[index] / 2)
            if line.geom_type == "LineString" and line.length == 0:
                continue
            if line.geom_type != "LineString" or line.has_z or not line.is_valid:
                raise ValueError(f"{net}: expected a valid 2D LineString")
            total += line.length
            for i in copper.query(line, predicate="intersects"):
                patch = polygons[i]
                for run in s.get_parts(line.intersection(patch)):
                    if not run.length:
                        continue
                    components.add(i)
                    all_components.add(i)
                    covered += run.length
                    gap = run.distance(patch.boundary)
                    nearest = minimum is None or gap < minimum
                    critical = widths is not None and (limiting is None or gap - required < limiting["slack_mm"])
                    if nearest or critical:
                        pair = [list(pt) for pt in s.shortest_line(run, patch.boundary).coords]
                    if nearest:
                        minimum = gap
                        closest = pair
                    if critical:
                        limiting = {"width_mm": widths[index], "required_mm": required,
                                    "available_mm": gap, "slack_mm": gap - required, "xy_mm": pair}
                    if gap + EPS < required:
                        if edges is None:
                            edges = s.STRtree([s.LineString([a, b]) for poly in polygons
                                               for ring in s.get_rings(poly)
                                               for a, b in zip(ring.coords, list(ring.coords)[1:])])
                        narrow += _near_edges(run, edges, required - EPS)
        missed = max(0.0, total - covered)
        if total <= EPS:
            errors.append(f"{net}: no trace on the requested signal layer")
        elif len(components) != 1:
            errors.append(f"{net}: trace spans {len(components)} reference components, expected one")
        if limiting is not None and limiting["slack_mm"] < -EPS:
            errors.append(f"{net}: plane margin {limiting['available_mm']:.8g} mm "
                          f"< {limiting['required_mm']:.8g} mm at trace width {limiting['width_mm']:.8g} mm")
        elif minimum is not None and minimum + EPS < margin_mm:
            errors.append(f"{net}: plane margin {minimum:.8g} mm < {margin_mm} mm")
        if missed > EPS:
            errors.append(f"{net}: {missed:.8g} mm outside filled reference copper")
            minimum = 0.0
            closest = None
        by_net[net] = {"total_mm": total, "uncovered_mm": missed,
                       "margin_violation_mm": min(total, missed + narrow),
                       "min_margin_mm": minimum, "closest_xy_mm": closest, "components": len(components)}
        if widths is not None:
            by_net[net]["limiting"] = limiting
    if len(all_components) > 1:
        errors.append("requested signal nets span %d reference components, expected one common region"
                      % len(all_components))
    return {"violations": errors, "by_net": by_net, "reference_components": len(all_components)}
