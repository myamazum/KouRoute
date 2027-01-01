"""Wide copper for nets that carry a high current: a strip from pad to pad, drawn as a zone.

The strip follows the cheapest way on a 0.1 mm grid.  A cell costs more the less room there is around it, so the strip
stays as wide as asked where it can, and gets narrower only where parts leave no other way.  With "side": "both" it may
change sides: both sides get a round patch of copper there, and route fills the overlap with vias (padvias.stitch).
"""
import heapq
import math

import numpy as np

from . import geometry as G
from .config import matches
from .export_grid import WIDE, Grid

CELL, NARROW, NEAR_PAD = 0.1, 0.3, 1.0              # mm: grid; the least width worth drawing; so close to its own pads, width does not count
CHANGE, PATCH = 3.0, 0.8                            # mm: a change of sides costs as much as this way; the least width of copper there
SIDES = {"F": ["F.Cu"], "B": ["B.Cu"], "both": ["F.Cu", "B.Cu"]}


def nodes(everything, rule, nets):
    """{net: [(part, its pads on the net), ...]} for the parts that a strip has to join"""
    out = {}
    for p in everything:
        if matches(p.ref, rule["parts"]):
            for n in {q.net for q in p.pads if q.net and matches(q.net, rule["nets"])} & nets:
                out.setdefault(n, []).append((p, [q for q in p.pads if q.net == n]))
    return {n: v for n, v in sorted(out.items()) if len(v) > 1}


def strips(b, everything, cfg):
    """-> [dict(net, shapes: [(layer, outline), ...], width: narrowest place, length, joined: did it reach every part), ...]"""
    xs, ys = zip(*[q for poly in b.outlines for q in poly])
    gr, out = Grid(min(xs), min(ys), max(xs), max(ys), CELL), []
    for rule in cfg["place"]["wide"]:
        sides = SIDES[rule.get("side", "F")]
        wanted, gap = float(rule["width"]), float(rule.get("clearance", 0.2))
        todo = nodes(everything, rule, {q.net for p in everything for q in p.pads})
        if len(sides) > 1:                          # short copper: it has to reach every pad of a part, not just one
            todo = {n: [(p, [q]) for p, qs in v for q in qs] for n, v in todo.items()}
        levels = [r for r in (wanted / 2 * (1 - k / 7) for k in range(8)) if r >= NARROW / 2]
        room, best = [obstacles(b, everything, gr, s, levels, gap, cfg, set(todo)) for s in sides], None
        for s in out:                               # strips of the rules before this one
            for (common, own), side in zip(room, sides):
                for k, r in enumerate(levels) if side in s["masks"] else []:
                    m = spread(s["masks"][side], (r + max(gap, s["clearance"])) / CELL)
                    if s["net"] in own:
                        own[s["net"]].append((k, 0, 0, m))
                    else:
                        common[k] |= m
        shut = no_vias(everything, gr, cfg) if len(sides) > 1 else None
        order = sorted(todo, key=lambda n: (length(todo[n]), n))
        for _ in range(4):                          # whoever got too little goes first the next time
            done = lay(gr, sides, wanted, gap, levels, room, todo, order, shut)
            bad = [s["net"] for s in done if not s["joined"] or s["width"] < wanted - 0.05]
            score = (sum(not s["joined"] for s in done), sum(wanted - s["width"] for s in done))
            if best is None or score < best[0]:
                best = score, done
            new = bad + [n for n in order if n not in bad]
            if not bad or new == order:
                break
            order = new
        out += best[1]
    for s in out:
        del s["masks"]
    return out


def no_vias(everything, gr, cfg):
    """Where the sides must not be changed: on pads, unless the settings allow vias there"""
    shut = np.zeros((gr.ny, gr.nx), bool)
    for q in [q for p in everything for q in p.pads]:
        for poly in [v for polys in q.polys.values() for v in polys] if q.drill or not cfg["via_in_pad"] else []:
            j, i, m = gr.mask(poly, 0.3)
            shut[j:j + m.shape[0], i:i + m.shape[1]] |= m
    return shut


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


def lay(gr, sides, wanted, gap, levels, room, todo, order, shut):
    """Draw the strips one after the other, each one around those before it"""
    made, taken = [], [[a.copy() for a in common] for common, _ in room]
    for net in order:
        radii = []
        for (_, own), blocked in zip(room, taken):
            radius = np.zeros((gr.ny, gr.nx), np.float32)
            free = [a.copy() for a in blocked]
            for n, stamps in own.items():
                for k, j, i, m in stamps if n != net else []:
                    free[k][j:j + m.shape[0], i:i + m.shape[1]] |= m
            for r, a in reversed(list(zip(levels, free))):
                radius[~a] = r
            radii.append(radius)
        s = join(gr, radii, wanted / 2, todo[net], sides, shut)
        used, masks = s.pop("used"), s.pop("mask")
        s.update(net=net, layer=" ".join(sides), asked=wanted, clearance=gap, masks={}, shapes=[])
        for k, side in enumerate(sides):
            for mask in pieces(masks[k], [c[1:] for c in used if c[0] == k]) if len(sides) > 1 else [masks[k]] * bool(masks[k].any()):
                s["masks"][side] = s["masks"].get(side, False) | mask
                s["shapes"].append((side, contour(gr, mask)))
                for r, a in zip(levels, taken[k]):
                    a |= spread(mask, (r + gap) / CELL)
        made.append(s)
    return made


def pieces(mask, seeds):
    """The connected pieces of the mask that hold a seed"""
    out, seen = [], np.zeros_like(mask)
    for c in seeds:
        if seen[c] or not mask[c]:
            continue
        part, todo = np.zeros_like(mask), [c]
        part[c] = True
        while todo:
            j, i = todo.pop()
            for y, x in ((j, i + 1), (j + 1, i), (j, i - 1), (j - 1, i)):
                if 0 <= y < mask.shape[0] and 0 <= x < mask.shape[1] and mask[y, x] and not part[y, x]:
                    part[y, x] = True
                    todo.append((y, x))
        seen |= part
        out.append(part)
    return out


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


def join(gr, radii, full, members, sides, shut=None):
    """Grow a tree over the members, each time by the cheapest way to one that is not in it yet.  A cell is (side, row, column)"""
    pads = []
    for _, ps in members:
        c = set()
        for q in ps:
            for k, side in enumerate(sides):
                for poly in q.polys.get(side, []):
                    j, i, m = gr.mask(poly)
                    c |= {(k, int(y) + j, int(x) + i) for y, x in zip(*np.nonzero(m))}
        pads.append(c)
    own = np.zeros((len(sides),) + radii[0].shape, bool)
    for c in pads:
        for cell in c:
            own[cell] = True
    close, radius = [spread(a, NEAR_PAD / CELL) for a in own], np.array(radii)
    mask, inside, left, narrow, total, used = own.copy(), set(pads[0]), set(range(1, len(pads))), 2 * full, 0.0, []
    price = np.where(radius > 0, (full / np.maximum(radius, 1e-3)) ** 3, np.inf)
    # changing sides: what counts is the room on the side that has less
    turn = np.where((radius.min(0) >= PATCH / 2) & ~shut, price.max(0) * CHANGE / CELL, np.inf).tolist() if len(sides) > 1 else None
    price[own] = 1.0
    price = price.tolist()
    ny, nx = radii[0].shape

    def stamp(s, j, i, r):
        k = int(r)
        y, x = np.ogrid[max(j - k, 0):min(j + k + 1, ny), max(i - k, 0):min(i + k + 1, nx)]
        mask[s, max(j - k, 0):min(j + k + 1, ny), max(i - k, 0):min(i + k + 1, nx)] |= (y - j) ** 2 + (x - i) ** 2 <= r * r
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
            s, j, i = c
            if turn and d + turn[j][i] < dist.get((1 - s, j, i), 1e17):
                dist[1 - s, j, i], back[1 - s, j, i] = d + turn[j][i], c
                heapq.heappush(heap, (d + turn[j][i], (1 - s, j, i)))
            for dj, di, w in ((0, 1, 1), (1, 0, 1), (0, -1, 1), (-1, 0, 1), (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)):
                y, x = j + dj, i + di
                if 0 <= y < ny and 0 <= x < nx:
                    e = d + w * price[s][y][x]
                    if e < dist.get((s, y, x), 1e17):
                        dist[s, y, x], back[s, y, x] = e, c
                        heapq.heappush(heap, (e, (s, y, x)))
        if end is None:
            return dict(mask=mask, width=0.0, length=round(total, 1), joined=False, used=used)
        way = [end]
        while way[-1] in back:
            way.append(back[way[-1]])
        for p, q in zip(way, way[1:]):
            total += math.hypot(p[1] - q[1], p[2] - q[2]) * CELL
            if p[0] != q[0]:                        # the vias need this room, near a pad or not
                narrow = min(narrow, 2 * float(radius[:, p[1], p[2]].min()))
        for s, j, i in way:
            if radius[s, j, i] > 0:
                if not close[s][j, i]:
                    narrow = min(narrow, 2 * float(radius[s, j, i]))
                stamp(s, j, i, float(radius[s, j, i]) / CELL)
        used += way
        k = goal[end]
        left.discard(k)
        inside |= pads[k] | set(way)
    return dict(mask=mask, width=round(narrow, 2), length=round(total, 1), joined=True, used=used)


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


def lacking(found):
    """-> lines about the strips that are not as wide as asked"""
    for s in found:
        if not s["joined"]:
            yield "no room for wide copper on %s; it is left to the router" % s["net"]
        elif s["width"] < s["asked"] - 0.05:
            yield "the wide copper on %s narrows to %.1f mm; the goal was %g mm" % (s["net"], s["width"], s["asked"])


def draw(b, found):
    """Add the strips to the board as zones; KiCad keeps the clearance to pads of other nets when it fills them"""
    for s in found:
        for layer, outline in s["shapes"]:
            if outline:
                b.add_zone(s["net"], b.layer(layer), s["clearance"], 0.25, 10, "solid", [outline], WIDE)


def count(found):
    """-> how many are as wide as asked, narrower, and not possible"""
    full = sum(s["joined"] and s["width"] >= s["asked"] - 0.05 for s in found)
    bad = sum(not s["joined"] for s in found)
    return full, len(found) - full - bad, bad
