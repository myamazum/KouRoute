"""Rasterise a board into the routing problem that pfr reads.

Every obstacle is grown by the spacing a default track (or via) needs, so pfr only has to look at one cell to know
whether a track centre may be there.  Copper that is already joined (pads, tracks, vias) becomes one terminal.
"""
import math
import os

import numpy as np

from . import geometry as G
from .board import POUR_GAP
from .config import matches, rule_for

THIN = 0.25                                           # narrowest strip of a zone outside the spokes, KiCad's default
ROUND_PADS = 1.0                                      # extra cost of a track where the spokes of a pad reach into its zone
ROUND_PAIRS = 0.8                                     # mm: a differential pair rather stays this far from the pads of others
GUARD = 20.0                                          # extra cost beside a pad that was shut in before
WIDE = "wide copper"                                  # name of the zones that kouroute place draws for high currents


class Rules:
    """Width, spacing and via of each net: settings file first, then the board's net class."""

    def __init__(self, board, cfg, retry=False):
        self.base, self.cfg, self.retry, self._c = board.rules, cfg, retry, {}

        def pick(key, val):
            return float(cfg[key]) if cfg[key] is not None else val
        self.edge = pick("edge_clearance_mm", board.rules.edge)
        self.hole = pick("hole_clearance_mm", board.rules.hole)
        self.h2h = pick("hole_to_hole_mm", board.rules.h2h)

    def __call__(self, net):
        if net not in self._c:
            r, (cw, cc, cv, cd) = rule_for(self.cfg, net), self.base.sizes(net)
            w = r.get("width", cw)
            if self.retry:
                w = r.get("retry_width", w)
            c = max(r.get("clearance", cc), self.base.min_clearance)
            v, dr = r.get("via", cv), r.get("drill", cd)
            # the hole needs its own clearance: count the via as larger if its ring is thin
            self._c[net] = {"w": w, "c": c, "via": v, "drill": dr, "vr": max(v / 2, dr / 2 + self.hole - c)}
        return self._c[net]


class Grid:
    def __init__(self, x0, y0, x1, y1, g):
        self.g, self.x0, self.y0 = g, x0, y0
        self.nx, self.ny = int(math.ceil((x1 - x0) / g)), int(math.ceil((y1 - y0) / g))

    def window(self, pts, r):
        xs, ys, g = [p[0] for p in pts], [p[1] for p in pts], self.g
        j1, j2 = max(0, int((min(ys) - r - self.y0) / g) - 1), min(self.ny, int((max(ys) + r - self.y0) / g) + 2)
        i1, i2 = max(0, int((min(xs) - r - self.x0) / g) - 1), min(self.nx, int((max(xs) + r - self.x0) / g) + 2)
        py, px = np.mgrid[j1:max(j1, j2), i1:max(i1, i2)]
        return j1, i1, self.x0 + (px + 0.5) * g, self.y0 + (py + 0.5) * g

    def mask(self, pts, r=0.0):
        """Cells whose centre is inside the polygon or within r of it -> (row, col, bool array)."""
        j1, i1, px, py = self.window(pts, r)
        m = self.inside(pts, j1, i1, px.shape)
        if r <= 0 or not m.size:
            return j1, i1, m
        big = px.size * len(pts) > 4000000          # long outlines: only look at a small window around each edge
        for k, a in enumerate(pts):
            c, sub = pts[(k + 1) % len(pts)], (slice(None), slice(None))
            if big:
                ja, ia, qx, _ = self.window([a, c], r)
                sub = (slice(ja - j1, ja - j1 + qx.shape[0]), slice(ia - i1, ia - i1 + qx.shape[1]))
            x, y = px[sub], py[sub]
            dx, dy = c[0] - a[0], c[1] - a[1]
            ll = dx * dx + dy * dy
            t = 0.0 if ll == 0 else np.clip(((x - a[0]) * dx + (y - a[1]) * dy) / ll, 0, 1)
            m[sub] |= np.hypot(x - a[0] - t * dx, y - a[1] - t * dy) <= r
        return j1, i1, m

    def inside(self, pts, j1, i1, shape):
        """Even-odd rule, one scan line per row of cells."""
        h, w = shape
        cross = np.zeros((h, w + 1), np.int32)
        for k, (ax, ay) in enumerate(pts):
            bx, by = pts[(k + 1) % len(pts)]
            if ay == by:
                continue
            lo, hi = min(ay, by), max(ay, by)       # rows with lo <= y < hi
            r1 = max(0, int(math.ceil((lo - self.y0) / self.g - 0.5)) - j1)
            r2 = min(h, int(math.ceil((hi - self.y0) / self.g - 0.5)) - j1)
            if r1 >= r2:
                continue
            rows = np.arange(r1, r2)
            y = self.y0 + (rows + j1 + 0.5) * self.g
            x = (bx - ax) * (y - ay) / (by - ay) + ax
            cols = np.clip(np.ceil((x - self.x0) / self.g - 0.5).astype(int) - i1, 0, w)
            np.add.at(cross, (rows, cols), 1)       # cells left of the edge change side
        left_of = cross[:, ::-1].cumsum(axis=1)[:, ::-1]
        return (left_of[:, 1:] & 1).astype(bool)

    def cell(self, x, y):
        return int((y - self.y0) / self.g), int((x - self.x0) / self.g)

    def near_line(self, out, pts, r):
        """Mark cells within r of a closed line; one small window per edge, so long outlines stay cheap."""
        for k, a in enumerate(pts):
            j, i, m = self.mask([a, pts[(k + 1) % len(pts)]], r)
            out[j:j + m.shape[0], i:i + m.shape[1]] |= m


def put(grid, j, i, m, val):
    """Give the cells to one net; cells claimed by two nets are closed to both."""
    g = grid[j:j + m.shape[0], i:i + m.shape[1]]
    cur = g[m]
    g[m] = np.where((cur == 0) | (cur == val), val, -1)


def split_layers(board, cfg):
    """-> layers to route on, {plane net: its layers}"""
    planes = {n: [board.layer(x) for x in ([v] if isinstance(v, str) else v)] for n, v in cfg["planes"].items()}
    taken = {x for v in planes.values() for x in v}
    layers = [board.layer(x) for x in cfg["routing_layers"] or board.copper]
    if not cfg["routing_layers"]:
        layers = [x for x in layers if x not in taken]
    if not layers:
        raise SystemExit("no routing layer left")
    return layers, planes


def export(b, out_dir, cfg, retry=False, reserved=(), only=None, pairs=(), guard=(), *, only_nets=None):
    """-> what import_routes needs: grid origin, layers, nets.  reserved: [(net, layer, point, radius)], round places for one net only
    only: route no other nets than these; pairs: differential pairs to route instead of single nets
    guard: pads that need their way out, so others keep away from them if they can"""
    # only_nets was the dev/all spelling; new callers use upstream's only.
    if only_nets is not None:
        if only is not None:
            raise ValueError("use only or only_nets, not both")
        only = only_nets
    rules = Rules(b, cfg, retry)
    layers, planes = split_layers(b, cfg)
    nl, margin = len(layers), float(cfg["margin_mm"])
    pts = [p for o in b.outlines for p in o]
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    gr = Grid(x0, y0, max(p[0] for p in pts), max(p[1] for p in pts), float(cfg["grid_mm"]))

    # which nets are routed, and the smallest track / via / spacing among them (the "default" reach on the grid)
    count = {}
    for p in b.pads:
        if p.net:
            count[p.net] = count.get(p.net, 0) + 1
    todo = {n for n, c in count.items() if (c > 1 or n in planes) and not matches(n, cfg["skip_nets"])}
    if only is not None:
        if only_nets is not None and not only <= todo:
            raise SystemExit("cannot route selected nets: %s" % sorted(only - todo))
        todo &= only
    todo = {n for p in pairs for n in p.nets} or todo
    if not todo:
        raise SystemExit("nothing to route: no net has two pads")
    rs = [rules(n) for n in todo]
    dw, dc, dv = min(r["w"] for r in rs), min(r["c"] for r in rs), min(r["vr"] for r in rs)
    max_via, max_drill = max(r["via"] for r in rs) / 2, max(r["drill"] for r in rs)
    dh = dc / 2
    rqt, rqv = dw / 2 + dh, dv + dh
    npth = float(cfg["npth_clearance_mm"]) if cfg["npth_clearance_mm"] is not None else max(rules.hole, dc)

    padnet = np.zeros((nl, gr.ny, gr.nx), np.int16)
    vpad = np.zeros_like(padnet)
    vblock = np.zeros((gr.ny, gr.nx), bool)
    ids = {}

    def nid(name):
        return ids.setdefault(name, len(ids) + 1)

    items = {}      # net -> list of {"cells": array of layer*NN+cell, "pad", "plane"}
    nn = gr.nx * gr.ny

    def stamp(polys, net, li, copper=True, block_vias=True, clear=0.0):
        """Reserve the space around copper and return the cells it covers."""
        v = nid(net) if net else -1
        hn = max(rules(net)["c"] if net else dc, clear, dc) - dh
        cells = []
        for poly in polys:
            j, i, m = gr.mask(poly, hn + rqt + margin)
            put(padnet[li], j, i, m, v)
            if block_vias:
                j, i, m = gr.mask(poly, hn + rqv + margin)
                put(vpad[li], j, i, m, v)
            if copper:
                j, i, m = gr.mask(poly)
                jj, ii = np.nonzero(m)
                cells.append(li * nn + (jj + j) * gr.nx + ii + i)
        return cells

    def anchor(x, y, li):
        j, i = gr.cell(x, y)
        ok = 0 <= j < gr.ny and 0 <= i < gr.nx
        return [np.array([li * nn + j * gr.nx + i])] if ok else []

    def close_hole(x, y, r):
        j, i, m = gr.mask([(x, y)], r)
        vblock[j:j + m.shape[0], i:i + m.shape[1]] |= m

    def add_item(net, cells, **kw):
        if cells:
            items.setdefault(net, []).append(dict(cells=np.concatenate(cells), **kw))

    # a via of a pad belongs beyond the gap that a zone keeps round the pad: only there it is a way into the zone
    relief = {}
    for z in b.zones:
        if z.net and z.thermal and not z.rule and z.node is not None:
            for x in z.layers:
                relief[z.net, x] = max(z.relief + gr.g / 2, relief.get((z.net, x), 0))
    spokes = dict(relief)
    for z in cfg["pours"]:
        if z.get("pads", "thermal") == "thermal":
            spokes.update({(z["net"], b.layer(x)): POUR_GAP for x in z["layers"]})
    extra = np.zeros((nl, gr.ny, gr.nx), np.float32)

    # pads
    for p in b.pads:
        if p.npth:
            for li in range(nl):
                put(padnet[li], *gr.mask([(p.x, p.y)], p.drill / 2 + npth + dw / 2 + margin), -1)
                put(vpad[li], *gr.mask([(p.x, p.y)], p.drill / 2 + npth + dv + margin), -1)
        if p.drill:
            close_hole(p.x, p.y, p.drill / 2 + rules.h2h + max_drill / 2 + margin)
        cells = []
        for li, layer in enumerate(layers):
            if layer not in p.polys or p.npth:
                continue
            cells += stamp(p.polys[layer], p.net, li, clear=0 if p.net else p.clearance) + anchor(p.x, p.y, li)     # alignment marks ask for more room
            if (p.net, layer) in spokes:            # tracks close around the pad would leave no room for spokes
                for poly in p.polys[layer]:
                    j, i, m = gr.mask(poly, spokes[p.net, layer] + dc + THIN + dw / 2)
                    extra[li, j:j + m.shape[0], i:i + m.shape[1]][m] = ROUND_PADS
            if not cfg["via_in_pad"]:
                for poly in p.polys[layer]:
                    j, i, m = gr.mask(poly, max(max_via + 0.05, relief.get((p.net, layer), 0)))
                    vblock[j:j + m.shape[0], i:i + m.shape[1]] |= m
        if p.net:
            add_item(p.net, cells, pad=p, plane=p.drill > 0)

    for net, layer, spot, radius in reserved:
        if layer in layers:
            put(padnet[layers.index(layer)], *gr.mask([spot], radius + dw / 2 + margin), nid(net))
            put(vpad[layers.index(layer)], *gr.mask([spot], radius + dv + margin), nid(net))

    # tracks and vias that are already there
    for t in b.tracks:
        cells = []
        if t.via:
            x, y = t.pts[0]
            r = max(t.size / 2, t.drill / 2 + rules.hole - (rules(t.net)["c"] if t.net else dc))
            for li in range(nl):
                stamp([G.circle(x, y, r)], t.net, li, copper=False)
                j, i, m = gr.mask([(x, y)], t.size / 2)
                jj, ii = np.nonzero(m)
                cells.append(li * nn + (jj + j) * gr.nx + ii + i)
            close_hole(x, y, t.drill / 2 + rules.h2h + max_drill / 2 + margin)
        elif t.layer in layers:
            li = layers.index(t.layer)
            cells = stamp(t.polys(), t.net, li) + anchor(*t.pts[0], li) + anchor(*t.pts[-1], li)
        if t.net:
            add_item(t.net, cells, pad=None, plane=t.via)

    # copper drawings and text usually have no net; everybody keeps away
    for lays, net, polys in b.drawings:
        for layer in set(lays) & set(layers):
            stamp(polys, net, layers.index(layer), copper=False)

    # zones: keepouts, fixed copper, planes.  Other zones are ignored; KiCad refills them around the new tracks.
    pmask = np.zeros((gr.ny, gr.nx), np.uint8)
    pnum = {n: k + 1 for k, n in enumerate(planes)}
    for z in b.zones:
        for layer in z.layers:
            if z.rule:
                for poly in z.outline if layer in layers else []:
                    if z.keep_tracks:
                        put(padnet[layers.index(layer)], *gr.mask(poly, dw / 2 + margin), -1)
                    if z.keep_vias:
                        put(vpad[layers.index(layer)], *gr.mask(poly, dv + margin), -1)
            elif layer in planes.get(z.net, ()):
                for poly in z.fills.get(layer, []):
                    j, i, m = gr.mask(poly)
                    pmask[j:j + m.shape[0], i:i + m.shape[1]][m] |= 1 << (pnum[z.net] - 1)
            elif layer in layers and (z.name == WIDE or matches(z.net, cfg["fixed_zones"])):
                for poly in z.fills.get(layer, []):
                    cells = stamp([poly], z.net, layers.index(layer), block_vias=z.name == WIDE or not cfg["vias_through_fixed_zones"])
                    add_item(z.net, cells, pad=None, plane=False)

    # board edge and cut-outs
    inside = np.zeros((gr.ny, gr.nx), bool)
    for poly in b.outlines:
        j, i, m = gr.mask(poly)
        inside[j:j + m.shape[0], i:i + m.shape[1]] |= m
    for poly in b.holes:
        j, i, m = gr.mask(poly)
        inside[j:j + m.shape[0], i:i + m.shape[1]] &= ~m
    for grid, reach in ((padnet, dw / 2), (vpad, dv)):
        band = ~inside
        for poly in b.outlines + b.holes:
            gr.near_line(band, poly, rules.edge + reach + margin)
        grid[:, band] = -1

    # join items of one net that share a cell; each group is one terminal
    flat, out, tight = padnet.reshape(-1), [], 0
    for net in sorted((todo if not pairs else set()) & set(items), key=lambda n: ids[n]):
        terms = []
        for grp in join(items[net]):
            if net in planes and any(it["plane"] for it in grp):
                continue                            # a via or plated hole already reaches the plane
            pads = [it for it in grp if it["pad"] is not None]
            if net in planes and not pads:
                continue
            cells = np.unique(np.concatenate([it["cells"] for it in grp]))
            own = flat[cells]
            if pads and not ((own == 0) | (own == ids[net])).any():
                # neighbours are too close for the rule: allow the pad's centre line, straight out of the pin
                for c in centre_line(gr, pads[0]["pad"], cells, nn):
                    flat[c] = ids[net]
                tight += 1
            terms.append(cells)
        if len(terms) >= (1 if net in planes else 2):
            out.append((net, terms))

    for p in guard:
        for poly in [q for polys in p.polys.values() for q in polys]:
            j, i, m = gr.mask(poly, ROUND_PAIRS)
            extra[:, j:j + m.shape[0], i:i + m.shape[1]][:, m] = GUARD
    if pairs:                                       # leave the other pads a way out
        for p in b.pads:
            for li, layer in enumerate(layers):
                for poly in p.polys.get(layer, []) if p.net and p.net not in todo else []:
                    j, i, m = gr.mask(poly, ROUND_PAIRS)
                    window = extra[li, j:j + m.shape[0], i:i + m.shape[1]]
                    window[m] = np.maximum(window[m], 1.0)
    os.makedirs(out_dir, exist_ok=True)
    padnet.astype("<i2").tofile(os.path.join(out_dir, "padnet.bin"))
    vpad.astype("<i2").tofile(os.path.join(out_dir, "vpad.bin"))
    vblock.astype(np.uint8).tofile(os.path.join(out_dir, "vblock.bin"))
    pmask.tofile(os.path.join(out_dir, "planes.bin"))
    extra.astype("<f4").tofile(os.path.join(out_dir, "cost.bin"))
    given = {b.layer(k): v for k, v in cfg["layer_cost"].items()}
    cost = [float(given.get(x, 1.15 if x in ("F.Cu", "B.Cu") else 1.0)) for x in layers]
    with open(os.path.join(out_dir, "nets.txt"), "w") as f:
        f.write("KOUROUTE 3\n%d %d %d %g %g %g %g %g %d %d\n" % (gr.nx, gr.ny, nl, gr.g, margin, rqt, rqv,
                                                                 max_drill + rules.h2h + 0.01, len(out), len(pairs)))
        f.write(" ".join("%g" % c for c in cost) + "\n")
        for net, terms in out:
            r = rules(net)
            hn = r["c"] - dh
            f.write("NET %d %d %.4f %.4f %.4f %d\n" % (ids[net], pnum.get(net, 0), r["w"] / 2 + hn, r["vr"] + hn, dw / 2 + hn, len(terms)))
            for cells in terms:
                li, rest = np.divmod(cells, nn)
                jj, ii = np.divmod(rest, gr.nx)
                f.write("T %d " % len(cells) + " ".join("%d %d %d" % t for t in zip(li, jj, ii)) + "\n")
        if pairs:
            from .pairs import problem
            f.write("\n".join(problem(pairs, b, rules, layers, dict(ids=ids, x0=gr.x0, y0=gr.y0), dh)) + "\n")
    print("    grid %dx%dx%d, nets %d, terminals %d, tight pads %d"
          % (gr.nx, gr.ny, nl, len(out), sum(len(t) for _, t in out), tight))
    return {"x0": gr.x0, "y0": gr.y0, "g": gr.g, "ids": ids, "layers": layers, "neck": dw,
            "nets": {str(ids[n]): dict(name=n, neck=dw, **{k: rules(n)[k] for k in ("w", "via", "drill")}) for n, _ in out}}


def join(its):
    par = list(range(len(its)))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a
    cell = np.concatenate([it["cells"] for it in its])
    who = np.repeat(np.arange(len(its)), [len(it["cells"]) for it in its])
    order = np.argsort(cell, kind="stable")
    cell, who = cell[order], who[order]
    same = np.nonzero((cell[1:] == cell[:-1]) & (who[1:] != who[:-1]))[0]
    for a, c in {(int(who[k]), int(who[k + 1])) for k in same}:
        par[find(a)] = find(c)
    groups = {}
    for k, it in enumerate(its):
        groups.setdefault(find(k), []).append(it)
    return list(groups.values())


def centre_line(gr, pad, cells, nn):
    """Cells on the long axis of a pad."""
    ax, ay = pad.axis
    for c in cells:
        j, i = divmod(int(c) % nn, gr.nx)
        d = (gr.x0 + (i + 0.5) * gr.g - pad.x) * ay - (gr.y0 + (j + 0.5) * gr.g - pad.y) * ax
        if abs(d) <= gr.g / 2 + 1e-6:
            yield int(c)
