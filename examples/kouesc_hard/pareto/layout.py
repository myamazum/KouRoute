"""KouESC fixed layout trunk candidates, board coordinates in mm."""

import json
import math
import shutil
import uuid
from itertools import pairwise
from pathlib import Path

import shapely as s

from kouroute import place
from kouroute.board import Board, Track

SRC = Path(__file__).resolve().parents[1] / "kouesc_hard.kicad_pcb"


def transform(m, p):
    x, y = p
    return (round(x if m < 3 else 200 - x, 6), round(y if m % 2 else 200 - y, 6))


def trunks(m):
    u = [(117.32, 106.45), (118.27, 105.50), (120.8, 105.5)]
    v = [(110.52, 106.45), (112.97, 108.9), (119.7, 108.9), (120.8, 110)]
    w = [(103.92, 106.45), (108.58, 111.11), (117.41, 111.11), (120.8, 114.5)]
    return {
        f"/Cell_M{m}/PH_{p}": [transform(m, q) for q in path]
        for p, path in zip("UVW", (u, v, w))
    }


def make(root):
    root.mkdir(parents=True)
    b = Board(str(SRC))
    pads = {
        f"{p.ref}.{pad[1]}": q
        for p in place.parts(b)
        for pad, q in zip(p.node.all("pad"), p.pads)
    }
    allnets = {}
    for m in range(1, 5):
        for i, (net, pts) in enumerate(trunks(m).items()):
            for key, index in ((f"Q{m}{2 * i + 2:02}.9", 0), (f"TP{m}0{i + 1}.1", -1)):
                q = pads[key]
                assert q.net == net and (round(q.x, 5), round(q.y, 5)) == pts[index], (
                    key,
                    net,
                    q.x,
                    q.y,
                    pts,
                )
            allnets[net] = pts
            for a, c in pairwise(pts):
                b.tracks.append(
                    Track(
                        net,
                        [a, c],
                        2.0,
                        "F.Cu",
                        uid=str(uuid.uuid5(uuid.NAMESPACE_URL, repr((net, a, c)))),
                    )
                )
    b.save(str(root / "trunk.kicad_pcb"))
    shutil.copy(SRC.with_suffix(".kicad_pro"), root / "trunk.kicad_pro")
    (root / "trunks.json").write_text(json.dumps(allnets, indent=1))


F = "F.Cu"


def xy(q):
    return (round(q.x, 6), round(q.y, 6))


def build(root):
    """Construct the 12 fixed trunks, shunts, ports and straight bridges."""
    make(root)
    b = Board(str(root / "trunk.kicad_pcb"))
    pads = {
        f"{p.ref}.{pad[1]}": q
        for p in place.parts(b)
        for pad, q in zip(p.node.all("pad"), p.pads)
    }
    obs = []
    for q in b.pads:
        for l, polys in q.polys.items():
            for poly in polys:
                obs.append((s.Polygon(poly), l, q.net, 0.0))
    for t in b.tracks:
        obs.append((s.LineString(t.pts), t.layer, t.net, t.size / 2))
    vias = []

    def emit(net, pts, l, w):
        ids = []
        for a, c in pairwise(pts):
            if math.dist(a, c) < 1e-6:
                continue
            t = Track(
                net,
                [a, c],
                w,
                l,
                uid=str(uuid.uuid5(uuid.NAMESPACE_URL, repr((net, a, c, l)))),
            )
            b.tracks.append(t)
            ids.append(t.uid)
            obs.append((s.LineString(t.pts), t.layer, t.net, t.size / 2))
        return ids

    def connect(pin, other=None):
        q = pads[pin]
        n = q.net
        a = xy(q)
        l = next(iter(q.polys))
        target = xy(pads[other]) if other else a
        assert other is None or pads[other].net == n
        options = [
            (round(a[0] + 0.05 * i, 6), round(a[1] + 0.05 * j, 6))
            for i in range(-36, 37)
            for j in range(-36, 37)
        ]
        options.sort(
            key=lambda v: (math.dist(a, v) + math.dist(v, target), math.dist(v, a))
        )
        near = [
            (obj, layer, net, r)
            for obj, layer, net, r in obs
            if obj.distance(s.Point(a)) < 5
        ]
        for v in options:
            if any(math.dist(v, p) < 0.49 for p in vias):
                continue
            p = s.Point(v)
            if any(
                p.distance(obj) < r + (0.355 if net != n else 0.135 if r >= 0.99 else 0)
                for obj, layer, net, r in near
            ):
                continue
            pairs = [(a, v, l)] + ([(v, target, F)] if other else [])
            if any(
                s.LineString([x, y]).distance(obj) < r + 0.27
                for x, y, z in pairs
                for obj, layer, net, r in near
                if net != n and layer in (None, z)
            ):
                continue
            vias.append(v)
            t = Track(
                n,
                [v],
                0.45,
                drill=0.2,
                uid=str(uuid.uuid5(uuid.NAMESPACE_URL, repr((n, v)))),
            )
            b.tracks.append(t)
            obs.append((p, None, n, 0.225))
            for x, y, z in pairs:
                emit(n, [x, y], z, 0.30)
            return v
        raise ValueError(pin)

    meta = {}
    for m in range(1, 5):
        for i, net in enumerate(trunks(m)):
            h = f"Q{m}{2 * i + 1:02}"
            l = f"Q{m}{2 * i + 2:02}"
            r = f"R{m}{5 + 9 * i:02}"
            c = f"C{m}{2 + 4 * i:02}"
            a = xy(pads[h + ".2"])
            d = xy(pads[l + ".9"])
            x = [118.2, 111.4, 104.8][i]

            def tr(xx, yy, m=m):
                return transform(m, (xx, yy))

            rev = m in (2, 3)
            assert a == tr(x, 101.925 if rev else 102.575)
            # Bundle the three source pins. Preserve the gate escape on rotated packages.
            emit(
                net,
                [xy(pads[h + ".3"]), xy(pads[h + ".2"]), xy(pads[h + ".1"])],
                F,
                0.50,
            )
            if rev:
                pre = [a, tr(x, 102.575), tr(x + 0.85, 102.575), tr(x + 0.85, 103.225)]
                post = [tr(x + 0.85, 105.475), tr(x, 106.325), tr(x - 0.125, 106.45), d]
                emit(net, pre[1:], F, 0.5)
            else:
                pre = [a, tr(x, 103.225)]
                post = [tr(x, 105.475), tr(x, 105.57), d]
            ids = emit(net, [pre[-1], post[0]], F, 0.50)
            emit(net, post, F, 0.50)
            sh = xy(pads[l + ".2"])
            emit(
                pads[l + ".2"].net, [xy(pads[l + ".3"]), sh, xy(pads[l + ".1"])], F, 0.5
            )
            meta[net] = {
                "h": h,
                "l": l,
                "r": r,
                "c": c,
                "pre": pre,
                "post": post,
                "ids": ids,
            }
    for t in meta.values():
        h, l, r, c = [t[k] for k in "hlrc"]
        sv = connect(r + ".1", l + ".2")
        rv = connect(r + ".2")
        hv = connect(h + ".9")
        cv = connect(c + ".1")
        gv = connect(c + ".2")
        t.update(
            after=[
                xy(pads[l + ".9"]),
                xy(pads[l + ".2"]),
                sv,
                xy(pads[r + ".1"]),
                xy(pads[r + ".2"]),
                rv,
            ],
            cap=[gv, xy(pads[c + ".2"]), xy(pads[c + ".1"]), cv],
            before=[hv, xy(pads[h + ".9"]), xy(pads[h + ".2"])],
        )

    full = root / "core.kicad_pcb"
    b.save(str(full))
    shutil.copy(SRC.with_suffix(".kicad_pro"), full.with_suffix(".kicad_pro"))
    (root / "meta.json").write_text(json.dumps(meta, indent=1))
    return b, meta, json.loads((root / "trunks.json").read_text())
