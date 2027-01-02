"""A KiCad board, read from and written to the .kicad_pcb file without KiCad's Python modules.

Works on the formats of KiCad 6 to 11.  Differences that matter here:
  - nets have numbers up to KiCad 9 and only names from KiCad 10 on
  - identifiers are called tstamp in KiCad 6 and 7, uuid later
  - KiCad 11 writes a footprint's place as (transform ...) instead of (at ...), and its zones relative to the footprint
"""
import fnmatch
import json
import os
import re
import uuid

from . import geometry as G
from .sexpr import Node, parse, quote

OLDEST, FP_TRANSFORM = 20210925, 20260616           # file versions
SHAPES = ("line", "arc", "circle", "rect", "poly", "curve")
POUR_GAP = 0.2                                      # between the pads and the zones that KouRoute adds


class BoardError(Exception):
    pass


class Pad:
    """polys: {layer: [polygon, ...]}; axis: direction in which a long pad points; clearance: one of its own, or 0"""

    def __init__(self, x, y, net, npth, drill, polys, axis, uid, clearance=0.0):
        self.x, self.y, self.net, self.npth, self.drill = x, y, net, npth, drill
        self.polys, self.axis, self.uid, self.clearance = polys, axis, uid, clearance


class Track:
    """A straight track, an arc (more than two points) or a via (one point)."""

    def __init__(self, net, pts, size, layer=None, drill=0.0, uid=None, node=None):
        self.net, self.pts, self.size, self.layer, self.drill = net, pts, size, layer, drill
        self.uid, self.node, self.via = uid or str(uuid.uuid4()), node, layer is None

    def polys(self):
        r = self.size / 2
        if self.via:
            return [G.circle(*self.pts[0], r)]
        return [G.capsule(*a, *b, r) for a, b in zip(self.pts, self.pts[1:])]


class Zone:
    def __init__(self, net, layers, outline, fills, keep_tracks, keep_vias, rule, priority, name="", node=None):
        self.net, self.layers, self.outline, self.fills, self.priority = net, layers, outline, fills, priority
        self.keep_tracks, self.keep_vias, self.rule, self.name, self.node = keep_tracks, keep_vias, rule, name, node
        fill, how = (node.get("fill"), node.get("connect_pads")) if node is not None else (None, None)
        self.relief, self.bridge = (float(fill.val(k, v)) if fill is not None else v for k, v in (("thermal_gap", 0.5), ("thermal_bridge_width", 0.5)))
        self.clearance = float(how.val("clearance", 0.5)) if how is not None else 0.5
        self.thermal = how is None or not any(isinstance(v, str) for v in how[1:])      # every pad is joined by spokes


class Board:
    def __init__(self, path):
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                self.text = f.read()
            self.root = parse(self.text)
        except (OSError, ValueError) as e:
            raise BoardError("cannot read %s: %s" % (path, e))
        if self.root[0] != "kicad_pcb":
            raise BoardError(path + " is not a KiCad board")
        self.version = int(self.root.val("version", 0))
        if self.version < OLDEST:
            raise BoardError("this file is from an old KiCad; open it in a current one and save it again")
        self.names, used = {}, {}                   # canonical layer name <-> name chosen by the user
        for n in self.root.get("layers"):
            if isinstance(n, Node) and len(n) > 2:
                self.names[n[1]] = n[1]
                used[n[1]] = n[3] if len(n) > 3 and isinstance(n[3], str) and n[3] != "hide" else n[1]
        self.names.update({v: k for k, v in used.items() if v not in self.names})
        inner = sorted((x for x in used if re.match(r"In\d+\.Cu$", x)), key=lambda x: int(x[2:-3]))
        self.copper = ["F.Cu"] + inner + ["B.Cu"]
        self.title = used                           # {canonical name: name shown to the user}
        self.numbers = {n[1]: n[2] for n in self.root.all("net") if len(n) > 2}
        self.by_name = {v: k for k, v in self.numbers.items()}
        self.pads, self.zones, self.tracks, self.drawings, self.generated, edge = [], [], [], [], [], []
        for n in self.root[1:]:
            if not isinstance(n, Node) or not n:
                continue
            if n[0] == "footprint":
                self._footprint(n, edge)
            elif n[0] in ("segment", "arc", "via"):
                self.tracks.append(self._track(n))
            elif n[0] == "zone":
                self.zones.append(self._zone(n, None))
            elif n[0].startswith("gr_"):
                self._drawing(n, n[0][3:], None, edge)
            elif n[0] == "generated":               # length tuning patterns: a group of tracks
                self.generated.append((n, {str(u) for u in n.get("members") or []}))
        self.original, self.added = list(self.tracks), []       # added: text of new zones
        try:
            loops = G.chain([e for e in edge if e[0] != e[-1]]) + [e[:-1] for e in edge if e[0] == e[-1] and len(e) > 3]
        except ValueError as e:
            raise BoardError("the Edge.Cuts outline is not closed: " + str(e))
        if not loops:
            raise BoardError("the board has no outline on Edge.Cuts")
        depth = [sum(G.inside(*a[0], b) for b in loops if b is not a) for a in loops]
        self.outlines = [a for a, d in zip(loops, depth) if d % 2 == 0]
        self.holes = [a for a, d in zip(loops, depth) if d % 2]
        self.rules = Rules(path, self.nets())

    def nets(self):
        return sorted({p.net for p in self.pads if p.net} | {n for n in self.numbers.values() if n})

    def layer(self, name):
        n = self.names.get(name, name)
        if n not in self.copper:
            raise BoardError("the board has no copper layer called %s" % name)
        return n

    # ---------- reading ----------
    def _net(self, n):
        c = n.get("net")
        if c is None or len(c) < 2:
            return ""
        return c[2] if len(c) > 2 else self.numbers.get(c[1], "") if self.numbers else c[1]

    def _layers(self, n):
        """Copper layers of a (layers ...) or (layer ...) list, wildcards resolved."""
        out = []
        for key in ("layers", "layer"):
            for v in (n.get(key) or [])[1:]:
                v = self.names.get(v, v)
                if v == "*.Cu":
                    out += self.copper
                elif v == "F&B.Cu":
                    out += ["F.Cu", "B.Cu"]
                elif v in self.copper:
                    out.append(v)
        return [x for x in self.copper if x in out]

    @staticmethod
    def _uid(n):
        return n.val("uuid") or n.val("tstamp")

    def _track(self, n):
        net, uid = self._net(n), self._uid(n)
        if n[0] == "via":
            return Track(net, [tuple(n.nums("at")[:2])], n.nums("size")[0], None, (n.nums("drill") or [0.3])[0], uid, n)
        p, q = tuple(n.nums("start")[:2]), tuple(n.nums("end")[:2])
        pts = G.arc(p, tuple(n.nums("mid")[:2]), q) if n[0] == "arc" else [p, q]
        return Track(net, pts, n.nums("width")[0], self.names.get(n.val("layer"), n.val("layer")), 0.0, uid, n)

    def _zone(self, n, place):
        rel = place if place and self.version >= FP_TRANSFORM else None
        net = self._net(n) or n.val("net_name", "")
        rule = n.get("keepout")

        def ring(p):
            pts = []
            for c in p.get("pts") or []:
                if isinstance(c, Node) and c[0] == "xy":
                    pts.append((float(c[1]), float(c[2])))
                elif isinstance(c, Node) and c[0] == "arc":
                    pts += G.arc(*(tuple(c.nums(k)[:2]) for k in ("start", "mid", "end")))
            return [self._place(x, y, rel) for x, y in pts] if rel else pts
        fills = {}
        for f in n.all("filled_polygon"):
            fills.setdefault(self.names.get(f.val("layer"), f.val("layer")), []).append(ring(f))
        return Zone(net, self._layers(n), [ring(p) for p in n.all("polygon")], fills,
                    rule is not None and rule.val("tracks") == "not_allowed", rule is not None and rule.val("vias") == "not_allowed",
                    rule is not None, int(n.val("priority", 0)), n.val("name", ""), n)

    @staticmethod
    def _place(x, y, place):
        px, py, a = place
        x, y = G.rotate(x, y, a)
        return px + x, py + y

    @staticmethod
    def where(n):
        """x, y and angle of a footprint"""
        t = n.get("transform")
        if t is not None:
            if any(abs(v - 1) > 1e-9 for v in t.nums("scale", [1, 1])):
                raise BoardError("scaled footprints are not supported")
            at = t.nums("translate") + (t.nums("rotate") or [0])
        else:
            at = n.nums("at", [0, 0])
        return at[0], at[1], at[2] if len(at) > 2 else 0.0

    def _footprint(self, n, edge):
        place = self.where(n)
        for c in n[1:]:
            if not isinstance(c, Node) or not c:
                continue
            if c[0] == "pad":
                self._pad(c, place)
            elif c[0] == "zone":
                self.zones.append(self._zone(c, place))
            elif c[0].startswith("fp_"):
                self._drawing(c, c[0][3:], place, edge)
            elif c[0] == "property" and c.get("layer") is not None:
                self._drawing(c, "text", place, edge)

    def _pad(self, n, place):
        at = n.nums("at", [0, 0])
        x, y = self._place(at[0], at[1], place)
        ang = at[2] if len(at) > 2 else 0.0         # already includes the footprint's rotation
        drill = n.get("drill")
        d = max([float(v) for v in drill[1:] if isinstance(v, str) and v != "oval"] or [0.0]) if drill is not None else 0.0
        base = {"shape": n[3], "size": n.nums("size", [0, 0]), "offset": (drill.nums("offset") if drill is not None else None) or [0, 0],
                "delta": n.nums("rect_delta") or [0, 0], "rr": float(n.val("roundrect_rratio", 0.25)),
                "cr": float(n.val("chamfer_ratio", 0)), "corners": (n.get("chamfer") or [])[1:], "node": n}
        layers, polys, stack = self._layers(n), {}, {}
        ps = n.get("padstack")
        for c in ps.all("layer") if ps is not None else []:
            s = dict(base, node=c, shape=c.val("shape", base["shape"]), size=c.nums("size") or base["size"],
                     offset=c.nums("offset") or [0, 0], delta=c.nums("rect_delta") or [0, 0],
                     rr=float(c.val("roundrect_rratio", base["rr"])), cr=float(c.val("chamfer_ratio", 0)), corners=(c.get("chamfer") or [])[1:])
            for lay in self.copper[1:-1] if c[1] == "Inner" else [c[1]]:
                stack[lay] = s
        for lay in layers:
            polys[lay] = [[self._to_board(px, py, x, y, ang) for px, py in p] for p in self._shape(stack.get(lay, base))]
        w, h = base["size"][:2]
        axis = G.rotate(*((1, 0) if w >= h else (0, 1)), ang)
        self.pads.append(Pad(x, y, self._net(n), n[2] == "np_thru_hole", d, polys, axis, self._uid(n), float(n.val("clearance", 0) or 0)))

    @staticmethod
    def _to_board(px, py, x, y, ang):
        px, py = G.rotate(px, py, ang)
        return x + px, y + py

    def _shape(self, s):
        (w, h), (ox, oy), shape = s["size"][:2], s["offset"][:2], s["shape"]
        extra = []
        if shape == "custom":
            opt = s["node"].get("options")
            shape = opt.val("anchor", "circle") if opt is not None else "circle"
            for c in (s["node"].get("primitives") or [])[1:]:
                if isinstance(c, Node) and c and c[0][:3] == "gr_" and c[0][3:] in SHAPES:
                    extra += self._copper_shape(c, c[0][3:])
        if shape == "circle":
            p = G.circle(0, 0, w / 2, 48)
        elif shape == "oval":
            r, a = min(w, h) / 2, (max(w, h) - min(w, h)) / 2
            p = G.capsule(-a, 0, a, 0, r) if w >= h else G.capsule(0, -a, 0, a, r)
        elif shape == "roundrect":
            m = min(w, h)
            p = G.round_rect(w, h, m * s["rr"], m * s["cr"], s["corners"])
        elif shape == "trapezoid":
            dy, dx = s["delta"][0] / 2, s["delta"][1] / 2
            p = [(-w / 2 - dx, h / 2 + dy), (w / 2 + dx, h / 2 - dy), (w / 2 - dx, -h / 2 + dy), (-w / 2 + dx, -h / 2 - dy)]
        else:
            p = G.round_rect(w, h, 0)
        return [[(x + ox, y + oy) for x, y in q] for q in [p] + extra]

    @staticmethod
    def _line(n, kind):
        """A drawing as a polyline; closed if its ends are equal."""
        if kind == "line":
            return [tuple(n.nums("start")[:2]), tuple(n.nums("end")[:2])]
        if kind == "arc":
            if n.get("mid") is None:
                raise BoardError("an arc is in an old format; open the board in a current KiCad and save it again")
            return G.arc(*(tuple(n.nums(k)[:2]) for k in ("start", "mid", "end")))
        if kind == "circle":
            (cx, cy), (ex, ey) = n.nums("center")[:2], n.nums("end")[:2]
            r = ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5
            p = [(cx + dx * r, cy + dy * r) for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1))]
            p = G.arc(p[0], p[1], p[2]) + G.arc(p[2], p[3], p[0])[1:]
            return p[:-1] + [p[0]]
        if kind == "rect":
            (x1, y1), (x2, y2) = n.nums("start")[:2], n.nums("end")[:2]
            p = G.round_rect(abs(x2 - x1), abs(y2 - y1), float(n.val("radius", 0)))
            p = [(x + (x1 + x2) / 2, y + (y1 + y2) / 2) for x, y in p]
            return p + [p[0]]
        pts = [(float(c[1]), float(c[2])) for c in n.get("pts") or [] if isinstance(c, Node) and c[0] == "xy"]
        for c in n.get("pts") or []:
            if isinstance(c, Node) and c[0] == "arc":
                pts += G.arc(*(tuple(c.nums(k)[:2]) for k in ("start", "mid", "end")))
        if kind == "curve":
            return G.bezier(pts)
        return pts + pts[:1]

    @classmethod
    def _copper_shape(cls, n, kind):
        line, st = cls._line(n, kind), n.get("stroke")
        w = float((st.val("width") if st is not None else None) or n.val("width") or 0)
        out = [G.capsule(*a, *b, w / 2) for a, b in zip(line, line[1:])] if w > 0 else []
        fill = n.val("fill", "none")
        if isinstance(fill, Node):                  # (fill (type solid))
            fill = fill[1]
        if line[0] == line[-1] and (fill not in ("none", "no") or w <= 0):
            out.append(line[:-1])
        return out

    def _drawing(self, n, kind, place, edge):
        lay = n.val("layer")
        lays = self._layers(n)
        if self.names.get(lay, lay) == "Edge.Cuts":
            if kind in SHAPES:
                p = self._line(n, kind)
                edge.append([self._place(x, y, place) for x, y in p] if place else p)
            elif kind not in ("text", "text_box"):
                raise BoardError("a drawing of the kind %s on Edge.Cuts is not supported" % n[0])
            return
        if not lays or n.flag("hide"):
            return
        if kind in SHAPES:
            polys = self._copper_shape(n, kind)
        elif kind == "text":                        # a box that is a little larger than the text
            at, size, just = n.nums("at", [0, 0]), [1.0, 1.0], []
            eff = n.get("effects")
            if eff is not None:
                size, just = (eff.get("font") or Node()).nums("size") or size, (eff.get("justify") or [])[1:]
            rows = (n[1] if place is None else n[2]).split("\n")
            w, h = max(map(len, rows)) * size[1] * 1.05, len(rows) * size[0] * 1.7
            dx = 0 if "left" not in just and "right" not in just else w / 2 * (1 if ("left" in just) != ("mirror" in just) else -1)
            ang = at[2] if len(at) > 2 else 0.0
            local = ang - (place[2] if place else 0.0)
            polys = [[tuple(a + b for a, b in zip(at, G.rotate(x + dx, y, local))) for x, y in G.round_rect(w, h, 0)]]
        elif kind == "text_box":
            polys = [self._line(n, "rect" if n.get("start") is not None else "poly")]
        elif kind.startswith("ellipse"):
            raise BoardError("ellipses on copper layers are not supported yet")
        else:
            return
        if place:
            polys = [[self._place(x, y, place) for x, y in p] for p in polys]
        self.drawings.append((lays, self._net(n), polys))

    # ---------- changing ----------
    def add_zone(self, net, layer, clearance=0.2, min_width=0.2, priority=0, pads="thermal", outlines=None, name=""):
        """A zone over the whole board, or with the given outlines"""
        head = '(net %s) (net_name %s)' % (self.by_name[net], quote(net)) if self.numbers else "(net %s)" % quote(net)
        conn = {"thermal": "", "solid": " yes", "none": " no"}[pads]
        for o in outlines or self.outlines:
            self.added.append('(zone %s (layer "%s") %s%s (hatch edge 0.5) (priority %d) (connect_pads%s (clearance %g)) (min_thickness %g)\n'
                              '    (fill yes (thermal_gap %g) (thermal_bridge_width %g))\n    (polygon (pts %s))\n  )'
                              % (head, layer, self._id(str(uuid.uuid4())), " (name %s)" % quote(name) if name else "", priority, conn, clearance, min_width, POUR_GAP, max(0.2, min_width),
                                 " ".join("(xy %.6f %.6f)" % p for p in o)))
            self.zones.append(Zone(net, [layer], [o], {}, False, False, False, priority, name))

    def _id(self, uid):
        return "(tstamp %s)" % uid if self.version <= 20221018 else "(uuid %s)" % quote(uid)

    def _track_text(self, t):
        net = "(net %s)" % (self.by_name[t.net] if self.numbers else quote(t.net))
        if t.via:
            return '(via (at %.6f %.6f) (size %g) (drill %g) (layers "F.Cu" "B.Cu") %s %s)' % (*t.pts[0], t.size, t.drill, net, self._id(t.uid))
        return '(segment (start %.6f %.6f) (end %.6f %.6f) (width %g) (layer "%s") %s %s)' % (*t.pts[0], *t.pts[1], t.size, t.layer, net, self._id(t.uid))

    def save(self, path):
        out, pos, here = [], 0, set(map(id, self.tracks))
        gone = [t for t in self.original if id(t) not in here]
        uids = {t.uid for t in gone}
        for a, b in sorted((n.start, n.end) for n in [t.node for t in gone] + [n for n, m in self.generated if m & uids]):
            out.append(self.text[pos:a])
            pos = b
        end = self.root.end - 1
        out.append(self.text[pos:end])
        out += ["  %s\n" % s for s in self.added + [self._track_text(t) for t in self.tracks if t.node is None]]
        out.append(self.text[end:])
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(out))


class Rules:
    """Design rules and net classes from the .kicad_pro next to the board."""

    def __init__(self, board_path, nets):
        path, pro = os.path.splitext(board_path)[0] + ".kicad_pro", {}
        self.found = os.path.exists(path)
        if self.found:
            with open(path, encoding="utf-8") as f:
                pro = json.load(f)
        r = ((pro.get("board") or {}).get("design_settings") or {}).get("rules") or {}
        self.edge, self.hole = float(r.get("min_copper_edge_clearance", 0.5)), float(r.get("min_hole_clearance", 0.25))
        self.h2h, self.min_clearance = float(r.get("min_hole_to_hole", 0.25)), float(r.get("min_clearance", 0.0))
        self.min_width = float(r.get("min_track_width", 0.0))
        self.spokes = int(r.get("min_resolved_spokes", 2))
        ns = pro.get("net_settings") or {}
        self.classes = {c["name"]: c for c in ns.get("classes") or [] if "name" in c}
        self.assigned = {n: [v] if isinstance(v, str) else list(v) for n, v in (ns.get("netclass_assignments") or {}).items()}
        self.patterns = [(p["pattern"], p["netclass"]) for p in ns.get("netclass_patterns") or []]

    def sizes(self, net):
        """-> width, clearance, via, drill.  The strongest class wins for each value; the default class fills the gaps."""
        names = list(self.assigned.get(net, [])) + [c for p, c in self.patterns if self._match(net, p)]
        cl = sorted((self.classes[n] for n in set(names) if n in self.classes and n != "Default"),
                    key=lambda c: (c.get("priority", 0), c["name"]))
        cl += [self.classes.get("Default", {}), {"track_width": 0.2, "clearance": 0.2, "via_diameter": 0.6, "via_drill": 0.3}]
        return [float(next(c[k] for c in cl if c.get(k) is not None)) for k in ("track_width", "clearance", "via_diameter", "via_drill")]

    def pair(self, net):
        """-> width, gap and gap between the vias of a differential pair, from its net class"""
        names = [n for n in list(self.assigned.get(net, [])) + [c for p, c in self.patterns if self._match(net, p)] if n in self.classes and n != "Default"]
        cl = sorted((self.classes[n] for n in set(names)), key=lambda c: (c.get("priority", 0), c["name"]))
        cl += [self.classes.get("Default", {}), {"diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25}]
        return [float(next(c[k] for c in cl if c.get(k))) for k in ("diff_pair_width", "diff_pair_gap", "diff_pair_via_gap")]

    @staticmethod
    def _match(net, pattern):
        if net == pattern or fnmatch.fnmatchcase(net, pattern):
            return True
        try:
            return re.fullmatch(pattern, net) is not None
        except re.error:
            return False
