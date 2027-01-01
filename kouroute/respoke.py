"""Pads that still have too few spokes because tracks close them in: take the tracks out of the way, and route those again.

Each pad gets a short track to a via of its own net, in the direction where the fewest other nets are in the way, and the
room that the zone needs around that via.  A step counts only if KiCad's DRC says that the board got better by it.
"""
import math
import time

from . import geometry as G
from .board import Board, Track
from .clean import box
from .drc import summary
from .padvias import fits
from .spokes import TURNS, Spokes, gap, meets, starved

FAR, ROOM, SKIN = 1.5, 0.15, 0.13                    # mm: the via, at most so far from the pad; half the width of zone around it; from the gap to its middle


class Plan:
    def __init__(self, pad, net, layer, new, spot, radius, nets):
        self.pad, self.net, self.layer, self.new, self.spot, self.radius, self.nets = pad, net, layer, new, spot, radius, nets


def plans(board, cfg, spots, keep, held, failed=()):
    """-> [Plan, ...], one for every pad that can be helped; their new tracks are on the board then.
    keep: ids of tracks that must stay; held: plans that are carried out;
    failed: plans that did not work, so another direction is needed"""
    room, out = Spokes(board, cfg), []
    for p in board.pads:
        if p.net and any(math.dist((p.x, p.y), s) < 0.01 for s in spots):
            for layer in p.polys:
                new = plan(board, cfg, room, p, layer, keep, held + out, failed)
                if new:                             # the next ones must keep off these, or may share the via
                    out.append(new)
                    board.tracks = board.tracks + new.new
                    keep = keep | {t.uid for t in new.new}
    return out


def plan(board, cfg, room, p, layer, keep, held, failed=()):
    see = room.look(p, layer)
    if not see or not (see.ways or see.idle) or len(see.ways) >= board.rules.spokes:
        return None
    r, everything = room.rules(p.net), board.tracks
    c, w, size, drill = (p.x, p.y), min(see.bridge, r["w"]), r["via"], r["drill"]
    radius = see.clearance + ROOM
    loose = [t for t in everything if t.uid not in keep and t.net != p.net and t.net not in cfg["planes"]]
    ids = {t.uid for t in loose}
    mine = [t.pts[0] for t in everything if t.via and t.net == p.net]
    near = [(t, room.rules(t.net)["c"] if t.net else 0, t.polys(), box(t.pts)) for t in loose if meets(box(t.pts), see.win, 2)]
    best = None
    try:
        board.tracks = [t for t in everything if t.uid not in ids]          # what cannot be moved
        ends = [(q, False) for q in mine if see.relief + SKIN < see.out(q) <= FAR]
        for k in range(2 * TURNS):
            dx, dy = math.cos(math.pi * k / TURNS), math.sin(math.pi * k / TURNS)
            for n in range(1, 120):
                q = round(p.x + dx * n * 0.05, 6), round(p.y + dy * n * 0.05, 6)
                d = see.out(q)
                if d > FAR:
                    break
                if d > see.relief + SKIN:
                    ends.append((q, True))
        for q, fresh in ends:
            least = 0.3 * fresh + 0.1 * see.out(q)  # even with nothing in the way
            if best and least >= best[0]:
                continue
            cross = see.ring(q)
            if min((math.dist(cross, v) for way in see.ways for v in way), default=w) < w:
                continue                            # there is a spoke in that direction already
            if any(h.net != p.net and h.layer == layer and G.distance(*h.spot, *c, *q) < h.radius + w / 2 for h in held):
                continue
            if any(f.pad == c and f.layer == layer and math.dist(f.spot, q) < 0.4 for f in failed):
                continue
            wide = max(size, drill + 2 * (room.rules.hole - r["c"]))
            frame, block = box([c, q]), set()
            for t, own, polys, bb in near:
                if t.net not in block and meets(bb, frame, 1.2) and hit(t, polys, c, q, layer, w, max(own, r["c"]), radius, wide if fresh else 0, drill, room.rules):
                    block.add(t.net)
            score = len(block) + least
            if best and score >= best[0]:
                continue
            if any(x == layer and o.net != p.net and meets(bb, see.win, 1) and gap(q, q, s) < radius for o, x, s, bb in room.pads):
                continue
            if not room.free(p, c, q, w, layer, see.win) or fresh and not fits(board, room, p, q, size, drill, layer, None):
                continue
            if fresh and any(meets(bb, (*q, *q), size) and gap(q, q, s) < size / 2 + 0.05 for _, _, s, bb in room.pads):
                continue
            best = score, q, fresh, block
    finally:
        board.tracks = everything
    if not best:
        return None
    _, q, fresh, block = best
    return Plan(c, p.net, layer, [Track(p.net, [c, q], w, layer)] + [Track(p.net, [q], size, None, drill)] * fresh, q, radius, block)


def hit(t, polys, c, q, layer, w, clear, radius, via, drill, rules):
    """Is this track in the way of the new track c-q, of the zone around its end, or of a new via there?"""
    for poly in polys:
        if (t.via or t.layer == layer) and (gap(c, q, poly) < clear + w / 2 + 0.02 or gap(q, q, poly) < radius + 0.02):
            return True
        if via and gap(q, q, poly) < clear + via / 2 + 0.02:
            return True
    return bool(via) and t.via and math.dist(t.pts[0], q) < (t.drill + drill) / 2 + rules.h2h + 0.02


def improve(path, vio, cfg, keep, again, tries=30, seconds=1200):
    """First the pads with nothing in the way, then the others: all at once, and if that does not work, half of them, and so on.
    A single pad may try other directions, and last of all move more of its neighbours.  -> (path, violations) of the best board
    again(path, plans, held, number, far) routes the board at path once more and returns the same pair."""
    held, failed, used, stop = [], [], 0, time.time() + seconds
    queue = [(starved(vio), False)]
    while queue and used < tries and time.time() < stop:
        spots, far = queue.pop(0)
        spots = [q for q in spots if any(math.dist(q, v) < 0.01 for v in starved(vio))]
        todo = plans(Board(path), cfg, spots, keep, held, [] if far else failed) if spots else []
        easy = [p for p in todo if not p.nets]
        if easy and len(easy) < len(todo):
            queue.insert(0, (sorted({p.pad for p in todo if p.nets}), far))
            todo = easy
        if not todo:
            continue
        used += 1
        pads = sorted({p.pad for p in todo})
        new = again(path, todo, held, used, far)
        helped = not any(math.dist(q, v) < 0.01 for q in pads for v in starved(new[1]))
        # as many as before is fine if these pads are helped: another one that lost a spoke may be easier
        if all(a <= b for a, b in zip(worth(new[1]), worth(vio))) and (helped or worth(new[1]) < worth(vio)):
            before = starved(vio)
            path, vio = new
            held += todo
            keep |= {t.uid for p in todo for t in p.new}
            print("    pads with too few spokes to a zone: now %d" % worth(vio)[2], flush=True)
            fresh = [q for q in starved(vio) if not any(math.dist(q, v) < 0.01 for v in before)]
            queue += [(fresh, False)] if fresh else []
        elif len(pads) > 1:
            queue[:0] = [(pads[:len(pads) // 2], far), (pads[len(pads) // 2:], far)]
        else:
            failed += todo
            tried = sum(p.pad == pads[0] for p in failed)
            if not far:
                queue.append((pads, tried >= 3))
    return path, vio


def worth(vio):
    s = summary(vio)
    return s["unconnected"], s["routing_errors"], s["types"].get("starved_thermal", 0), s["other_errors"]
