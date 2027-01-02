"""Differential pairs and equal lengths.

The nets that the settings name under "pairs" and "match" are routed before all others, while there is room: pfr draws
both tracks of a pair side by side, then the shorter ones get small bends (tune.py).  After that they stay as they are.
"""
import collections
import math
import re

from . import drc
from .board import Track
from .config import ConfigError, matches, rule_for
from .export_grid import Rules, split_layers
from .place import parts
from .tune import Lengths, bent, tune

OTHER = {"+": "-", "-": "+", "P": "N", "N": "P", "p": "n", "n": "p"}
LOOSER = {"P": "M", "M": "P", "p": "m", "m": "p"}    # USB_DP and USB_DM: a pair for people, but not for KiCad


class Pair:
    """nets: the positive and the negative one; w, s: width, distance of the middle lines; ports: what pfr may start from"""

    def __init__(self, nets, **kw):
        self.nets, self.ports, self.edges, self.ways, self.note = nets, [], [], [], ""
        self.__dict__.update(kw)

    @property
    def name(self):
        return " / ".join(self.nets)


class Way:
    """From one part to the next.  ends: the pads (positive, negative) at both ends; runs: [(layer, side, points of the middle line)]"""

    def __init__(self, ends):
        self.ends, self.runs, self.tracks, self.bumps = ends, [], [], {}


def partner(net, nets):
    """-> the other net of a pair, and whether KiCad sees them as a pair too"""
    for table, known in ((OTHER, True), (LOOSER, False)):
        k = len(net) - 1                            # the letter may be followed by a number: D_P0
        while k >= 0 and (net[k].isdigit() or net[k] == "_"):
            k -= 1
        if k > 0 and net[k] in table:
            other = net[:k] + table[net[k]] + net[k + 1:]
            if other in nets:
                return other, known
    return None, False


def named(board, cfg):
    """-> [(positive net, negative net, its settings, does KiCad know the pair)]"""
    nets, out = {p.net for p in board.pads if p.net}, []
    for rule in cfg["pairs"]:
        mine, found = sorted(n for n in nets if matches(n, rule["nets"])), 0
        taken = {n for v in out for n in v[:2]}
        for n in mine:
            other, known = partner(n, nets)
            if not other and len(mine) == 2:        # two nets named one by one
                other = mine[1 - mine.index(n)]
            if other in mine:
                found += 1
                if n not in taken and other not in taken:
                    first = [x for x in (n, other) if re.search(r"[pP+][0-9_]*$", x)] or [n]
                    out.append((first[0], other if first[0] == n else n, rule, known))
                    taken |= {n, other}
        if not found:
            raise ConfigError('"pairs": no two nets that belong together match %s' % rule["nets"])
    return out


def likely(board):
    """Pairs by the names of the nets that the settings do not mention"""
    nets = {p.net for p in board.pads if p.net}
    return sorted({tuple(sorted((n, partner(n, nets)[0]))) for n in nets if partner(n, nets)[0]})


def prepare(board, cfg):
    """Which pairs are there, with what width and distance?  Puts the widths into cfg["net_rules"] for the rest of the run."""
    out = []
    drawn = {t.net for t in board.tracks}
    for p, n, rule, known in named(board, cfg):
        if p in cfg["planes"] or n in cfg["planes"]:
            raise ConfigError('"pairs": %s / %s: a plane cannot be part of a pair' % (p, n))
        if {p, n} & drawn:
            print("    %s / %s has tracks already: not routed as a pair" % (p, n))
            continue
        width, gap, via_gap = board.rules.pair(p)
        floor = min(gap, board.rules.sizes(p)[1]) if known else board.rules.sizes(p)[1]
        w, want = float(rule.get("width", width)), float(rule.get("gap", gap))
        if w < board.rules.min_width - 1e-9:
            raise ConfigError('"pairs": %s / %s: %g mm wide, but the board allows no track below %g mm' % (p, n, w, board.rules.min_width))
        pair = Pair((p, n), w=w, gap=max(want, floor, board.rules.min_clearance), skew=float(rule.get("skew", 0.2)))
        if pair.gap > want + 1e-9:
            pair.note = "gap %g mm instead of %g: the board's rules allow no less" % (pair.gap, want)
        pair.s, pair.via_gap = w + pair.gap, max(float(rule.get("via_gap", via_gap)), board.rules.sizes(p)[1])
        pair.layers = rule.get("layers")
        for net in (p, n):
            cfg["net_rules"] = [dict({k: v for k, v in rule_for(cfg, net).items() if k != "retry_width"}, nets=[net], width=w)] + cfg["net_rules"]
        ports(board, pair)
        if pair.edges:
            out.append(pair)
        else:
            print("    %s: the two nets do not lead to the same places, so they are not routed as a pair" % pair.name)
    return out


def ports(board, pair):
    """Where can the pair start and end?  At parts that have pads of both nets, and at two parts that have one each"""
    ends, single = [], ([], [])
    for part in parts(board):
        own = [[q for q in part.pads if q.net == n and not q.npth] for n in pair.nets]
        if all(own):
            d = {(a, c): math.dist((a.x, a.y), (c.x, c.y)) for a in own[0] for c in own[1]}
            ends.append([v for v in d if d[v] <= min(d.values()) * 1.2 + 0.01])
        else:
            for k in (0, 1):
                single[k].extend(own[k][:1])
    for _, a, c in sorted(((math.dist((a.x, a.y), (c.x, c.y)), i, j) for i, a in enumerate(single[0]) for j, c in enumerate(single[1]))):
        if single[0][a] and single[1][c]:
            ends.append([(single[0][a], single[1][c])])
            single[0][a] = single[1][c] = None

    def middle(v):
        return sum(q.x for c in v for q in c) / len(v) / 2, sum(q.y for c in v for q in c) / len(v) / 2
    pair.ports, inside = ends, {0}
    while len(inside) < len(ends):                  # the shortest tree over the parts
        a, c = min(((a, c) for a in inside for c in range(len(ends)) if c not in inside), key=lambda v: math.dist(middle(ends[v[0]]), middle(ends[v[1]])))
        inside.add(c)
        near = [math.dist((v[0][0].x, v[0][0].y), (v[0][1].x, v[0][1].y)) for v in (ends[a], ends[c])]
        pair.edges.append((a, c) if near[0] <= near[1] else (c, a))     # pfr starts evenly from the first one: the finer pads


def problem(pairs, b, rules, layers, grid, half):
    """The PAIR lines of nets.txt, see read_pair() in pfr.c.  half: half of the smallest clearance"""
    for p in pairs:
        r = rules(p.nets[0])
        wanted = [b.layer(x) for x in p.layers] if p.layers else layers
        mask = sum(1 << k for k, x in enumerate(layers) if x in wanted)
        if not mask:
            raise ConfigError('"pairs": none of the layers of %s is a routing layer' % p.name)
        vias = max(p.s, r["via"] + p.via_gap, r["drill"] + rules.h2h + 0.01)
        hn = r["c"] - half
        yield "PAIR %d %d %.4f %.4f %.4f %.4f %d %d %d" % (grid["ids"][p.nets[0]], grid["ids"][p.nets[1]], r["w"] / 2 + hn, r["vr"] + hn,
                                                           p.s, vias, mask, len(p.ports), len(p.edges))
        for places in p.ports:
            yield "S %d " % len(places) + "  ".join("%.4f %.4f %d" % (q.x - grid["x0"], q.y - grid["y0"], sum(1 << k for k, x in enumerate(layers) if x in q.polys))
                                                    for v in places for q in v)
        yield "E " + " ".join("%d %d" % e for e in p.edges)


def read(path, info, pairs, rules):
    """The routes of the pairs from pfr -> those it could not finish"""
    x0, y0, layers = info["x0"], info["y0"], info["layers"]
    pair, bad = None, []
    todo = {info["ids"][p.nets[0]]: p for p in pairs}
    with open(path) as f:
        for ln in f:
            tk = ln.split()
            if not tk or tk[0] in "VPN" or tk[0] == "NET":
                continue
            if tk[0] == "PAIR":
                pair = todo[int(tk[1])]
                pair.ways, edges = [], iter(pair.edges)
                if int(tk[3]) or int(tk[4]):
                    bad.append(pair)
                continue
            if tk[0] == "R":
                e = next(edges)
                ends = [pair.ports[part][max(0, int(k))] for part, k in zip(e, tk[1:])]
                pair.ways.append(Way(ends))
                pair.ways[-1].open = [int(k) < 0 for k in tk[1:]]
                continue
            way, layer, v = pair.ways[-1], layers[int(tk[1])], [float(x) for x in tk[3 if tk[0] == "C" else 2:]]
            pts = [(round(x0 + a, 6), round(y0 + c, 6)) for a, c in zip(v[::2], v[1::2])]
            if tk[0] == "C":
                way.runs.append((layer, int(tk[2]), pts))
            elif tk[0] == "W":
                r = rules(pair.nets[0])
                way.tracks += [Track(n, [q], r["via"], None, r["drill"]) for n, q in zip(pair.nets, pts)]
            else:
                net = pair.nets["AB".index(tk[0])]
                way.tracks += [Track(net, [a, c], pair.w, layer) for a, c in zip(pts, pts[1:]) if math.dist(a, c) > 1e-6]
    return bad


def shift(pts, r):
    """The line at the distance r beside a polyline: positive to the side of +90 degrees in x, y"""
    pts = [p for k, p in enumerate(pts) if k == 0 or math.dist(p, pts[k - 1]) > 1e-9]
    dirs = [((c[0] - a[0]) / math.dist(a, c), (c[1] - a[1]) / math.dist(a, c)) for a, c in zip(pts, pts[1:])]
    out = []
    for k, (x, y) in enumerate(pts):
        a, c = dirs[max(k - 1, 0)], dirs[min(k, len(dirs) - 1)]
        m = 1 + a[0] * c[0] + a[1] * c[1]
        out.append((x - (a[1] + c[1]) * r / m, y + (a[0] + c[0]) * r / m))
    return out


def straight(pts):
    """Without the points in the middle of straight pieces"""
    out = pts[:1]
    for a, c in zip(pts[1:], pts[2:]):
        p = out[-1]
        if abs((a[0] - p[0]) * (c[1] - a[1]) - (a[1] - p[1]) * (c[0] - a[0])) > 1e-7:
            out.append(a)
    return out + pts[-1:] if len(pts) > 1 else out


def copper(pair):
    """All tracks and vias of a pair"""
    out = []
    for way in pair.ways:
        out += way.tracks
        for at, (layer, side, pts) in enumerate(way.runs):
            if len(pts) < 2:
                continue
            for k, net in enumerate(pair.nets):
                q = straight(shift(straight(pts), pair.s / 2 * (1 if k == side else -1)))
                if (at, k) in way.bumps:
                    q = bent(q, *way.bumps[at, k])
                q = [(round(x, 6), round(y, 6)) for x, y in q]
                out += [Track(net, [a, c], pair.w, layer) for a, c in zip(q, q[1:])]
    return out


def groups(board, cfg, pairs):
    """-> [(tolerance, [pair or net, ...])] from "match" """
    nets, out = {p.net for p in board.pads if p.net} - set(cfg["planes"]), []
    for m in cfg["match"]:
        mine = {n for n in nets if matches(n, m["nets"])}
        inside = [p for p in pairs if set(p.nets) & mine]
        single = sorted(mine - {n for p in inside for n in p.nets})
        if len(inside) + len(single) < 2:
            raise ConfigError('"match": fewer than two nets or pairs match %s' % m["nets"])
        out.append((float(m.get("within", 0.5)), inside + single))
    return out


def route(board, cfg, attempt, pfr_pairs, check, closed=lambda board: []):
    """Draw the pairs and the nets of equal length on the board.  attempt: route single nets; pfr_pairs: route pairs; check: KiCad's DRC; closed: pads of other nets
    that have no way out any more
    -> the report so far; the new tracks must not be touched any more"""
    pairs = prepare(board, cfg)
    members = groups(board, cfg, pairs)
    if not pairs and not members:
        return None
    before, rules = {t.uid for t in board.tracks}, Rules(board, cfg)
    only = {n for p in pairs for n in p.nets} | {g for _, ms in members for g in ms if isinstance(g, str)}

    def draw(todo, first, guard):
        """-> the pairs that can be drawn side by side without breaking a rule; they are on the board then"""
        good, left, here = [], list(todo), list(board.tracks)
        for turn in range(first, first + 3):        # a pair that breaks a rule is drawn again around the good ones
            board.tracks = here + [t for p in good for t in p.copper]
            late, n = {id(p) for p in pfr_pairs(board, left, rules, turn, guard)}, len(good)
            for p in left:
                p.copper = copper(p)
            board.tracks += [t for p in left if id(p) not in late for t in p.copper]
            bad = {i["uuid"] for v in check(board, "pairs%d" % turn) if v["error"] and v["type"] in drc.ROUTING for i in v["items"]}
            good += [p for p in left if id(p) not in late and not any(t.uid in bad for t in p.copper)]
            left = [p for p in left if p not in good]
            if not left or len(good) == n:          # the next turn would find the same
                break
        forget(left)
        board.tracks = here + [t for p in good for t in p.copper]
        return good

    def forget(some):
        for p in some:
            p.ways, p.copper = [], []
    start, guard, best = list(board.tracks), [], None
    for _ in range(3):
        good = draw(pairs, 0, guard) if pairs else []
        for chance in range(3):
            attempt(board, only, {t.uid for t in board.tracks}, guard)
            lengths = Lengths(board)
            lost = [p for p in good if not all(lengths.net(n, ends(p, k)) for k, n in enumerate(p.nets))]
            if not lost:
                break
            # the pair, or another one, closed in its own pads: draw it again around all others, then give up
            forget(lost)
            nets = {n for p in lost for n in p.nets}
            board.tracks = [t for t in board.tracks if t.uid in before or t.net not in nets]
            good = [p for p in good if p not in lost] + (draw(lost, 3, guard) if chance == 0 else [])
        shut = [p for p in closed(board) if p.net not in only]
        if best is None or len(shut) < best[0]:
            best = len(shut), board.tracks, [(p, p.ways, p.copper) for p in pairs]
        new = [p for p in shut if p not in guard]
        if not new:
            break
        print("    %d pads of other nets are shut in: once more, farther from them" % len(shut))
        guard += new
        forget(pairs)
        board.tracks = list(start)
    board.tracks = best[1]
    for p, ways, tracks in best[2]:
        p.ways, p.copper = ways, tracks
    return tune_all(board, cfg, pairs, members, rules, check, before, only)


def tune_all(board, cfg, pairs, members, rules, check, before, only):
    layers, _ = split_layers(board, cfg)
    safe = list(board.tracks)
    notes = tune(board, pairs, members, rules, cfg, layers, copper)
    bad = {i["uuid"] for v in check(board, "pairs_tuned") if v["error"] and v["type"] in drc.ROUTING for i in v["items"]}
    wrong = {t.net for t in board.tracks if t.uid in bad} & only
    if wrong:                                       # back to the plain tracks for these, and say so below
        for p in pairs:
            wrong |= set(p.nets) if wrong & set(p.nets) else set()
        board.tracks = [t for t in board.tracks if t.net not in wrong] + [t for t in safe if t.net in wrong]
    return Report(pairs, members, notes, {t.uid for t in board.tracks if t.net in only} - before)


class Report:
    def __init__(self, pairs, members, notes, uids):
        self.pairs, self.members, self.notes, self.uids = pairs, members, notes, uids

    def measure(self, board):
        """-> data for the result file, lines for people"""
        lengths, data, lines = Lengths(board), {"pairs": [], "match": []}, []
        size = {}
        for p in self.pairs:
            a, c = (lengths.net(n, ends(p, k)) for k, n in enumerate(p.nets))
            beside = sum(math.dist(u, v) for w in p.ways for _, _, pts in w.runs for u, v in zip(pts, pts[1:]))
            vias = collections.Counter(t.net for t in board.tracks if t.via and t.net in p.nets)
            d = dict(nets=list(p.nets), length_mm=[a and round(a, 3), c and round(c, 3)], width_mm=p.w, gap_mm=round(p.gap, 4), vias=[vias[n] for n in p.nets],
                     within_mm=p.skew)
            if a and c:
                d.update(difference_mm=round(abs(a - c), 3), side_by_side=round(min(1.0, beside / min(a, c)), 3), ok=abs(a - c) <= p.skew + 1e-3)
                lines.append("%s: %.2f and %.2f mm, difference %.2f mm%s, %d %% side by side, vias %d and %d" % (
                    p.name, a, c, abs(a - c), "" if d["ok"] else " (more than %g)" % p.skew, round(100 * d["side_by_side"]), vias[p.nets[0]], vias[p.nets[1]]))
                size[id(p)] = max(a, c)
            else:
                d["ok"] = False
                lines.append("%s: not joined" % p.name)
            crossed = sum(any(w.open) for w in p.ways)
            if crossed or not p.ways:
                lines.append("  " + ("at one end the pads lie the wrong way round for a pair, or there is no room: joined one by one there" if crossed
                                     else "no way was found for both side by side: routed one by one"))
            if p.note:
                lines.append("  " + p.note)
            data["pairs"].append(d)
        for within, ms in self.members:
            ls = {m if isinstance(m, str) else m.name: lengths.net(m) if isinstance(m, str) else size.get(id(m)) for m in ms}
            known = [v for v in ls.values() if v]
            spread = max(known) - min(known) if known else 0
            ok = len(known) == len(ls) and spread <= within + 1e-3
            data["match"].append(dict(length_mm={k: v and round(v, 3) for k, v in ls.items()}, difference_mm=round(spread, 3), within_mm=within, ok=ok))
            lines.append("equal length, %d members: %.2f to %.2f mm, difference %.2f mm%s" % (
                len(ls), min(known, default=0), max(known, default=0), spread, "" if ok else " (the goal was %g%s)" % (within, "" if len(known) == len(ls) else "; some are not joined")))
        return data, lines + self.notes


def ends(p, k):
    """The pads between which net k of a pair is measured: along the pair, from part to part"""
    if p.ways and len(p.ways) == len(p.edges):
        return [(w.ends[0][k], w.ends[1][k]) for w in p.ways]
    return [(p.ports[a][0][k], p.ports[c][0][k]) for a, c in p.edges]
