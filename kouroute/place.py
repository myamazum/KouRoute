"""Place parts of a board: the small two-pad ones, and on request large ones such as ICs; the rest stays where it is.

kpl (src/kpl.c) moves the parts by simulated annealing, several times with different random numbers.  Every result is
then routed for a few rounds on a coarse grid, and the one with the fewest contested cells wins.
Short wires alone make a board harder to route, so the trial routing has the last word.
"""
import contextlib
import copy
import io
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import __version__
from . import geometry as G
from . import padvias, wide
from .board import Board, BoardError
from .config import matches
from .export_grid import WIDE, Grid, export, split_layers
from .output import publish, route_paths
from .render import render_placement
from .reroute import grouped
from .sexpr import Node

GRID, COARSE, ROUNDS = 0.05, 0.1, 8                 # mm: masks for kpl, trial routing; rounds of the trial routing
FEW = 4                                             # from this many large parts on, they are placed first
TRIES = 4                                           # so often, and the best one is kept
MANY_NETS, MANY_PADS = 4, 5                         # ICs and connectors: parts with this many nets or pads get room in front of them
MARK_EDGE = 4.0                                     # mm: alignment marks to the board edge; assembly machines hold the board there
QUIET = threading.Lock()


class Part:
    """A footprint.  mid: centre of its courtyard; box: courtyard size before turning; court, back: outlines on the
    part's own side and on the other one."""


def parts(b):
    out, k = [], 0
    for n in b.root.all("footprint"):
        p, count = Part(), len(n.all("pad"))
        p.node, p.name, p.pads, k = n, n[1].split(":")[-1], b.pads[k:k + count], k + count
        p.x, p.y, p.a = place = b.where(n)
        p.side = 0 if b.names.get(n.val("layer"), n.val("layer")) == "F.Cu" else 1
        p.ref = next((t[2] for t in n.all("property") if t[1] == "Reference"), "") or next((t[2] for t in n.all("fp_text") if t[1] == "reference"), "")
        lines = {"F.CrtYd": [], "B.CrtYd": []}
        for c in n[1:]:
            if isinstance(c, Node) and c and c[0] in ("fp_line", "fp_arc", "fp_circle", "fp_rect", "fp_poly"):
                lay = b.names.get(c.val("layer"), c.val("layer")).replace("Courtyard", "CrtYd")
                if lay in lines:
                    lines[lay].append(b._line(c, c[0][3:]))
        front, back = lines["F.CrtYd"], lines["B.CrtYd"]
        if p.side:
            front, back = back, front
        pts = [q for ln in front for q in ln]
        if not pts:                                 # no courtyard: 0.1 mm around the pads
            for q in p.pads:
                for x, y in [v for polys in q.polys.values() for poly in polys for v in poly]:
                    lx, ly = G.rotate(x - p.x, y - p.y, -p.a)
                    pts += [(lx - 0.1, ly - 0.1), (lx + 0.1, ly + 0.1)]
        if not pts:
            pts = [(0, 0)]
        x1, y1, x2, y2 = min(x for x, _ in pts), min(y for _, y in pts), max(x for x, _ in pts), max(y for _, y in pts)
        p.box, p.local = (x2 - x1, y2 - y1), ((x1 + x2) / 2, (y1 + y2) / 2)
        p.mid = b._place(*p.local, place)
        p.court = [[b._place(x, y, place) for x, y in lp] for lp in loops(front) or [[(x1, y1), (x2, y1), (x2, y2), (x1, y2)]] * (x2 > x1)]
        p.back = [[b._place(x, y, place) for x, y in lp] for lp in loops(back)]
        out.append(p)
    return out


def loops(lines):
    try:
        return G.chain([ln for ln in lines if ln[0] != ln[-1]]) + [ln[:-1] for ln in lines if ln[0] == ln[-1]]
    except ValueError:                              # not closed
        return []


def movable(p, o):
    """Is this one of the parts to place?  -> "" for no, "small", "large", or why it has to stay"""
    small, large = [matches(p.name, o[k]) or matches(p.ref, o[k]) for k in ("parts", "large")]
    if len(p.pads) != 2 or any(q.drill for q in p.pads):
        small = False
    small = small or is_mark(p) and ident(p) in o.get("_left", ())
    if not (small or large) or matches(p.ref, o["stay"]) or p.node.flag("locked"):
        return ""
    if is_mark(p) and (o["marks"] == "stay" or ident(p) in o.get("_set", ())):
        return ""
    if abs(p.a - 90 * round(p.a / 90)) > 0.01:
        return "stands at an odd angle"
    if p.node.get("zone") is not None:
        return "has a zone of its own"
    p.rot = int(round(p.a / 90)) % 4
    return "small" if small else "large"


def ident(p):
    """Tells parts apart that share a reference, as alignment marks often do"""
    return next((p.node.val(k) for k in ("uuid", "tstamp") if p.node.get(k) is not None), p.ref)


def is_mark(p):
    """An alignment mark (fiducial) for the whole board: a bare spot of copper without a net that the assembly machine looks for"""
    kinds = {c.val("property") for c in p.node.all("pad") if c.get("property") is not None}
    if "pad_prop_fiducial_loc" in kinds or any(q.net or q.drill for q in p.pads) or not p.pads:
        return False                                # local marks belong to one IC
    return "pad_prop_fiducial_glob" in kinds or "fiducial" in p.name.lower() or re.match(r"FID\d", p.ref) is not None


def set_marks(b, o, path):
    """Alignment marks stand near the corners, far from each other, before anything else is placed: no net pulls them anywhere.
    Three marks take three corners, two take a diagonal.  Marks that are locked, named in "at" or "stay", or already on the
    board and not to be placed keep their place.  -> marks set, marks for which there was no room"""
    everything, at = parts(b), {r["part"] for r in o["at"]}
    marks = [p for p in everything if is_mark(p) and p.ref not in at and not p.node.flag("locked") and not matches(p.ref, o["stay"])
             and (movable(p, o) in ("small", "large") or beside(b, p))]
    o["_set"], o["_left"] = {ident(p) for p in everything if is_mark(p) and p.ref in at}, set()
    if o["marks"] == "stay" or not marks:
        return [], []
    gr, cx, cy, signs = frame(b, everything, o)
    rest = [p for p in everything if all(p is not m for m in marks) and movable(p, o) not in ("small", "large") and not beside(b, p)]
    _, hard, soft = masks(b, o, gr, rest, signs, cx, cy)
    chosen, poses, left = [], [], []
    for side in (0, 1):
        mine = sorted((p for p in marks if p.side == side), key=lambda p: (p.ref, p.mid[1], p.mid[0]))
        if not mine:
            continue
        r = max(max(p.box) for p in mine) / 2
        spots = [corner_spot(gr, hard[side], soft[side], r, i, j) for j in (0, 1) for i in (0, 1)]      # reading order
        free = [k for k in range(4) if spots[k]]
        if len(mine) == 2 and any(spots[a] and spots[b] for a, b in ((0, 3), (1, 2))):
            free = min(((a, b) for a, b in ((0, 3), (1, 2)) if spots[a] and spots[b]), key=lambda v: spots[v[0]][0] + spots[v[1]][0])
        else:
            free = sorted(sorted(free, key=lambda k: spots[k][0])[:len(mine)])
        for p, k in zip(mine, free):
            chosen.append(p)
            poses.append((spots[k][1], spots[k][2], 0))
        left += mine[len(free):]
    write(b, chosen, poses, path)
    o["_set"], o["_left"] = o["_set"] | {ident(p) for p in chosen}, {ident(p) for p in left}
    return [(p.ref, x, y) for p, (x, y, _) in zip(chosen, poses)], [p.ref for p in left]


def corner_spot(gr, hard, soft, r, i, j):
    """The free place nearest to a corner of the board (i: right, j: bottom) for a mark that needs r around its middle.
    -> how far it is from the wished place, x, y; None if that quarter of the board has no room"""
    w, h = gr.nx * gr.g, gr.ny * gr.g
    k, edge = int(math.ceil(r / gr.g)), max(min(MARK_EDGE, w / 4, h / 4), r)
    px, py = gr.x0 + (np.arange(gr.nx) + 0.5) * gr.g, gr.y0 + (np.arange(gr.ny) + 0.5) * gr.g
    tx, ty = gr.x0 + (w - edge if i else edge), gr.y0 + (h - edge if j else edge)
    okx = (px >= gr.x0 + w / 2) & (px <= tx + gr.g) if i else (px < gr.x0 + w / 2) & (px >= tx - gr.g)
    oky = (py >= gr.y0 + h / 2) & (py <= ty + gr.g) if j else (py < gr.y0 + h / 2) & (py >= ty - gr.g)
    away = np.hypot(px[None, :] - tx, py[:, None] - ty)
    for blocked in (hard | soft, hard):             # better not right in front of the pins of a connector
        s = np.pad(blocked, k + 1, constant_values=True).cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
        n = 2 * k + 1
        full = s[n:, n:] - s[:-n, n:] - s[n:, :-n] + s[:-n, :-n]        # blocked cells in the square around each cell
        good = (full[:gr.ny, :gr.nx] == 0) & okx[None, :] & oky[:, None]
        if good.any():
            a = np.where(good, away, np.inf)
            v, u = np.unravel_index(int(a.argmin()), a.shape)
            return float(a[v, u]), round(float(px[u]), 3), round(float(py[v]), 3)
    return None


def put(b, o, path):
    """The board with the parts of "at" in their places, and what is wrong with them"""
    everything, poses, chosen = parts(b), [], []
    for r in o["at"]:
        found = [p for p in everything if p.ref == r["part"]]
        if len(found) != 1:
            sys.exit('"at": %s part has the reference %s' % ("no" if not found else "more than one", r["part"]))
        p = found[0]
        if p.node.flag("locked"):
            sys.exit('"at": %s is locked in KiCad, so it stays where it is' % p.ref)
        if any(p is q for q in chosen):
            sys.exit('"at" names %s twice' % p.ref)
        if p.node.get("zone") is not None:
            sys.exit('"at": %s has a zone of its own; move it in KiCad' % p.ref)
        chosen.append(p)
        poses.append((float(r["x"]), float(r["y"]), int(round(r.get("angle", 0) / 90)) % 4))
    write(b, chosen, poses, path)


def beside(b, p):
    """Is this part still next to the board, as after "Update PCB from Schematic"?"""
    return bool(p.pads) and not any(G.inside(q.x, q.y, o) for q in p.pads for o in b.outlines)


def clashes(b, refs):
    """What the person or the AI should know about the parts that "at" has put somewhere"""
    def box(p):
        w, h = p.box if round(p.a / 90) % 2 == 0 else p.box[::-1]
        return p.mid[0] - w / 2, p.mid[1] - h / 2, p.mid[0] + w / 2, p.mid[1] + h / 2
    everything, out = parts(b), []
    edge = [f([v[i] for o in b.outlines for v in o]) for f, i in ((min, 0), (min, 1), (max, 0), (max, 1))]
    for p in everything:
        if p.ref not in refs:
            continue
        x1, y1, x2, y2 = box(p)
        over = max(edge[0] - x1, edge[1] - y1, x2 - edge[2], y2 - edge[3])
        if over > 0.01:
            out.append("%s reaches %.1f mm over the edge of the board" % (p.ref, over))
        for q in everything:
            if q is not p and not beside(b, q) and (q.ref not in refs or q.ref > p.ref):
                u1, v1, u2, v2 = box(q)
                if (q.side == p.side or any(t.drill for t in p.pads + q.pads)) and min(x2, u2) - max(x1, u1) > 0.01 and min(y2, v2) - max(y1, v1) > 0.01:
                    out.append("%s and %s overlap" % (p.ref, q.ref))
    return out


def part_value(p):
    return next((t[2] for t in p.node.all("property") if t[1] == "Value"), "") or next((t[2] for t in p.node.all("fp_text") if t[1] == "value"), "")


def listed_parts(b):
    return sorted(parts(b), key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.ref)])


def single_pad_nets(b):
    count = {}
    for q in b.pads:
        if q.net and not q.net.rsplit("/", 1)[-1].startswith("unconnected-"):
            count[q.net] = count.get(q.net, 0) + 1
    return sorted(n for n, k in count.items() if k == 1)


def listing(b, pads=False):
    """Every part in one line, for choosing places and writing settings; with pads, the place and net of each pad too"""
    out = []
    for p in listed_parts(b):
        value = part_value(p)
        nets = sorted({q.net for q in p.pads if q.net})
        out.append("%-6s %-16s %-36s %s %5.1f x %-5.1f at (%.2f, %.2f) %3g deg%s%s  %d pads%s: %s" % (
            p.ref, value, p.name, "FB"[p.side], *p.box, *p.mid, p.a % 360, " locked" * bool(p.node.flag("locked")), " BESIDE THE BOARD" * beside(b, p),
            len(p.pads), " (drilled)" * any(q.drill for q in p.pads),  " ".join(nets)))
        out += ["         pad %-4s (%.2f, %.2f) %s" % (n[1], q.x, q.y, q.net or "-") for n, q in zip(p.node.all("pad"), p.pads)] * pads
    alone = single_pad_nets(b)
    return out + ["nets with only one pad, which lead nowhere: " + " ".join(alone)] * bool(alone)


def pins_out(p, moves=False):
    """ICs and connectors: their pins need room in front of them, and their supply pins a capacitor.  Among parts that stay,
    any with many pads counts.  A power transistor has many pads but few nets, and if it moves, others may come close to it."""
    return len({q.net for q in p.pads if q.net}) >= MANY_NETS or (not moves and len(p.pads) >= MANY_PADS)


def through(p):
    """The box this part blocks on the other side of the board, in its own directions: centre from p.mid, size"""
    pts = [G.rotate(x - p.mid[0], y - p.mid[1], -p.a) for lp in p.back for x, y in lp]
    for q in p.pads:
        if q.drill:
            x, y = G.rotate(q.x - p.mid[0], q.y - p.mid[1], -p.a)
            ring = [G.rotate(u - p.mid[0], v - p.mid[1], -p.a) for poly in q.polys.get("B.Cu" if p.side == 0 else "F.Cu", []) for u, v in poly]
            for u, v in ring + [(x + dx * q.drill / 2, y + dy * q.drill / 2) for dx in (-1, 1) for dy in (-1, 1)]:
                pts += [(u - 0.15, v - 0.15), (u + 0.15, v + 0.15)]
    if not pts:
        return 0, 0, 0, 0
    xs, ys = zip(*pts)
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(xs) - min(xs), max(ys) - min(ys)


def problem(b, cfg, work):
    """Write the input of kpl; -> the parts that move, in its order, and a summary"""
    o, everything = cfg["place"], parts(b)
    why = {id(p): movable(p, o) for p in everything}
    mov = [p for p in everything if why[id(p)] in ("small", "large")]
    rest = [p for p in everything if why[id(p)] not in ("small", "large")]
    for p in rest:
        if why[id(p)]:
            print("    %s stays: it %s" % (p.ref or p.name, why[id(p)]))
    lost = [p.ref or p.name for p in rest if beside(b, p) and not (o["marks"] == "stay" and is_mark(p))]
    if lost:
        sys.exit("these parts stand beside the board, and nothing says where they go: %s\n"
                 'Give each a place with "at", or name it under "parts" or "large" so that it is placed.' % ", ".join(lost))
    if not mov:
        sys.exit('no part to place: "parts" in the "place" settings names footprints or references, such as ["*_0402*", "R*"]')
    gr, cx, cy, signs = frame(b, everything, o)
    layers, planes = split_layers(b, cfg)
    outside, hard, soft = masks(b, o, gr, rest, signs, cx, cy)
    ground = grounds(planes)
    nets, kind = classify(everything, planes, ground, o)
    large = [p for p in mov if why[id(p)] == "large"]
    groups, room = mirrored(mov, signs, cx, cy), capacity(b, gr, outside, rest, set(nets), len(layers))
    os.makedirs(work, exist_ok=True)

    def emit(name, mov, everything, nets, kind, groups, joined, crowd):
        """One problem for kpl.  joined: other names of nets; crowd: more room around a part, for small ones that come later"""
        number = {n: i for i, n in enumerate(nets)}
        net = lambda q: joined.get(q.net, q.net)
        # pins: part (-1: fixed), net, 1 supply pin of an IC or 2 capacitor on a supply, side (2: both), place, size of the pad
        plist, qlist, index, order = [], [], {}, {id(p): i for i, p in enumerate(mov)}
        for p in mov + [p for p in everything if id(p) not in order]:
            i, big, ic = order.get(id(p), -1), why[id(p)] == "large", pins_out(p, id(p) in order)
            if i >= 0:
                plist.append((p.side, *p.mid, p.rot, *p.box, big, max(o["gap_mm"], o["ic_gap_mm"] * (big and ic)),
                              max(o["escape_mm"] * (big and ic), crowd.get(id(p), 0)), *through(p)))
            for q in p.pads:
                if i < 0 and net(q) not in number:
                    continue
                supply = net(q) in number and kind[number[net(q)]] == 1
                tag = 0 if not supply else 1 if ic else 2 if is_cap(p, ground) else 0
                index[id(q)], size = len(qlist), (0, 0)
                if i >= 0:
                    x, y = G.rotate(q.x - p.x, q.y - p.y, -p.a)
                    x, y = x - p.local[0], y - p.local[1]
                    ring = [G.rotate(u - q.x, v - q.y, -p.a) for polys in q.polys.values() for poly in polys[:1] for u, v in poly]
                    size = [max(v) - min(v) for v in zip(*ring)] if ring else size
                else:
                    x, y = q.x, q.y
                qlist.append((i, number.get(net(q), -1), tag, 2 if q.drill else p.side, x, y, *size))
        near, apart = wishes(o, everything, mov, order, ground, qlist, index)
        strips, boxes = [], []
        for r in o["wide"]:
            for n, members in wide.nodes(everything, r, set(joined) | set(nets)).items():
                if len(members) <= 8 and r.get("side") != "both":       # kpl knows strips on one side only
                    strips.append("%g %d %d %s" % (r["width"], r.get("side", "F") == "B", len(members), " ".join(str(index[id(middle(ps))]) for _, ps in members)))
        for p in everything if strips else []:
            for q in p.pads if id(p) not in order else []:
                pts = [v for polys in q.polys.values() for poly in polys for v in poly] or [(q.x + dx * q.drill / 2, q.y + dy * q.drill / 2) for dx in (-1, 1) for dy in (-1, 1)]
                xs, ys = zip(*pts)
                r = max(wide.hole_gap(cfg, 0) - 0.2, 0) if q.npth else 0        # kpl adds 0.2 mm
                boxes.append("%d %d %.4f %.4f %.4f %.4f" % (2 if q.drill else p.side, number.get(net(q), -1), min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r))
        weight = [max([r["weight"] for r in o["short"] if any(matches(m, r["nets"]) for m in [n] + [k for k, v in joined.items() if v == n])] or [1]) for n in nets]
        with open(os.path.join(work, name), "w") as f:
            f.write("KPL4 %d %d %g %.6f %.6f %.6f %.6f %g %g %d %d %d %d %d %d %d %d\n" % (gr.nx, gr.ny, gr.g, gr.x0, gr.y0, cx, cy, o["gap_mm"], o["good_gap_mm"],
                                                                                     len(plist), len(qlist), len(nets), len(groups), len(near), len(apart), len(strips), len(boxes)))
            f.writelines("%d %.6f %.6f %d %.4f %.4f %d %g %g %.4f %.4f %.4f %.4f\n" % p for p in plist)
            f.writelines("%d %g\n" % k for k in zip(kind, weight))
            f.writelines("%d %d %d %d %.6f %.6f %.3f %.3f\n" % q for q in qlist)
            f.writelines("%d %s\n" % (len(g), " ".join("%d %d %d %d" % m for m in g)) for g in groups)
            f.write(" ".join("%.3f" % v for v in room.reshape(-1)) + "\n")
            f.write("\n".join(near + apart + strips + boxes) + "\n")
    emit("place.txt", mov, everything, nets, kind, groups, {}, {})
    first = FEW <= len(large) < len(mov)
    if first:                                       # the large parts alone, which kpl places before the small ones
        small = [p for p in mov if why[id(p)] == "small"]
        joined, crowd = without(small, large, nets, kind)
        some = [i for i, n in enumerate(nets) if n not in joined]
        at, big = {id(p): i for i, p in enumerate(large)}, [[m for m in g if why[id(mov[m[0]])] == "large"] for g in groups]
        emit("large.txt", large, [p for p in everything if why[id(p)] != "small"], [nets[i] for i in some], [kind[i] for i in some],
             [[(at[id(mov[m[0]])], *m[1:]) for m in g] for g in big if g], joined, crowd)
    elif os.path.exists(os.path.join(work, "large.txt")):
        os.remove(os.path.join(work, "large.txt"))
    with open(os.path.join(work, "fixed.bin"), "wb") as f:
        for a in hard + soft:
            f.write(a.astype(np.uint8).tobytes())
    return mov, dict(moving=len(mov), large=len(large), first=first and sum(why[id(mov[g[0][0]])] == "large" for g in groups), staying=len(rest), groups=len(groups), mirrored=sum(len(g) > 1 for g in groups),
                     supplies=[n for n, k in zip(nets, kind) if k == 1])


def frame(b, everything, o):
    """-> the grid over the board, and the mirror axes"""
    xs, ys = zip(*[q for poly in b.outlines for q in poly])
    gr = Grid(min(xs), min(ys), max(xs), max(ys), GRID)
    holes = [q for q in b.pads if q.npth] or [q for p in everything if "MountingHole" in p.name for q in p.pads]
    if o["center"]:
        cx, cy = o["center"]
    elif holes:
        cx, cy = sum(q.x for q in holes) / len(holes), sum(q.y for q in holes) / len(holes)
    else:
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return gr, cx, cy, [(1, 1)] + [(-1, 1)] * ("x" in o["mirror"]) + [(1, -1)] * ("y" in o["mirror"]) + [(-1, -1)] * (o["mirror"] == "xy")


def middle(pads):
    """Of the pads of a part on one net: a large one if there is one, else the one in the middle"""
    size = [sum(abs(wide.area(poly)) for polys in q.polys.values() for poly in polys[:1]) for q in pads]
    if max(size) > 2 * sorted(size)[len(size) // 2]:
        return pads[size.index(max(size))]
    cx, cy = sum(q.x for q in pads) / len(pads), sum(q.y for q in pads) / len(pads)
    return min(pads, key=lambda q: math.hypot(q.x - cx, q.y - cy))


def wishes(o, everything, mov, order, ground, qlist, index):
    """The "near" and "apart" settings as lines for kpl"""
    near, apart, rest = [], [], [p for p in everything if id(p) not in order]
    for r in o["near"]:
        for p in everything:
            for q in p.pads if matches(p.ref, r["part"]) else []:
                if q.net and q.net not in ground and matches(q.net, r.get("nets", "*")):
                    to = [t for f in everything if f is not p and matches(f.ref, r["to"]) for t in f.pads if t.net == q.net]
                    w = r.get("weight", 1) / sum(t.net == q.net for t in p.pads)
                    if to and qlist[index[id(q)]][0] >= 0:
                        near.append("%d %g %g %d %s" % (index[id(q)], r["mm"], w, len(to), " ".join(str(index[id(t)]) for t in to)))
                    elif to and any(qlist[index[id(t)]][0] >= 0 for t in to):         # seen from the one that moves
                        t = min(to, key=lambda t: (qlist[index[id(t)]][0] < 0, math.hypot(t.x - q.x, t.y - q.y)))
                        near.append("%d %g %g 1 %d" % (index[id(t)], r["mm"], w, index[id(q)]))
    for r in o["apart"]:
        for p in mov:
            for f in everything if matches(p.ref, r["part"]) else []:
                if f is not p and matches(f.ref, r["from"]) and not (id(f) in order and order[id(f)] < order[id(p)] and matches(f.ref, r["part"]) and matches(p.ref, r["from"])):
                    w, h = f.box if round(f.a / 90) % 2 == 0 else f.box[::-1]
                    apart.append("%d %d %g %.4f %.4f %.4f %.4f" % (order[id(p)], order.get(id(f), -1), r["mm"], f.mid[0] - w / 2, f.mid[1] - h / 2, w, h))
        for p in rest:
            for f in mov if matches(p.ref, r["part"]) else []:
                if matches(f.ref, r["from"]):
                    w, h = p.box if round(p.a / 90) % 2 == 0 else p.box[::-1]
                    apart.append("%d -1 %g %.4f %.4f %.4f %.4f" % (order[id(f)], r["mm"], p.mid[0] - w / 2, p.mid[1] - h / 2, w, h))
    return near, apart


def without(small, large, nets, kind):
    """What is left of the board without its small parts: signal nets joined through them, and room that they will need"""
    signal, joined = {n for n, k in zip(nets, kind) if k == 0}, {}

    def end(n):
        while n in joined:
            n = joined[n]
        return n
    for p in small:
        u, v = end(p.pads[0].net), end(p.pads[-1].net)
        if u != v and u in signal and v in signal:
            joined[v] = u
    joined = {n: end(n) for n in joined}
    size, need = {}, {}
    for p in large:
        for n in {q.net for q in p.pads}:
            size.setdefault(n, []).append(p)
    for p in small:                                 # a small part will stand by a large one it shares a net with
        near = [f for n in sorted({q.net for q in p.pads} & signal) for f in size.get(n, []) if f.side == p.side]
        for f in near[:1]:
            need[id(f)] = need.get(id(f), 0) + p.box[0] * p.box[1] * 1.5
    return joined, {id(p): min(need[id(p)] / (2 * sum(p.box)), 2.0) for p in large if id(p) in need}


def masks(b, o, gr, rest, signs, cx, cy):
    """Where no part may stand (front, back), and where one is unwelcome because pins need the room"""
    gap = max(float(o["gap_mm"]), 1e-6)

    def stamp(a, poly, r=1e-6):
        j, i, m = gr.mask(poly, r)
        a[j:j + m.shape[0], i:i + m.shape[1]] |= m
    outside = np.ones((gr.ny, gr.nx), bool)
    for poly in b.outlines:
        j, i, m = gr.mask(poly)
        outside[j:j + m.shape[0], i:i + m.shape[1]] &= ~m
    for poly in b.holes:
        stamp(outside, poly)
    for poly in b.outlines + b.holes:
        gr.near_line(outside, poly, float(o["edge_mm"]))
    hard, soft = [outside.copy(), outside.copy()], [np.zeros_like(outside), np.zeros_like(outside)]
    for p in rest:
        for lp in p.court:
            ic = pins_out(p)
            stamp(hard[p.side], lp, max(gap, float(o["ic_gap_mm"]) * ic))
            if ic:
                stamp(soft[p.side], lp, gap + float(o["escape_mm"]))
        for lp in p.back:                           # some parts, such as mounting holes, need room on both sides
            stamp(hard[1 - p.side], lp, gap)
        for q in p.pads:
            if q.drill:                             # goes through the board: nothing on either side
                for a in hard:
                    stamp(a, [(q.x, q.y)], q.drill / 2 + 0.25)
            for s, lay in enumerate(("F.Cu", "B.Cu")):
                if q.drill or not p.court:
                    for poly in q.polys.get(lay, []):
                        stamp(hard[s], poly, 0.25)
    for n in b.root.all("zone"):                    # rule areas that forbid footprints
        k = n.get("keepout")
        if k is not None and k.val("footprints") == "not_allowed":
            z = b._zone(n, None)
            for s, lay in enumerate(("F.Cu", "B.Cu")):
                if lay in z.layers:
                    for poly in z.outline:
                        stamp(hard[s], poly)
    for k in o["keepouts"]:
        x1, y1, x2, y2 = k["box"]
        for sx, sy in signs:
            c = [(cx + sx * (x - cx), cy + sy * (y - cy)) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))]
            stamp(hard["FB".index(k["side"])], c)
    return outside, hard, soft


def is_cap(p, ground):
    return len(p.pads) == 2 and (p.name.startswith("C_") or re.match(r"C\d", p.ref) is not None) and any(q.net in ground for q in p.pads)


def grounds(planes):
    return [n for n in planes if re.search("GND|VSS|EARTH", n.upper())] or list(planes)


def classify(everything, planes, ground, o):
    """-> nets with something to join, and their kind: 0 signal, 1 supply, 2 ground plane"""
    pads, caps = {}, {}
    for p in everything:
        for q in p.pads:
            if q.net:
                pads[q.net] = pads.get(q.net, 0) + 1
                if q.net not in ground and is_cap(p, ground):
                    caps[q.net] = caps.get(q.net, 0) + 1
    nets = [n for n in sorted(pads) if pads[n] > 1 or n in planes]
    supply = [n in planes or n.rsplit("/", 1)[-1].startswith("+") or caps.get(n, 0) >= 2 or matches(n, o["supplies"]) for n in nets]
    return nets, [2 if n in ground else int(s) for n, s in zip(nets, supply)]


def mirrored(mov, signs, cx, cy):
    """Groups of parts that are mirror images of each other now: [(number, sign x, sign y, half turns), ...]"""
    out, used = [], set()
    for i, p in enumerate(mov):
        if i in used:
            continue
        g = [(i, 1, 1, 0)]
        for sx, sy in signs[1:]:
            tx, ty = cx + sx * (p.mid[0] - cx), cy + sy * (p.mid[1] - cy)
            for j, q in enumerate(mov):
                if j not in used and all(j != m[0] for m in g) and (q.side, q.name) == (p.side, p.name) and math.hypot(q.mid[0] - tx, q.mid[1] - ty) < 0.08:
                    r = 2 - p.rot if sx < 0 else p.rot
                    d = (q.rot - (-r if sy < 0 else r)) % 4
                    if d % 2 == 0:
                        g.append((j, sx, sy, d // 2))
                        break
        if len(g) != len(signs):
            g = g[:1]
        used |= {m[0] for m in g}
        out.append(g)
    return out


def capacity(b, gr, outside, rest, nets, layers):
    """Copper area that tracks can use in every square of 1 mm, all routing layers together"""
    ny, nx, k = math.ceil(gr.ny * gr.g), math.ceil(gr.nx * gr.g), int(round(1 / gr.g))
    free = np.zeros((ny * k, nx * k), np.float32)
    free[:gr.ny, :gr.nx] = ~outside * float(layers)
    for p in rest:
        for q in p.pads:
            for polys in q.polys.values():
                for poly in polys[:1]:
                    j, i, m = gr.mask(poly, 0.1)
                    free[j:j + m.shape[0], i:i + m.shape[1]] -= m
    for p in rest:                                  # pads that stay need room for their vias too
        for q in p.pads:
            if q.net in nets:
                j, i, h = int((q.y - gr.y0) * k), int((q.x - gr.x0) * k), k // 2
                free[max(j - h, 0):max(j + h, 0), max(i - h, 0):max(i + h, 0)] -= 1
    return np.maximum(free.reshape(ny, k, nx, k).sum((1, 3)) * gr.g ** 2, 0)


def write(b, mov, poses, path):
    """The board with the parts in their new places.  Tracks and vias are left out, the rest of the text stays as it is."""
    edits = [(t.node.start, t.node.end, "") for t in b.original] + [(n.start, n.end, "") for n, _ in b.generated]
    edits += [(z.node.start, z.node.end, "") for z in b.zones if z.name == WIDE and z.node is not None]     # of an earlier placement
    for p, (x, y, r) in zip(mov, poses):
        turn = r * 90 - p.a
        if math.hypot(x - p.mid[0], y - p.mid[1]) < 1e-5 and turn % 360 == 0:
            continue
        dx, dy = G.rotate(*p.local, r * 90)
        x, y, t = x - dx, y - dy, p.node.get("transform")
        if t is None:
            c = p.node.get("at")
            edits.append((c.start, c.end, "(at %.6f %.6f %g)" % (x, y, r * 90)))
        else:                                       # KiCad 11
            c, a = t.get("translate"), t.get("rotate")
            edits.append((c.start, c.end, "(translate %.6f %.6f)" % (x, y) + " (rotate %g)" % (r * 90) * (a is None)))
            if a is not None:
                edits.append((a.start, a.end, "(rotate %g)" % (r * 90)))
        for c in p.node[1:]:                        # pads and texts hold their angle on the board, not on the part
            if isinstance(c, Node) and c and c[0] in ("pad", "fp_text", "property") and c.get("at") is not None and turn % 360:
                at, v = c.get("at"), c.nums("at")
                edits.append((at.start, at.end, "(at %s %s %g)" % (at[1], at[2], ((v[2] if len(v) > 2 else 0) + turn) % 360)))
    out, pos = [], 0
    for start, end, new in sorted(edits):
        out += [b.text[pos:start], new]
        pos = end
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(out) + b.text[pos:])


def anneal(kpl, work, moves, seed, large=0):
    """-> places of the parts, and the figures kpl gives for the input and for the result.  large: moves for the large parts alone"""
    def run(name, out, moves, seed, *more):
        p = subprocess.run([kpl, os.path.join(work, name), os.path.join(work, "fixed.bin"), out, "--moves", str(moves), "--seed", str(seed), *more],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        if p.returncode:
            sys.exit("kpl failed: " + p.stderr.strip())
        return {q["tag"]: q for q in map(json.loads, p.stdout.splitlines())}
    out, more = os.path.join(work, "seed%d.txt" % seed), []
    if large:                                       # the large parts first, several times: how they lie decides the most
        first = [os.path.join(work, "seed%d_large%d.txt" % (seed, i)) for i in range(TRIES)]
        cost = [run("large.txt", f, large, 1000 * seed + i, "--w", "decap=0", "--t0", "30")["placed"] for i, f in enumerate(first)]
        more = ["--large", min(zip(cost, first), key=lambda v: v[0]["cost"] + 100 * v[0]["hard"])[1]]
    rows = run("place.txt", out, moves, seed, *more)
    with open(out) as f:
        return [(float(x), float(y), int(r)) for x, y, r in map(str.split, f)], rows


def add_wide(path, cfg):
    """Draw the strips of wide copper into a placed board.  -> what became of each"""
    if not cfg["place"]["wide"]:
        return []
    b = Board(path)
    found = wide.strips(b, parts(b), cfg)
    wide.draw(b, found)
    b.save(path)
    return [{k: v for k, v in s.items() if k != "shapes"} for s in found]


def trial(pfr, path, cfg, work):
    """Route a few rounds on a coarse grid.  -> cells that several nets still want, and nets without any way"""
    from .cli import add_planes
    cfg, b, r = dict(copy.deepcopy(cfg), grid_mm=COARSE), Board(path), cfg["router"]
    with QUIET, contextlib.redirect_stdout(io.StringIO()):      # stdout is shared by the threads
        add_planes(b, cfg)
        for z in b.zones:                           # the planes are not filled yet; the outline is close enough here
            if not z.rule:
                z.fills = {lay: list(z.outline if z.name == WIDE else b.outlines) for lay in z.layers}
        padvias.stitch(b, cfg)
        if not export(b, work, cfg)["nets"]:
            return dict(contested=0, blocked=0)
    p = subprocess.run([str(v) for v in (pfr, work, os.path.join(work, "routes.txt"), "--iters", ROUNDS, "--time", 90, "--pf", r["pf_start"],
                                         "--pf-mul", r["pf_mul"], "--pf-max", r["pf_max"], "--history", r["history"], "--via-cost", r["via_cost"],
                                         "--max-expand", r["max_expand"])], stderr=subprocess.PIPE, universal_newlines=True)
    rows = re.findall(r"conflict_cells (\d+) nets_in_conflict \d+ failed (\d+)", p.stderr)
    if p.returncode or not rows:
        sys.exit("pfr failed: " + p.stderr.strip())
    return dict(contested=int(rows[-1][0]), blocked=int(rows[-1][1]))


def difficulty(t, row):
    """For choosing: a connection without a way counts as 200 cells, a millimetre too far from a partner as 5,
    and nets that should be short count by their length and weight.  A strip of wide copper that does not get through counts as 300,
    one that gets narrower by what it lacks"""
    return t["contested"] + 200 * t["blocked"] + 5 * row["near"] + 0.2 * row["short"] + sum(100 * (s["asked"] - s["width"]) if s["joined"] else 300 for s in t["strips"])


def too_far(everything, ground, o, slack=1.0):
    """[(distance, goal, part, other part, net), ...] of the "near" goals that are missed by more than the slack"""
    out = {}
    for p in everything:
        for q in p.pads:
            for i, r in enumerate(o["near"]):
                if q.net and q.net not in ground and matches(p.ref, r["part"]) and matches(q.net, r.get("nets", "*")):
                    d = [(math.hypot(q.x - t.x, q.y - t.y), f.ref) for f in everything if matches(f.ref, r["to"]) for t in f.pads if f is not p and t.net == q.net]
                    if d:                           # of several pads on the same net, the nearest one counts
                        key = i, id(p), q.net
                        out[key] = min(out.get(key, (1e9,)), (round(min(d)[0], 1), r["mm"], p.ref, min(d)[1], q.net))
    return sorted((v for v in out.values() if v[0] > v[1] + slack), reverse=True)


FIGURES = ("wire %(wire).0f mm, crossings %(crossings)d, supply pins to capacitors %(decap).0f mm, "
           "too far from its partner %(near).0f mm, lined up %(aligned)d of %(parts)d")


def cmd_place(a, cfg):
    from .cli import binary, copy_rules
    src = Path(os.path.abspath(a.board))
    if a.output and Path(os.path.abspath(a.output)) == src:
        sys.exit("the output must not overwrite the input board")
    out, work = route_paths(src, a.output or src.with_name(src.stem + "_placed.kicad_pcb"), None)
    b = Board(str(src))
    if b.tracks and not a.drop_tracks:
        sys.exit("the board has %d tracks and vias, which do not fit any more once parts move.\n"
                 "Place first and draw tracks afterwards, or add --drop-tracks to leave them out of the new board." % len(b.tracks))
    # Removing a grouped track would leave dangling UUIDs. The placer cannot
    # retain locked copper or regenerate tuning patterns after moving a part.
    members = grouped(b)
    if b.generated or any(t.node.flag("locked") or t.uid in members for t in b.tracks):
        raise BoardError("place cannot discard locked or grouped tracks, vias or tuning patterns")
    for zone in b.zones:
        if zone.name == WIDE and zone.node is not None:
            uid = zone.node.val("uuid", zone.node.val("tstamp", ""))
            if zone.node.flag("locked") or uid in members:
                raise BoardError("place cannot discard locked or grouped wide copper zones")
    kpl, pfr, t0 = binary("kpl"), binary("pfr"), time.time()
    work.mkdir(parents=True)
    track_count = len(b.tracks)
    if cfg["place"]["at"]:                          # connectors, holes and whatever else has a set place
        first = os.path.join(work, "at.kicad_pcb")
        put(b, cfg["place"], first)
        copy_rules(src, first)
        b = Board(first)
        print("parts put where the settings say: %d" % len(cfg["place"]["at"]))
    first = os.path.join(work, "marks.kicad_pcb")
    marks, left = set_marks(b, cfg["place"], first)
    if marks:
        copy_rules(src, first)
        b = Board(first)
        print("alignment marks near the corners: " + ", ".join("%s (%.2f, %.2f)" % (r or "?", x, y) for r, x, y in marks))
    if left:
        print("    no free corner for the alignment marks %s; they are placed like other parts" % ", ".join(left))
    mov, info = problem(b, cfg, work)
    info["dropped_tracks_and_vias"] = track_count
    placed_at = {r["part"] for r in cfg["place"]["at"]}
    heap = bool(placed_at) or any(beside(b, p) for p in mov)         # then there is no old placement to compare with
    for line in clashes(b, placed_at):
        print("    " + line)
    print("parts to place %(moving)d (%(large)d large, %(mirrored)d mirrored groups), parts that stay %(staying)d" % info, flush=True)

    def one(seed):
        poses, rows = anneal(kpl, work, a.moves or max(20000, 1000 * info["groups"]), seed, (a.moves or max(20000, 2000 * info["first"])) * (info["first"] > 0))
        path = os.path.join(work, "seed%d.kicad_pcb" % seed)
        write(b, mov, poses, path)
        copy_rules(src, path)
        return dict(seed=seed, path=path, now=rows["input"], new=rows["placed"])
    start = os.path.join(work, "input.kicad_pcb")
    write(b, mov, [(*p.mid, p.rot) for p in mov], start)
    copy_rules(src, start)
    with ThreadPoolExecutor(max(1, a.jobs)) as ex:
        res = list(ex.map(one, range(a.seed, a.seed + max(1, a.seeds))))
        if not heap:
            print("    now:    " + FIGURES % res[0]["now"])
        for r in res:
            print("    seed %d: " % r["seed"] + FIGURES % r["new"], flush=True)
        def test(path):
            found = add_wide(path, cfg)
            return dict(trial(pfr, path, cfg, os.path.splitext(path)[0] + "_grid"), strips=found)
        good = [r for r in res if r["new"]["hard"] < 1e-6] or res
        tests = [None] * (heap > 0) + list(ex.map(test, [start] * (not heap) + [r["path"] for r in good]))
    print("trial routing, %d rounds (contested cells + connections without a way):" % ROUNDS)
    rows = [("now" if r is None else "seed %d:" % r["seed"], t) for r, t in zip([None] + good, tests) if t]
    print("    " + ", ".join("%s %d+%d" % (n, t["contested"], t["blocked"]) for n, t in rows))
    if rows[-1][1]["strips"]:
        print("wide copper, %d strips (as wide as asked + narrower + not possible):" % len(rows[-1][1]["strips"]))
        print("    " + ", ".join("%s %d+%d+%d" % ((n,) + tuple(wide.count(t["strips"]))) for n, t in rows))
    best, test = min(zip(good, tests[1:]), key=lambda v: difficulty(v[1], v[0]["new"]))
    chosen = Path(best["path"])
    placed = parts(Board(str(chosen)))
    files = [(chosen, out)]
    for ext in (".kicad_pro", ".kicad_dru"):
        sidecar = chosen.with_suffix(ext)
        if sidecar.is_file():
            files.append((sidecar, out.with_suffix(ext)))
    overlaps = best["new"]["hard"] > 1e-6
    figures = [dict({k: v for k, v in r.items() if k in ("wire", "crossings", "decap", "near", "apart", "aligned", "parts")}, **t) if t else None
               for r, t in ((best["now"], tests[0]), (best["new"], test))]
    result = work / "placement.json"
    with result.open("w", encoding="utf-8") as f:
        json.dump(dict(info, seed=best["seed"], overlaps=overlaps, before=figures[0], after=figures[1], version=__version__,
                       seconds=round(time.time() - t0, 1)), f, indent=1, ensure_ascii=False)
    if not a.no_render:
        old, new = Board(start), Board(str(chosen))
        svg = work / "placement.svg"
        render_placement(b, None if heap else parts(b), parts(new),
                         [p.ref in placed_at or ident(p) in cfg["place"]["_set"] or any(p.node is m.node for m in mov) for p in parts(b)],
                         svg, [[z for z in v.zones if z.name == WIDE] for v in (old, new)])
        files.append((svg, out.with_suffix(".svg")))
    far = too_far(placed, grounds(split_layers(b, cfg)[1]), cfg["place"])
    files.append((result, out.with_name(out.stem + "_result.json")))
    publish(files)
    preview = out if a.no_render else out.with_suffix(".svg")
    print("\n%s\n  seed %d, %.0f s.  Look at %s before routing." % (out, best["seed"], time.time() - t0, preview.name))
    for d, goal, ref, other, net in far[:8]:
        print("  %s is %.1f mm from %s on %s; the goal was %g mm" % (ref, d, other, net, goal))
    if len(far) > 8:
        print("  and %d more parts are too far from their partner" % (len(far) - 8))
    for line in wide.lacking(test["strips"]):
        print("  " + line)
    if tests[0] and (test["blocked"], test["contested"]) > (tests[0]["blocked"], tests[0]["contested"]):
        print("  note: the placement you had looks easier to route than this one")
    if overlaps:
        print("  some parts still overlap: there is not enough room for them")
    return int(overlaps)
