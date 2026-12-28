"""Wide copper for nets that carry a high current: a strip from pad to pad on one layer, drawn as a zone.

The strip follows the cheapest way on a 0.1 mm grid.  A cell costs more the less room there is around it, so the strip
stays as wide as asked where it can, and gets narrower only where parts leave no other way.
"""
import heapq
import math

import numpy as np

from . import geometry as G
from .config import matches
from .export_grid import WIDE, Grid

CELL, NARROW, NEAR_PAD = 0.1, 0.3, 1.0              # mm: grid; the least width worth drawing; so close to its own pads, width does not count


def nodes(everything, rule, nets):
    """{net: [(part, its pads on the net), ...]} for the parts that a strip has to join"""
    out = {}
    for p in everything:
        if matches(p.ref, rule["parts"]):
            for n in {q.net for q in p.pads if q.net and matches(q.net, rule["nets"])} & nets:
                out.setdefault(n, []).append((p, [q for q in p.pads if q.net == n]))
    return {n: v for n, v in sorted(out.items()) if len(v) > 1}


def strips(b, everything, cfg):
    """-> [dict(net, layer, outline, width: narrowest place, length, joined: did it reach every part), ...]"""
    xs, ys = zip(*[q for poly in b.outlines for q in poly])
    gr, out = Grid(min(xs), min(ys), max(xs), max(ys), CELL), []
    for rule in cfg["place"]["wide"]:
        side = "F.Cu" if rule.get("side", "F") == "F" else "B.Cu"
        wanted, gap = float(rule["width"]), float(rule.get("clearance", 0.2))
        todo = nodes(everything, rule, {q.net for p in everything for q in p.pads})
        levels = [r for r in (wanted / 2 * (1 - k / 7) for k in range(8)) if r >= NARROW / 2]
        room, best = obstacles(b, everything, gr, side, levels, gap, cfg, set(todo)), None
        order = sorted(todo, key=lambda n: (length(todo[n]), n))
        for _ in range(4):                          # whoever got too little goes first the next time
            done = lay(gr, side, wanted, gap, levels, room, todo, order)
            bad = [s["net"] for s in done if not s["joined"] or s["width"] < wanted - 0.05]
            score = (sum(not s["joined"] for s in done), sum(wanted - s["width"] for s in done))
            if best is None or score < best[0]:
                best = score, done
            new = bad + [n for n in order if n not in bad]
            if not bad or new == order:
                break
            order = new
        out += best[1]
    return out


def length(members):
    pts = [(ps[0].x, ps[0].y) for _, ps in members]
    return sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))


def hole_gap(cfg, gap):
    """From an unplated hole, such as one for a screw"""
    return max(gap, 0.35 if cfg["npth_clearance_mm"] is None else float(cfg["npth_clearance_mm"]))


def obstacles(b, everything, gr, side, levels, gap, cfg, nets):
    """What is in the way of a strip, for every half width: for all nets, and {net: what is in the way of all others}"""
    edge = np.ones((gr.ny, gr.nx), bool)
    for poly in b.outlines:
        j, i, m = gr.mask(poly)
        edge[j:j + m.shape[0], i:i + m.shape[1]] &= ~m
    common, own = [], {n: [] for n in nets}
    for r in levels:
        a = edge.copy()
        for poly in b.outlines + b.holes:
            gr.near_line(a, poly, r + 0.25)
        common.append(a)
    for p in everything:
        for q in p.pads:
            for poly in q.polys.get(side, []) or ([G.circle(q.x, q.y, q.drill / 2)] if q.drill else []):
                for k, r in enumerate(levels):
                    j, i, m = gr.mask(poly, r + (hole_gap(cfg, gap) if q.npth else gap))
                    if q.net in own and not q.npth:
                        own[q.net].append((k, j, i, m))
                    else:
                        common[k][j:j + m.shape[0], i:i + m.shape[1]] |= m
    return common, own


def lay(gr, side, wanted, gap, levels, room, todo, order):
    """Draw the strips one after the other, each one around those before it"""
    common, own = room
    made, taken = [], [a.copy() for a in common]
    for net in order:
        radius = np.zeros((gr.ny, gr.nx), np.float32)
        free = [a.copy() for a in taken]
        for n, stamps in own.items():
            for k, j, i, m in stamps if n != net else []:
                free[k][j:j + m.shape[0], i:i + m.shape[1]] |= m
        for r, a in reversed(list(zip(levels, free))):
            radius[~a] = r
        s = join(gr, radius, wanted / 2, todo[net], side)
        s.update(net=net, layer=side, asked=wanted, clearance=gap)
        mask = s.pop("mask")
        s["outline"] = contour(gr, mask) if mask.any() else []
        for r, a in zip(levels, taken):
            a |= spread(mask, (r + gap) / CELL)
        made.append(s)
    return made


def spread(mask, r):
    """Cells within r cells of the mask"""
    whole, k = mask.copy(), int(math.ceil(r))
    if not mask.any():
        return whole
    js, is_ = np.nonzero(mask.any(1))[0], np.nonzero(mask.any(0))[0]
    part = slice(max(js[0] - k, 0), js[-1] + k + 1), slice(max(is_[0] - k, 0), is_[-1] + k + 1)
    mask, out = mask[part], whole[part]             # only where something can change
    ny, nx = mask.shape
    for dj in range(-k, k + 1):
        w = int(math.sqrt(max(r * r - dj * dj, 0)))
        if dj * dj > r * r:
            continue
        row = np.zeros((ny, nx + 1), np.int32)
        src = np.zeros_like(mask)
        src[max(dj, 0):ny + min(dj, 0)] = mask[max(-dj, 0):ny - max(dj, 0)]
        row[:, 1:] = np.cumsum(src, axis=1)
        lo, hi = np.maximum(np.arange(nx) - w, 0), np.minimum(np.arange(nx) + w + 1, nx)
        out |= row[:, hi] > row[:, lo]
    return whole


def join(gr, radius, full, members, side):
    """Grow a tree over the members, each time by the cheapest way to one that is not in it yet"""
    pads = []
    for _, ps in members:
        c = set()
        for q in ps:
            for poly in q.polys.get(side, []):
                j, i, m = gr.mask(poly)
                c |= {(int(y) + j, int(x) + i) for y, x in zip(*np.nonzero(m))}
        pads.append(c)
    own = np.zeros(radius.shape, bool)
    for c in pads:
        for j, i in c:
            own[j, i] = True
    close = spread(own, NEAR_PAD / CELL)
    mask, inside, left, narrow, total = own.copy(), set(pads[0]), set(range(1, len(pads))), 2 * full, 0.0
    price = np.where(radius > 0, (full / np.maximum(radius, 1e-3)) ** 3, np.inf)
    price[own] = 1.0
    price = price.tolist()
    ny, nx = radius.shape
    while left:
        goal = {c: k for k in left for c in pads[k]}
        dist, back, heap, end = dict.fromkeys(inside, 0.0), {}, [(0.0, c) for c in inside], None
        while heap:
            d, c = heapq.heappop(heap)
            if d > dist[c]:
                continue
            if c in goal:
                end = c
                break
            j, i = c
            for dj, di, w in ((0, 1, 1), (1, 0, 1), (0, -1, 1), (-1, 0, 1), (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)):
                y, x = j + dj, i + di
                if 0 <= y < ny and 0 <= x < nx:
                    e = d + w * price[y][x]
                    if e < dist.get((y, x), 1e17):
                        dist[y, x], back[y, x] = e, c
                        heapq.heappush(heap, (e, (y, x)))
        if end is None:
            return dict(mask=mask, width=0.0, length=round(total, 1), joined=False)
        way = [end]
        while way[-1] in back:
            way.append(back[way[-1]])
        for p, q in zip(way, way[1:]):
            total += math.hypot(p[0] - q[0], p[1] - q[1]) * CELL
        for j, i in way:
            if radius[j, i] > 0:
                if not close[j, i]:
                    narrow = min(narrow, 2 * float(radius[j, i]))
                r = float(radius[j, i]) / CELL
                k = int(r)
                y, x = np.ogrid[max(j - k, 0):min(j + k + 1, ny), max(i - k, 0):min(i + k + 1, nx)]
                mask[max(j - k, 0):min(j + k + 1, ny), max(i - k, 0):min(i + k + 1, nx)] |= (y - j) ** 2 + (x - i) ** 2 <= r * r
        k = goal[end]
        left.discard(k)
        inside |= pads[k] | set(way)
    return dict(mask=mask, width=round(narrow, 2), length=round(total, 1), joined=True)


def contour(gr, mask):
    """The outer line around the largest piece of the mask, without its small steps"""
    m = np.pad(mask, 1)
    nxt = {}
    for j, i in zip(*np.nonzero(m)):
        for a, c, dj, di in (((j, i), (j, i + 1), -1, 0), ((j, i + 1), (j + 1, i + 1), 0, 1), ((j + 1, i + 1), (j + 1, i), 1, 0), ((j + 1, i), (j, i), 0, -1)):
            if not m[j + dj, i + di]:
                nxt.setdefault(a, []).append(c)
    best = []
    while nxt:
        a = next(iter(nxt))
        ring, last = [a], None
        while True:
            c = nxt[ring[-1]]
            if len(c) > 1 and last is not None:     # two corners touch: stay on this piece by turning right
                d = (last[1], -last[0])
                c.sort(key=lambda q: -((q[0] - ring[-1][0]) * d[0] + (q[1] - ring[-1][1]) * d[1]))
            q = c.pop(0)
            if not c:
                del nxt[ring[-1]]
            last = (q[0] - ring[-1][0], q[1] - ring[-1][1])
            if q == a:
                break
            ring.append(q)
        if abs(area(ring)) > abs(area(best)):
            best = ring
    pts = [(gr.x0 + (i - 1) * gr.g, gr.y0 + (j - 1) * gr.g) for j, i in best]
    k = max(range(len(pts)), key=lambda t: math.dist(pts[0], pts[t]))
    return smooth(pts[:k + 1])[:-1] + smooth(pts[k:] + pts[:1])[:-1]


def area(p):
    return sum(p[i - 1][0] * p[i][1] - p[i][0] * p[i - 1][1] for i in range(len(p))) / 2


def smooth(pts, tol=0.08):
    """Douglas-Peucker"""
    keep, todo = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    while todo:
        a, c = todo.pop()
        far, k = tol, None
        for t in range(a + 1, c):
            d = G.distance(*pts[t], *pts[a], *pts[c])
            if d > far:
                far, k = d, t
        if k is not None:
            keep.add(k)
            todo += [(a, k), (k, c)]
    return [pts[t] for t in sorted(keep)]


def draw(b, found):
    """Add the strips to the board as zones; KiCad keeps the clearance to pads of other nets when it fills them"""
    for s in found:
        if s["outline"]:
            b.add_zone(s["net"], b.layer(s["layer"]), s["clearance"], 0.25, 10, "solid", [s["outline"]], WIDE)


def count(found):
    """-> how many are as wide as asked, narrower, and not possible"""
    full = sum(s["joined"] and s["width"] >= s["asked"] - 0.05 for s in found)
    bad = sum(not s["joined"] for s in found)
    return full, len(found) - full - bad, bad
