"""Run with KiCad 10's pcbnew Python. Read-only, no zone modification."""

import pcbnew as k, sys, hashlib, json, gzip, collections
from pathlib import Path

mm = k.ToMM


def xy(p):
    return [mm(p.x), mm(p.y)]


def ring(line):
    return [xy(line.CPoint(i)) for i in range(line.PointCount())]


def poly(a):
    return [
        [ring(a.COutline(i))] + [ring(a.CHole(i, j)) for j in range(a.HoleCount(i))]
        for i in range(a.OutlineCount())
    ]


def shape(p, l):
    a = k.SHAPE_POLY_SET()
    p.TransformShapeToPolygon(a, l, 0, 1000, k.ERROR_INSIDE)
    return poly(a)


def wanted(n):
    return n in ("GND", "VBAT", "/VBAT_IN") or "/PH_" in n or "/SH_" in n


def export(path, out):
    b = k.LoadBoard(str(path))
    layers = [k.F_Cu, k.In1_Cu, k.In2_Cu, k.In3_Cu, k.In4_Cu, k.B_Cu]
    if b.GetCopperLayerCount() != 6:
        raise ValueError("Only KouESC six layer stack supported")
    outline = k.SHAPE_POLY_SET()
    if not b.GetBoardPolygonOutlines(outline, False, None, False, True):
        raise ValueError("outline")
    tracks = list(b.GetTracks())
    vias = [v for v in tracks if isinstance(v, k.PCB_VIA)]
    g = collections.defaultdict(lambda: dict(pads={}, tracks=[], vias=[], zones=[]))
    large = []
    trunks = []
    seen = set()
    for f in b.GetFootprints():
        for p in f.Pads():
            name = f.GetReference() + "." + p.GetNumber()
            n = p.GetNetname()
            if n and min(xy(p.GetSize())) >= 1.5:
                vv = [
                    xy(v.GetPosition())
                    for v in vias
                    if v.GetNetname() == n and p.HitTest(v.GetPosition())
                ]
                large.append(dict(pin=name, net=n, xy=xy(p.GetPosition()), centers=vv))
            if not wanted(n):
                continue
            ls = list(p.GetLayerSet().CuStack())
            if len(ls) != 1 or p.GetDrillSize().x:
                raise ValueError(name)
            if name in seen:
                name += "@" + str(xy(p.GetPosition()))
            seen.add(name)
            if not p.GetNumber():
                name += "@" + str(xy(p.GetPosition()))
            g[n]["pads"][name] = [
                layers.index(ls[0]),
                shape(p, ls[0]),
                xy(p.GetPosition()),
                f.GetValue(),
            ]
    for t in tracks:
        n = t.GetNetname()
        if not wanted(n):
            continue
        if isinstance(t, k.PCB_VIA):
            if (t.TopLayer(), t.BottomLayer()) != (0, 2) or len(
                {t.GetWidth(l) for l in layers}
            ) != 1:
                raise ValueError("via stack")
            g[n]["vias"].append(
                [*xy(t.GetPosition()), mm(t.GetDrillValue()), mm(t.GetWidth(0))]
            )
        else:
            g[n]["tracks"].append([layers.index(t.GetLayer()), shape(t, t.GetLayer())])
            if mm(t.GetWidth()) >= 2 and "/PH_" in n:
                trunks.append(
                    [
                        n,
                        layers.index(t.GetLayer()),
                        mm(t.GetWidth()),
                        xy(t.GetStart()),
                        xy(t.GetEnd()),
                    ]
                )
    for z in b.Zones():
        n = z.GetNetname()
        if wanted(n):
            for l in z.GetLayerSet().CuStack():
                a = poly(z.GetFilledPolysList(l))
                if not z.IsFilled() or not a:
                    raise ValueError("refill zones first")
                g[n]["zones"].append([layers.index(l), a])
    obj = dict(
        pcb_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        kicad=k.GetBuildVersion(),
        thickness_mm=mm(b.GetDesignSettings().GetBoardThickness()),
        outline=poly(outline),
        large=large,
        trunks=trunks,
        nets=g,
        total_vias=len(vias),
    )
    print(path, len(large), len(g), len(trunks), len(vias))
    with gzip.open(out, "wt") as fp:
        json.dump(obj, fp, separators=(",", ":"))


if __name__ == "__main__":
    export(Path(sys.argv[1]), sys.argv[2])
