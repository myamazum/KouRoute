"""Pads that hang on a zone by fewer spokes than the board asks for, because tracks went through the others.

Such a pad gets one more way into the zone: its bent track to a via is pulled straight (KiCad only counts a track that
goes from the pad to the zone in one piece), or a short track is added in a direction that has no spoke yet.
"""
import math

from . import geometry as G
from .board import Track
from .clean import box
from .config import matches
from .export_grid import WIDE, Grid, Rules

CELL, REACH, TURNS = 0.05, 1.5, 32                  # raster of the zone; how far beyond the pad to look for it; directions


def gap(a, b, poly):
    """From the line a-b to a polygon; 0 if they touch"""
    if G.inside(*a, poly) or G.inside(*b, poly):
        return 0.0
    best = 1e9
    for k, q in enumerate(poly):
        p = poly[k - 1]

        def side(u, v, w):
            return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
        if side(a, b, p) * side(a, b, q) < 0 and side(p, q, a) * side(p, q, b) < 0:
            return 0.0
        best = min(best, G.distance(*a, *p, *q), G.distance(*b, *p, *q), G.distance(*p, *a, *b), G.distance(*q, *a, *b))
    return best


def meets(b, w, frame=0.0):
    return b[0] - frame <= w[2] and b[2] + frame >= w[0] and b[1] - frame <= w[3] and b[3] + frame >= w[1]


class See:
    """What look() finds: ways into the zone (points where they cross the middle of the gap round the pad), idle: is there a
    piece of zone that only touches this pad, and the measures of the zone and helpers for the pad"""

    def __init__(self, **kw):
        self.__dict__.update(kw)


class Spokes:
    def __init__(self, board, cfg, protected=()):
        self.protected = protected
        self.b, self.rules = board, Rules(board, cfg)
        self.fills = [(z, x, q, box(q)) for z in board.zones if z.net and not z.rule for x in z.fills for q in z.fills[x]]
        self.keep = [(set(z.layers), q, box(q)) for z in board.zones if z.keep_tracks for q in z.outline]
        self.pads = [(p, x, q, box(q)) for p in board.pads for x in p.polys for q in p.polys[x]]
        fixed = [f for f in self.fills if f[0].name == WIDE or matches(f[0].net, cfg["fixed_zones"])]
        self.drawn = [({x}, z.net, q, bb) for z, x, q, bb in fixed] + [(set(lays), net, q, box(q)) for lays, net, polys in board.drawings for q in polys]

    def mend(self, spots):
        """-> number of pads that got another way into a zone.  spots: where KiCad found too few spokes"""
        n = 0
        for p in self.b.pads:
            if p.net and any(math.dist((p.x, p.y), s) < 0.01 for s in spots):
                n += any([self.pad(p, layer) for layer in p.polys])
        return n

    def look(self, p, layer):
        """Which ways into the zone does the pad have?  -> None if there is no zone, else a See"""
        c, own = (p.x, p.y), [q for q in p.polys[layer]]
        bb = box([v for q in own for v in q])
        win = (bb[0] - REACH, bb[1] - REACH, bb[2] + REACH, bb[3] + REACH)
        fills = [f for f in self.fills if f[0].net == p.net and f[1] == layer and meets(f[3], win)]
        if len(own) != 1 or not fills:
            return None
        relief, bridge = fills[0][0].relief, fills[0][0].bridge
        gr = Grid(*win, CELL)
        copper, loose = [], []                      # pieces of the zone that lead somewhere; pieces that only touch this pad
        for f in fills:
            (copper if self.reaches(f, p) else loose).append(gr.mask(f[2]))

        def filled(x, y, r, where=copper):
            """Is there copper of the zone everywhere within r?"""
            pts = [gr.cell(x, y)] + [] if r == 0 else [gr.cell(x, y)] + [gr.cell(x + r * math.cos(k * math.pi / 4), y + r * math.sin(k * math.pi / 4)) for k in range(8)]
            return any(all(0 <= j - j0 < m.shape[0] and 0 <= i - i0 < m.shape[1] and m[j - j0, i - i0] for j, i in pts) for j0, i0, m in where)

        def out(q):
            """How far a point is from the pad"""
            return 0.0 if G.inside(*q, own[0]) else min(G.distance(*q, *own[0][k - 1], *v) for k, v in enumerate(own[0]))

        def ring(q):
            """Where the way from the middle of the pad to q crosses the middle of the relief"""
            for k in range(1, 101):
                x, y = c[0] + (q[0] - c[0]) * k / 100, c[1] + (q[1] - c[1]) * k / 100
                if out((x, y)) >= relief / 2:
                    return x, y

        # ways that are there: spokes, and straight tracks from the pad into the zone
        ways, on, first, idle = [], False, None, False
        for k in range(180):
            far = c[0] + 9 * math.cos(k * math.pi / 90), c[1] + 9 * math.sin(k * math.pi / 90)
            lo, hi = 0.0, 1.0
            for _ in range(9):
                mid = (lo + hi) / 2
                near = out((c[0] + (far[0] - c[0]) * mid, c[1] + (far[1] - c[1]) * mid)) < relief / 2
                lo, hi = (mid, hi) if near else (lo, mid)
            q = c[0] + (far[0] - c[0]) * hi, c[1] + (far[1] - c[1]) * hi
            hit, idle = filled(*q, 0), idle or filled(*q, 0, loose)
            first = hit if first is None else first
            if hit and not on:
                ways.append([])
            if hit:
                ways[-1].append(q)
            on = hit
        if on and first and len(ways) > 1:
            ways[0] += ways.pop()
        tracks = [t for t in self.b.tracks if not t.via and t.net == p.net and t.layer == layer and meets(box(t.pts), win)]
        for t in tracks:
            for a, b in ((t.pts[0], t.pts[-1]), (t.pts[-1], t.pts[0])):
                if len(t.pts) == 2 and out(a) == 0 and out(b) > relief / 2 and filled(*b, 0):
                    ways.append([ring(b)])
        return See(ways=ways, idle=idle, tracks=tracks, win=win, relief=relief, bridge=bridge, clearance=fills[0][0].clearance, filled=filled, out=out, ring=ring)

    def pad(self, p, layer):
        see, done = self.look(p, layer), False
        while see and (see.ways or see.idle) and len(see.ways) < self.b.rules.spokes:
            new = (self.straight(p, layer, see.tracks, see.win, see.filled, see.out, see.relief)
                   or self.stub(p, layer, see.bridge, see.win, see.filled, see.out, see.relief, see.ring, see.ways))
            if not new:
                break
            see.ways.append([see.ring(new.pts[1])])
            self.b.tracks.append(new)
            done = True
        return done

    # ---------- parts of pad() ----------
    def reaches(self, fill, p):
        """Does this piece of a zone touch anything but the pad?"""
        _, layer, q, bb = fill
        return (any(t.via and t.net == p.net and meets(box(t.pts), bb, t.size / 2) and gap(t.pts[0], t.pts[0], q) < t.size / 2 for t in self.b.tracks)
                or any(o is not p and o.net == p.net and x == layer and meets(b, bb) and (G.inside(o.x, o.y, q) or any(G.inside(*v, s) for v in q))
                       for o, x, s, b in self.pads))

    def straight(self, p, layer, tracks, win, filled, out, relief):
        """Replace the bent track from the pad to a via by a straight one."""
        def ends(q):
            return [t for t in tracks if min(math.dist(q, t.pts[0]), math.dist(q, t.pts[-1])) < 1e-3]
        for t in tracks:
            for a, b in ((t.pts[0], t.pts[-1]), (t.pts[-1], t.pts[0])):
                if out(a) > 0:
                    continue
                run = [t]
                while len(ends(b)) == 2 and not self.via(p.net, b) and len(run) < 9:
                    nxt = next(x for x in ends(b) if x is not run[-1])
                    if nxt in run:
                        break
                    run.append(nxt)
                    b = nxt.pts[-1] if math.dist(b, nxt.pts[0]) < 1e-3 else nxt.pts[0]
                if (len(run) > 1 and not any(x.uid in self.protected for x in run)
                        and self.via(p.net, b) and len(ends(a)) == 1 and out(b) > relief / 2 and filled(*b, 0)
                        and self.free(p, (p.x, p.y), b, t.size, layer, win)):
                    self.b.tracks = [x for x in self.b.tracks if x not in run]
                    tracks[:] = [x for x in tracks if x not in run]
                    return Track(p.net, [(p.x, p.y), b], t.size, layer)
        return None

    def via(self, net, q):
        return any(t.via and t.net == net and math.dist(t.pts[0], q) < 1e-3 for t in self.b.tracks)

    def stub(self, p, layer, bridge, win, filled, out, relief, ring, ways):
        """The shortest free track into the zone that keeps clear of the spokes that are there"""
        near = [t.pts[0] for t in self.b.tracks if t.via and t.net == p.net and 0 < out(t.pts[0]) < REACH / 2]
        turns = [(0, math.atan2(v[1] - p.y, v[0] - p.x)) for v in near] + [(1, 2 * math.pi * k / TURNS) for k in range(TURNS)]
        widths = sorted({bridge, min(bridge, self.rules(p.net)["w"])}, reverse=True)
        for w in widths:
            best = []
            for k, a in turns:                      # rather through a via of the pad than somewhere new
                dx, dy = math.cos(a), math.sin(a)
                for s in range(1, 200):
                    q = round(p.x + dx * s * CELL, 6), round(p.y + dy * s * CELL, 6)
                    d = out(q)
                    if d > REACH:
                        break
                    if d > relief + w / 2 and filled(*q, w / 2):
                        r = ring(q)
                        if min((math.dist(r, v) for way in ways for v in way), default=w) >= w and self.free(p, (p.x, p.y), q, w, layer, win):
                            best.append((k, d, q))
                        break
            if best:
                return Track(p.net, [(p.x, p.y), min(best)[2]], w, layer)
        return None

    def free(self, p, a, b, w, layer, win):
        """May a track of the pad's net lie here?"""
        r, c = self.rules, self.rules(p.net)["c"]

        def ok(poly, need):
            return gap(a, b, poly) >= need + w / 2 + 0.002
        for o, x, q, bb in self.pads:
            if x == layer and o.net != p.net and meets(bb, win, 1) and not ok(q, max(c, r(o.net)["c"] if o.net else 0, o.clearance)):
                return False
        for o in self.b.pads:
            if o.npth and G.distance(o.x, o.y, *a, *b) < o.drill / 2 + max(r.hole, c) + w / 2:
                return False
        for t in self.b.tracks:
            if t.net != p.net and (t.via or t.layer == layer) and meets(box(t.pts), win, 1):
                need = max(c, r(t.net)["c"] if t.net else 0)
                if not all(ok(q, need) for q in t.polys()) or (t.via and G.distance(*t.pts[0], *a, *b) < t.drill / 2 + r.hole + w / 2):
                    return False
        for lays, net, q, bb in self.drawn:
            if layer in lays and net != p.net and meets(bb, win, 1) and not ok(q, c):
                return False
        if any(layer in lays and meets(bb, win) and not ok(q, 0) for lays, q, bb in self.keep):
            return False
        return all(min(G.distance(*a, *o[k - 1], *o[k]), G.distance(*b, *o[k - 1], *o[k]), G.distance(*o[k], *a, *b)) >= r.edge + w / 2
                   for o in self.b.outlines + self.b.holes for k in range(len(o)))


def starved(vio):
    return [(i["x"], i["y"]) for v in vio if v["type"] == "starved_thermal" for i in v["items"]]
