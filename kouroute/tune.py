"""Equal lengths: small bends in the shorter tracks, where there is room beside a straight piece."""
import collections
import heapq
import math

import numpy as np

from . import geometry as G
from .board import Track
from .clean import box
from .export_grid import Grid
from .spokes import Spokes, meets

CELL = 0.05                                         # mm: raster of the room beside a track
HIGH, LOW, SPARE = 3.0, 0.15, 0.3                   # mm: height of the bends for a group; the least that is worth a bend; room for the tracks of pads


class Lengths:
    """Length of the copper between two pads, through the vias.  As in KiCad, a track counts up to the middle of its pad"""

    def __init__(self, board):
        self.b, self.z = board, heights(board)

    def net(self, net, ends=None):
        """ends: [(pad, pad), ...]; without them all tracks of the net.  -> None if they are not joined"""
        pads = [p for p in self.b.pads if p.net == net and not p.npth]
        if ends is None and len(pads) == 2:
            ends = [tuple(pads)]
        graph, total = self.graph(net, pads)
        if ends is None:
            return total if total and all(math.isfinite(walk(graph, spot(pads[0]), spot(p))) for p in pads[1:]) else None
        got = sum(walk(graph, spot(a), spot(c)) for a, c in ends)
        return got if math.isfinite(got) else None

    def graph(self, net, pads):
        graph, total = {}, 0.0
        tracks = [t for t in self.b.tracks if t.net == net]

        def key(layer, q):
            return layer, round(q[0], 3), round(q[1], 3)

        def edge(a, c, d):
            graph.setdefault(a, []).append((c, d))
            graph.setdefault(c, []).append((a, d))
        points = [(t.layer, q) for t in tracks if not t.via for q in (t.pts[0], t.pts[-1])] + [(x, t.pts[0]) for t in tracks if t.via for x in self.z]
        points += [(x, (p.x, p.y)) for p in pads for x in p.polys]
        rings = [(t, p, x) for t in tracks if t.via for p in pads for x in p.polys      # vias in or at the edge of a pad
                 if any(G.inside(*t.pts[0], s) or min(G.distance(*t.pts[0], *s[k - 1], *s[k]) for k in range(len(s))) < t.size / 2 for s in p.polys[x])]
        # an end that only touches another track, off its middle line, counts as joined there
        met = collections.Counter(key(t.layer, q) for t in tracks if not t.via for q in (t.pts[0], t.pts[-1]))
        loose = {k for k, n in met.items() if n == 1 and not any(k[0] in p.polys and any(G.inside(*k[1:], s) for s in p.polys[k[0]]) for p in pads)}
        for t in tracks:
            if t.via:
                used = sorted({x for x, q in points if math.dist(q, t.pts[0]) <= t.size / 2 and any(o.layer == x and not o.via for o in tracks)}
                              | {x for v, _, x in rings if v is t}, key=self.z.get)
                for a, c in zip(used, used[1:]):
                    edge(key(a, t.pts[0]), key(c, t.pts[0]), abs(self.z[a] - self.z[c]))
                    total += abs(self.z[a] - self.z[c])
                for x, q in points:
                    if x in used and key(x, q) != key(x, t.pts[0]) and math.dist(q, t.pts[0]) <= t.size / 2:
                        edge(key(x, q), key(x, t.pts[0]), math.dist(q, t.pts[0]))
                continue
            for a, c in zip(t.pts, t.pts[1:]):
                d = math.dist(a, c)
                total += d
                on = sorted({(math.dist(a, q), key(x, q)) for x, q in points if x == t.layer and G.distance(*q, *a, *c) <= (t.size / 2 + 0.02 if key(x, q) in loose else 2e-3)} | {(0.0, key(t.layer, a)), (d, key(t.layer, c))})
                for (d1, p), (d2, q) in zip(on, on[1:]):
                    if p != q:
                        edge(p, q, d2 - d1)
        for t, p, x in rings:
            edge(spot(p), key(x, t.pts[0]), math.dist(t.pts[0], (p.x, p.y)))
        for p in pads:
            for x, q in set(points):
                if any(math.dist(q, (p.x, p.y)) < 1e-3 or G.inside(*q, s) for s in p.polys.get(x, [])):
                    edge(spot(p), key(x, q), math.dist(q, (p.x, p.y)))
        return graph, total


def spot(p):
    """A pad by its place: the board may have been read again since"""
    return "pad", round(p.x, 3), round(p.y, 3)


def walk(graph, a, c):
    """The shortest way"""
    best, heap, k = {a: 0.0}, [(0.0, 0, a)], 0
    while heap:
        d, _, v = heapq.heappop(heap)
        if v == c:
            return d
        if d > best[v]:
            continue
        for w, e in graph.get(v, ()):
            if d + e < best.get(w, math.inf) - 1e-9:
                best[w], k = d + e, k + 1
                heapq.heappush(heap, (d + e, k, w))
    return math.inf


def heights(board):
    """{copper layer: mm below the top}, from the stackup of the board if there is one"""
    setup, z, out = board.root.get("setup"), 0.0, {}
    for n in (setup.get("stackup") or []) if setup is not None else []:
        if getattr(n, "all", None) and n[0] == "layer":
            name, thick = board.names.get(n[1], n[1]), sum(float(t[1]) for t in n.all("thickness"))
            if name in board.copper:
                out[name] = z + thick / 2
            if name in board.copper or n[1].startswith("dielectric"):
                z += thick
    if set(out) != set(board.copper):
        general = board.root.get("general")
        thick = float(general.val("thickness", 1.6)) if general is not None else 1.6
        out = {x: thick * k / max(1, len(board.copper) - 1) for k, x in enumerate(board.copper)}
    return out


class Shape:
    """How the bends of one line look.  s: distance of the two tracks beside the line, 0 for a single track"""

    def __init__(self, w, gap, s=0.0):
        self.pitch = s + w + max(2 * gap, 2 * w)    # between two legs
        self.cut = max(0.5 * s, w)                  # corners are cut by this much, at the most
        self.room = self.pitch + 2 * self.cut       # along the line

    def points(self, x, a):
        """Along the line and away from it; starts at x, goes a high"""
        c = min(a / 2, self.cut)
        m = x + self.room / 2
        half = self.pitch / 2
        return [(m - half - c, 0), (m - half, c), (m - half, a - c), (m - half + c, a), (m + half - c, a), (m + half, a - c), (m + half, c), (m + half + c, 0)]

    def gain(self, a):
        p = self.points(0, a)
        return sum(math.dist(u, v) for u, v in zip(p, p[1:])) - (p[-1][0] - p[0][0])


def bent(pts, bumps, shape):
    """The line with its bends.  bumps: [(number of the straight piece, place on it, height, side), ...]"""
    out = [pts[0]]
    for k, (a, c) in enumerate(zip(pts, pts[1:])):
        d = math.dist(a, c)
        ux, uy = ((c[0] - a[0]) / d, (c[1] - a[1]) / d) if d else (0, 0)
        for _, x, h, side in sorted(b for b in bumps if b[0] == k):
            out += [(a[0] + ux * u - uy * v * side, a[1] + uy * u + ux * v * side) for u, v in shape.points(x, h)]
        out.append(c)
    return [p for k, p in enumerate(out) if k == 0 or math.dist(p, out[k - 1]) > 1e-9]


class Room:
    """Which places beside a track are free?"""

    def __init__(self, board, cfg, layers):
        self.b, self.s, self.layers = board, Spokes(board, cfg), layers

    def blocked(self, nets, c, half, layer, win, own, apart, spare):
        """Raster of the window: where the middle of a track of half the width half must not be.  own: pieces of the same nets to keep apart;
        spare: more room round pads, so that their own tracks can still get out"""
        gr, r = Grid(*win, CELL), self.s.rules
        m = np.zeros((gr.ny, gr.nx), bool)
        more = half + 0.03

        def shut(poly, need):
            if meets(box(poly), win, need):
                j, i, a = gr.mask(poly, need)
                m[j:j + a.shape[0], i:i + a.shape[1]] |= a
        for p, x, q, _ in self.s.pads:
            if x == layer:
                shut(q, more + max(c, r(p.net)["c"] if p.net else 0, p.clearance) + spare)
        for p in self.b.pads:
            if p.npth:
                shut([(p.x, p.y)], p.drill / 2 + max(r.hole, c) + more)
        for t in self.b.tracks:
            if t.net in nets or not (t.via or t.layer == layer):
                continue
            need = max(c, r(t.net)["c"] if t.net else 0)
            for a, b in zip(t.pts, t.pts[1:] or t.pts):
                shut([a, b], more + t.size / 2 + need)
            if t.via:
                shut(t.pts, more + t.drill / 2 + r.hole)
        for lays, net, q, _ in self.s.drawn:
            if layer in lays:
                shut(q, more + c)
        for lays, q, _ in self.s.keep:
            if layer in lays:
                shut(q, more)
        for o in self.b.outlines + self.b.holes:
            gr.near_line(m, o, r.edge + more)
        for a, b in own:
            shut([a, b], apart)
        return gr, m

    def along(self, a, c, side, high, blocked):
        """How high may a bend be at every place of the straight piece a-c?"""
        gr, m = blocked
        d = math.dist(a, c)
        ux, uy = (c[0] - a[0]) / d, (c[1] - a[1]) / d
        u, v = np.meshgrid(np.arange(0, d, CELL), np.arange(CELL, high + CELL, CELL), indexing="ij")
        j = np.floor((a[1] + uy * u + ux * v * side - gr.y0) / CELL).astype(int)
        i = np.floor((a[0] + ux * u - uy * v * side - gr.x0) / CELL).astype(int)
        ok = (j >= 0) & (i >= 0) & (j < gr.ny) & (i < gr.nx)
        ok[ok] = ~m[j[ok], i[ok]]
        return np.cumprod(ok, axis=1).sum(1) * CELL

    def find(self, pts, sides, shape, high, layer, nets, c, half, own, apart):
        """-> possible bends of a line, the ones near its ends first"""
        out = []
        for k, (a, e) in enumerate(zip(pts, pts[1:])):
            d = math.dist(a, e)
            if d < shape.room + 2 * shape.pitch:
                continue
            x1, y1, x2, y2 = box([a, e])
            blocked = self.blocked(nets, c, half, layer, (x1 - high - 1, y1 - high - 1, x2 + high + 1, y2 + high + 1), [o for o in own if not beside(o, a, e, apart)], apart, SPARE if high >= HIGH else 0)
            free = {side: self.along(a, e, side, high, blocked) for side in sides}
            x, n = shape.pitch, int(math.ceil(shape.room / CELL)) + 1
            while x + shape.room <= d - shape.pitch:
                at = int(x / CELL)
                h, side = max((float(f[at:at + n].min()), s) for s, f in free.items())
                if h >= LOW:
                    out.append((k, x, h, side))
                    x += 2 * shape.pitch
                else:
                    x += CELL
        return out


def beside(o, a, e, r):
    """Does the piece o run along a-e?  Then it belongs to the line itself"""
    return all(G.distance(*q, *a, *e) < r for q in o) and abs((o[1][0] - o[0][0]) * (e[1] - a[1]) - (o[1][1] - o[0][1]) * (e[0] - a[0])) < 1e-3 * math.dist(a, e)


def choose(found, need, shape):
    """As many bends as it takes, all lowered by the same factor to hit the length"""
    taken, got = [], 0.0
    for b in found:
        if got >= need:
            break
        taken.append(b)
        got += shape.gain(b[2])
    if got > need:
        lo, hi = 0.0, 1.0
        for _ in range(40):
            f = (lo + hi) / 2
            lo, hi = (f, hi) if sum(shape.gain(b[2] * f) for b in taken) < need else (lo, f)
        taken = [(k, x, h * hi, side) for k, x, h, side in taken]
    return taken, min(got, need)


def tune(board, pairs, members, rules, cfg, layers, copper):
    """Bend what is too short.  First whole pairs and single tracks for the groups, then one track of each pair."""
    lengths, notes = Lengths(board), []
    from .pairs import ends, shift, straight

    def redraw(p):
        old = {t.uid for t in p.copper}
        p.copper = copper(p)
        board.tracks = [t for t in board.tracks if t.uid not in old] + p.copper

    def of(m):
        if isinstance(m, str):
            return lengths.net(m)
        both = [lengths.net(n, ends(m, k)) for k, n in enumerate(m.nets)]
        return max(both) if all(both) else None
    for within, ms in members:
        known = [(of(m), m) for m in ms]
        known = [v for v in known if v[0]]
        goal = max((v for v, _ in known), default=0)
        for length, m in known:
            need = goal - length
            if need <= within / 2:
                continue
            net = m if isinstance(m, str) else m.nets[0]
            r, room = rules(net), Room(board, cfg, layers)
            if isinstance(m, str):
                shape, near = Shape(r["w"], r["c"]), [(t.pts[k], t.pts[k + 1]) for t in board.tracks if t.net == m and not t.via for k in range(len(t.pts) - 1)]
                near += [(t.pts[0], t.pts[0]) for t in board.tracks if t.net == m and t.via]
                for t in sorted((t for t in board.tracks if t.net == m and not t.via and len(t.pts) == 2), key=lambda t: -math.dist(*t.pts)):
                    if need < 0.02:
                        break
                    taken, got = choose(room.find(t.pts, (1, -1), shape, HIGH, t.layer, {m}, r["c"], r["w"] / 2, near, shape.pitch * 0.95), need, shape)
                    if taken:
                        q = [(round(x, 6), round(y, 6)) for x, y in bent(t.pts, taken, shape)]
                        board.tracks = [o for o in board.tracks if o is not t] + [Track(m, [a, c], t.size, t.layer) for a, c in zip(q, q[1:])]
                        need -= got
                continue
            shape = Shape(m.w, m.gap, m.s)
            runs = [(way, k) for way in m.ways for k in range(len(way.runs))]
            for way, k in sorted(runs, key=lambda v: -max((math.dist(a, c) for a, c in zip(straight(v[0].runs[v[1]][2]), straight(v[0].runs[v[1]][2])[1:])), default=0)):
                if need < 0.02:
                    break
                layer, side, pts = way.runs[k]
                pts = straight(pts)
                near = [(t.pts[0], t.pts[-1]) for t in board.tracks if t.net in m.nets and (t.via or t.layer == layer)]
                taken, got = choose(room.find(pts, (1, -1), shape, HIGH, layer, set(m.nets), r["c"], (m.s + m.w) / 2, near, shape.pitch * 0.95 - m.s / 2), need, shape)
                if taken:
                    way.runs[k] = layer, side, bent(pts, taken, shape)
                    redraw(m)
                    need -= got
    for p in pairs:
        both = [lengths.net(n, ends(p, k)) for k, n in enumerate(p.nets)]
        if not p.ways or not all(both):
            continue
        need, k = abs(both[0] - both[1]), int(both[1] < both[0])
        if need <= p.skew * 0.8:
            continue
        r, room, shape = rules(p.nets[0]), Room(board, cfg, layers), Shape(p.w, p.w / 2)
        for way in p.ways:
            for at, (layer, side, pts) in enumerate(way.runs):
                if need < 0.005 or len(pts) < 2:
                    continue
                out = 1 if k == side else -1        # away from the other track
                line = straight(shift(straight(pts), p.s / 2 * out))
                near = [(t.pts[0], t.pts[-1]) for t in board.tracks if t.net in p.nets and (t.via or t.layer == layer)]
                taken, got = choose(room.find(line, (out,), shape, max(2 * p.s, 0.6), layer, set(p.nets), r["c"], p.w / 2, near, p.s * 1.01), need, shape)
                if taken:
                    way.bumps[at, k] = taken, shape
                    redraw(p)
                    need -= got
    return notes
