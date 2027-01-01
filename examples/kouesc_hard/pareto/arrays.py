"""Generate finite through-via arrays on existing lands. Work on fresh copies only."""

import math, uuid
import numpy as np
import shapely as s
from kouroute import place
from kouroute.board import Track
from kouroute.current.model import PH, pins

# upper bounds on *additional* vias per land and bus width, in mm
PROFILES = {
    "base": (0, 0, 0, 0, 0, 0, 0),
    "sparse": (4, 2, 1, 1, 1, 1, 0),
    "spread": (9, 5, 3, 3, 3, 3, 0),
    "linked": (9, 5, 3, 3, 3, 3, 1.0),
    "rail": (12, 6, 1, 3, 3, 3, 1.5),
    "fan": (15, 7, 4, 4, 4, 4, 1.0),
    "compact": (15, 7, 4, 4, 4, 4, 1.0),
}


def via_sites(region, obstacles, holes, count, prefer_centre):
    if region.is_empty or not count:
        return []
    x, y, X, Y = region.bounds
    grid = (
        np.mgrid[
            math.ceil(x * 20) : math.floor(X * 20) + 1,
            math.ceil(y * 20) : math.floor(Y * 20) + 1,
        ]
        .reshape(2, -1)
        .T
        / 20
    )
    if not len(grid):
        return []
    ok = s.contains_xy(region, *grid.T)
    for obj, limit in obstacles:
        ok &= s.distance(obj, s.points(grid)) >= limit - 1e-9
    grid = grid[ok]
    if not len(grid):
        return []
    rad = np.linalg.norm(grid - np.array(region.centroid.coords[0]), axis=1)
    gap = np.full(len(grid), 10.0)
    for a in holes:
        if x - 4 < a[0] < X + 4 and y - 4 < a[1] < Y + 4:
            gap = np.minimum(gap, np.linalg.norm(grid - a, axis=1))
    added = []
    for _ in range(count):
        valid = gap >= 0.48 - 1e-9
        if not valid.any():
            break
        score = (-rad + 0.03 * gap) if prefer_centre else gap - 0.1 * rad
        pt = tuple(grid[np.where(valid, score, -np.inf).argmax()].tolist())
        added.append(pt)
        gap = np.minimum(gap, np.linalg.norm(grid - pt, axis=1))
    return added


def augment(board, profile):
    ret, feed, out, sh, gnd, high, bus = PROFILES[profile]
    if not ret:
        return []
    pads = {
        f"{p.ref}.{pad[1]}": q
        for p in place.parts(board)
        for pad, q in zip(p.node.all("pad"), p.pads)
    }

    def land(pin):
        q = pads[pin]
        return s.union_all([s.Polygon(poly) for ps in q.polys.values() for poly in ps])

    obs = []
    holes = []
    back = []
    for q in board.pads:
        for poly in q.polys.get("B.Cu", []):
            back.append((s.Polygon(poly), q.net, 0.31))
        for ps in q.polys.values():
            for poly in ps:
                obs.append((s.Polygon(poly), q.net, 0.34))
    for t in board.tracks:
        if t.via:
            holes.append(t.pts[0])
            back.append((s.Point(t.pts[0]), t.net, 0.535))
            obs.append((s.Point(t.pts[0]), t.net, 0.565))
        else:
            if t.layer == "B.Cu":
                back.append((s.LineString(t.pts), t.net, 0.31 + t.size / 2))
            obs.append((s.LineString(t.pts), t.net, 0.34 + t.size / 2))
    y = 125.6 if profile == "rail" else 125.4125
    if bus:
        obs.append(
            (s.LineString([(96.25, y), (103.75, y)]), "/VBAT_IN", bus / 2 + 0.34)
        )
    tree = s.STRtree([o[0] for o in obs])
    back_tree = s.STRtree([o[0] for o in back])
    additions = []

    def emit(pin, points, width, layer=None):
        net = pads[pin].net
        uid = str(uuid.uuid5(uuid.NAMESPACE_URL, repr((net, points, width, layer))))
        board.tracks.append(Track(net, points, width, layer, 0 if layer else 0.2, uid))
        additions.append(
            dict(pin=pin, net=net, points=points, layer=layer, width=width, uid=uid)
        )

    def array(pin, limit, overlap=None, extend=False):
        region = land(pin).buffer(
            (1.0 if profile == "fan" else 0.52)
            if extend and bus and profile != "rail"
            else -0.105
        )
        if overlap is not None:
            region = region.intersection(overlap.buffer(0.04))
        net = pads[pin].net
        constraints = [
            (obs[i][0], obs[i][2])
            for i in tree.query(region, "dwithin", distance=1.5)
            if obs[i][1] != net
        ]
        for z in additions:
            if z["layer"] and z["net"] != net:
                constraints.append((s.LineString(z["points"]), 0.54))
            if (
                not z["layer"]
                and z["net"] != net
                and region.distance(s.Point(z["points"][0])) < 0.6
            ):
                constraints.append((s.Point(z["points"][0]), 0.565))
        for xy in via_sites(region, constraints, holes, limit, profile == "compact"):
            if extend and bus and land(pin).distance(s.Point(xy)) > 0.06:
                # Connect to the nearest point just inside the shunt land.
                q = s.shortest_line(s.Point(xy), land(pin).buffer(-0.08))
                dest = tuple(round(v, 6) for v in q.coords[-1])
                if any(
                    back[i][1] != net and q.distance(back[i][0]) < back[i][2]
                    for i in back_tree.query(q, "dwithin", distance=1.5)
                ):
                    continue
                if any(
                    z["net"] != net
                    and q.distance(
                        s.LineString(z["points"])
                        if z["layer"]
                        else s.Point(z["points"][0])
                    )
                    < 0.54
                    for z in additions
                ):
                    continue
                emit(pin, [xy, dest], 0.40, "B.Cu")
            emit(pin, [xy], 0.45)
            holes.append(xy)

    array("TP2.1", ret)
    for i in range(10, 12):
        array(f"R{i}.1", feed, land("TP1.1"))
    for i in range(10, 14):
        array(f"R{i}.2", out)
    for p in PH:
        H, L, R, T = pins(p)
        array(R + ".1", sh, s.union_all([land(L + "." + i) for i in "123"]), True)
        array(R + ".2", gnd, extend=True)
        array(H + ".9", high)
    if bus:
        emit("R10.1", [(96.25, y), (103.75, y)], bus, "B.Cu")
    return additions
