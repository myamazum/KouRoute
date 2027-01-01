"""Checks "kouroute place" without KiCad: nothing overlaps, nothing else changes, mirrored parts stay mirrored.

usage: python3 tests/test_place.py   (needs numpy and the built pfr and kpl)
"""
import contextlib
import io
import json
import math
import os
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kouroute import cli, config, padvias, place, wide  # noqa: E402
from kouroute.board import Board  # noqa: E402
from kouroute.export_grid import WIDE, export  # noqa: E402
from kouroute.geometry import distance as to_line, inside  # noqa: E402

DEMO, HARD = [os.path.join(ROOT, "examples", n) for n in ("demo_4layer", os.path.join("kouesc_hard", "kouesc_hard"))]


def run(*args):
    """-> exit code or message, and what was printed"""
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        try:
            code = cli.main(list(map(str, args)))
        except SystemExit as e:
            code = e.code
    return code, text.getvalue()


def distance(p, q):
    """Between the courtyards of two parts that stand at right angles; negative: they overlap"""
    a, b = [[p.box[i ^ p.rot & 1] / 2 for i in (0, 1)] for p in (p, q)]
    dx, dy = [abs(p.mid[i] - q.mid[i]) - a[i] - b[i] for i in (0, 1)]
    return math.hypot(max(dx, 0), max(dy, 0)) if max(dx, dy) > 0 else max(dx, dy)


def check(before, after, cfg):
    """Everything that must hold for a placed board; -> the parts that were allowed to move"""
    a, b, o = place.parts(Board(before)), place.parts(Board(after)), cfg["place"]
    may = [place.movable(p, o) in ("small", "large") for p in a]
    assert [(p.ref, p.name, p.side) for p in a] == [(p.ref, p.name, p.side) for p in b]
    assert [[(q.net, q.uid) for q in p.pads] for p in a] == [[(q.net, q.uid) for q in p.pads] for p in b], "a net has changed"
    assert all((p.x, p.y, p.a) == (q.x, q.y, q.a) for p, q, m in zip(a, b, may) if not m), "a part has moved that should stay"
    small = [p for p, m in zip(b, may) if m]
    for p in small:
        assert place.movable(p, o) in ("small", "large"), "%s stands at an odd angle" % p.ref
    for i, p in enumerate(small):
        for q in small[:i]:
            assert p.side != q.side or distance(p, q) > o["gap_mm"] - 1e-3, "%s and %s are too close" % (p.ref, q.ref)
    return small


def test_demo(d):
    cfg, out = config.load(DEMO + ".json"), [os.path.join(d, n, "x.kicad_pcb") for n in "ab"]
    for o in out:
        code, text = run("place", DEMO + ".kicad_pcb", "-c", DEMO + ".json", "-o", o, "--seeds", 2, "--moves", 6000)
        assert code == 0 and "trial routing" in text, text
    small = check(DEMO + ".kicad_pcb", out[0], cfg)
    assert len(small) == 24
    xs, ys = zip(*[p for o in Board(out[0]).outlines for p in o])
    assert all(min(xs) < q.x < max(xs) and min(ys) < q.y < max(ys) for p in small for q in p.pads)
    with open(out[0], encoding="utf-8") as f, open(out[1], encoding="utf-8") as g:
        assert f.read() == g.read(), "the same random numbers have to give the same placement"
    for ext in (".kicad_pro", ".svg", "_result.json"):
        assert os.path.exists(out[0].replace(".kicad_pcb", ext)), ext


def test_mirror(d):
    cfg, b = config.load(HARD + ".json"), Board(HARD + ".kicad_pcb")
    mov, info = place.problem(b, cfg, d)
    assert info["moving"] == 211 and info["mirrored"] == 51 and info["supplies"] == ["+3V3", "+8V", "/VBAT_IN", "VBAT"], info
    poses, rows = place.anneal(cli.binary("kpl"), d, 6000, 1)
    out = os.path.join(d, "hard.kicad_pcb")
    place.write(b, mov, poses, out)
    check(HARD + ".kicad_pcb", out, cfg)
    assert rows["placed"]["hard"] < 1e-6 and rows["placed"]["crossings"] < rows["input"]["crossings"]
    new = {p.ref: p for p in place.parts(Board(out))}
    groups = [g for g in place.mirrored(mov, [(1, 1), (-1, 1), (1, -1), (-1, -1)], 100, 100) if len(g) == 4]
    assert len(groups) == 51
    for g in groups:
        x, y = new[mov[g[0][0]].ref].mid
        for i, sx, sy, _ in g:
            q = new[mov[i].ref]
            assert math.hypot(q.mid[0] - 100 - sx * (x - 100), q.mid[1] - 100 - sy * (y - 100)) < 1e-4, q.ref
    place.write(b, mov, [(*p.mid, p.rot) for p in mov], out)
    with open(out, encoding="utf-8") as f:
        assert f.read() == b.text, "a board whose parts stay must not change at all"


def test_large(d):
    """FETs and ICs too: first alone, then with the small parts; side, symmetry and gaps hold, and partners end up together"""
    cfg, b = config.load(HARD + "_all.json"), Board(HARD + ".kicad_pcb")
    mov, info = place.problem(b, cfg, d)
    assert (info["moving"], info["large"], info["mirrored"]) == (309, 98, 72), info
    with open(os.path.join(d, "large.txt"), encoding="utf-8") as f:
        assert int(f.readline().split()[10]) == 98, "the first problem holds the large parts only"
    poses, rows = place.anneal(cli.binary("kpl"), d, 15000, 1, 8000)
    out = os.path.join(d, "large.kicad_pcb")
    place.write(b, mov, poses, out)
    check(HARD + ".kicad_pcb", out, cfg)
    assert rows["placed"]["hard"] < 1e-6 and rows["placed"]["cost"] < rows["input"]["cost"]
    new, old = [{p.ref: p for p in place.parts(x)} for x in (Board(out), b)]
    assert math.dist(new["U101"].mid, old["U101"].mid) > 0.1 and new["J1"].mid == old["J1"].mid
    for r, sx, sy in (("U201", -1, 1), ("U301", 1, -1), ("U401", -1, -1)):
        x, y = [v - 100 for v in new["U101"].mid]
        assert any(math.hypot(new[r].mid[0] - 100 - i * x, new[r].mid[1] - 100 - j * y) < 1e-4 for i in (1, -1) for j in (1, -1)), r


def test_wide(d):
    """Strips of wide copper join their parts, keep off other nets, and stay in the file until the parts are placed again"""
    cfg, b, out = config.load(HARD + "_all.json"), Board(HARD + ".kicad_pcb"), os.path.join(d, "wide.kicad_pcb")
    cfg["place"]["wide"][0].update(nets="PH_U")
    everything = place.parts(b)
    found = wide.strips(b, everything, cfg)
    assert len(found) == 4 and all(s["joined"] and 1 < s["width"] <= 2 for s in found), found
    for s in found:
        (_, ring), = s["shapes"]
        for p in everything:
            for q in p.pads:
                if q.net == s["net"] and p.ref[0] == "Q":
                    assert min(to_line(q.x, q.y, *u, *v) for u, v in zip(ring, ring[1:] + ring[:1])) < 1.2 or inside(q.x, q.y, ring), (p.ref, s["net"])
                if q.npth:
                    assert min(to_line(q.x, q.y, *u, *v) for u, v in zip(ring, ring[1:] + ring[:1])) > q.drill / 2 + 0.85, "too close to a screw"
    wide.draw(b, found)
    b.save(out)
    c = Board(out)
    assert [(z.net, z.layers) for z in c.zones if z.name == WIDE] == [(s["net"], ["F.Cu"]) for s in found]
    mov = [p for p in place.parts(c) if place.movable(p, cfg["place"])]
    place.write(c, mov, [(*p.mid, p.rot) for p in mov], os.path.join(d, "again.kicad_pcb"))
    with open(os.path.join(d, "again.kicad_pcb"), encoding="utf-8") as f:
        assert f.read().split() == b.text.split(), "strips of an earlier placement have to go"


def test_both_sides(d):
    """Copper from the FETs to the current-sense resistors under them, on the other side, with vias between"""
    cfg, b, out = config.load(HARD + ".json"), Board(HARD + ".kicad_pcb"), os.path.join(d, "both.kicad_pcb")
    cfg["place"]["wide"] = [{"nets": "PH_U", "parts": ["Q*", "TP?0[1-3]"], "width": 2.0},
                            {"nets": "SH_U", "parts": ["Q*", "R?05"], "width": 2.0, "side": "both"}]
    found = [s for s in wide.strips(b, place.parts(b), cfg)]
    assert len(found) == 8 and all(s["joined"] for s in found), found
    assert all([x for x, _ in s["shapes"]] == ["F.Cu", "B.Cu"] for s in found if "SH" in s["net"]), found
    wide.draw(b, found)
    b.save(out)
    c = Board(out)
    c.tracks = []
    for z in c.zones:                               # KiCad has not filled them yet
        z.fills = {x: z.outline for x in z.layers} if z.name == WIDE else {}
    n = padvias.stitch(c, cfg)
    assert sorted(n) == ["/Cell_M%d/SH_U" % k for k in (1, 2, 3, 4)] and min(n.values()) >= 3, n
    cfg["via_in_pad"] = False
    c.tracks = []
    padvias.stitch(c, cfg)
    assert not any(inside(*t.pts[0], q) for t in c.tracks for p in c.pads for v in p.polys.values() for q in v), "no vias in pads"


def test_joined(d):
    """Without the small parts, a net goes on through a resistor in it"""
    b, cfg = Board(HARD + ".kicad_pcb"), config.load(HARD + "_all.json")
    everything = place.parts(b)
    kinds = {k: [p for p in everything if place.movable(p, cfg["place"]) == k] for k in ("small", "large")}
    nets = sorted({q.net for p in everything for q in p.pads if q.net})
    joined, crowd = place.without(kinds["small"], kinds["large"], nets, [2 * (n == "GND") + ("V" in n and "/V" not in n) for n in nets])
    end = lambda n: joined.get(n, n)
    r = next(p for p in kinds["small"] if p.ref == "R101")
    assert end(r.pads[0].net) == end(r.pads[1].net) and "GND" not in joined and max(crowd.values()) <= 2


SMALL = """(kicad_pcb (version %s) (generator pcbnew)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user) (47 "F.CrtYd" user))
  (footprint "l:R_0402" (layer "F.Cu") %s (property "Reference" "R1" (at 0 -1 30) (layer "F.SilkS"))
    (fp_rect (start -0.8 -0.5) (end 1.2 0.5) (stroke (width 0.05) (type default)) (fill no) (layer "F.CrtYd"))
    (pad "1" smd rect (at -0.5 0) (size 0.5 0.6) (layers "F.Cu") (net "A"))
    (pad "2" smd rect (at 0.5 0) (size 0.5 0.6) (layers "F.Cu") (net "B")))
  (footprint "l:R_0402" (locked yes) (layer "F.Cu") %s (property "Reference" "R2")
    (pad "1" smd rect (at -0.5 0) (size 0.5 0.6) (layers "F.Cu") (net "A"))
    (pad "2" smd rect (at 0.5 0) (size 0.5 0.6) (layers "F.Cu") (net "B")))
  (gr_rect (start 0 0) (end 30 20) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
  %s
)
"""


def test_partners(d):
    """The list of parts that are too far from their partner leaves out nets that end on a plane"""
    cfg = config.load(DEMO + ".json")
    cfg["place"]["near"] = [{"part": "C*", "to": "Y*", "mm": 0.5}]
    far = place.too_far(place.parts(Board(DEMO + ".kicad_pcb")), ["GND"], cfg["place"])
    assert far and {f[4] for f in far} <= {"XIN", "XOUT"} and all(f[0] > 1.5 and f[3] == "Y1" for f in far), far


def test_formats(d):
    """Turning a part whose courtyard is not centred, in the way KiCad 10 and KiCad 11 write places"""
    path, out = os.path.join(d, "in.kicad_pcb"), os.path.join(d, "out.kicad_pcb")
    o = config.load()["place"]
    for version, at in (("20260206", "(at %d 5)"), ("20261217", "(transform (translate %d 5) (scale 1 1))"), ("20261217", "(transform (translate %d 5) (rotate 0))")):
        with open(path, "w", encoding="utf-8") as f:
            f.write(SMALL % (version, at % 5, at % 9, ""))
        b = Board(path)
        assert [place.movable(p, o) for p in place.parts(b)] == ["small", ""], "a locked part stays"
        p = place.parts(b)[0]
        assert math.hypot(p.mid[0] - 5.2, p.mid[1] - 5) < 1e-9
        assert place.movable(p, o) in ("small", "large")
        place.write(b, [p], [(12, 8, 1)], out)      # a quarter turn, counter-clockwise on the screen
        q = place.parts(Board(out))[0]
        assert math.hypot(q.mid[0] - 12, q.mid[1] - 8) < 1e-5 and q.a == 90
        assert [(round(v.x, 4), round(v.y, 4)) for v in q.pads] == [(12, 8.7), (12, 7.7)]
        xs, ys = zip(*q.pads[0].polys["F.Cu"][0])
        assert abs(max(xs) - min(xs) - 0.6) < 1e-6 and abs(max(ys) - min(ys) - 0.5) < 1e-6, "the pad has to turn with its part"
        assert q.node.get("property").nums("at")[2] == 120


def test_tracks(d):
    path, out = os.path.join(d, "t.kicad_pcb"), os.path.join(d, "t_out.kicad_pcb")
    with open(path, "w", encoding="utf-8") as f:
        f.write(SMALL % ("20260206", "(at 5 5)", "(at 9 5)", '(segment (start 4 5) (end 4 9) (width 0.2) (layer "F.Cu") (net "A") (uuid "T1"))'))
    code, _ = run("place", path, "-o", out)
    assert "--drop-tracks" in str(code) and not os.path.exists(out), "tracks are never dropped without being asked"
    code, text = run("place", path, "-o", out, "--drop-tracks", "--seeds", 1, "--moves", 500, "--no-render")
    assert code == 0 and not Board(out).tracks, text
    assert "must not overwrite" in str(run("place", path, "-o", path)[0])


def test_heap(d):
    """A board as it is after "Update PCB from Schematic": every part in a heap beside the outline"""
    heap, cfgfile, out = os.path.join(d, "heap.kicad_pcb"), os.path.join(d, "heap.json"), os.path.join(d, "out.kicad_pcb")
    b = Board(DEMO + ".kicad_pcb")
    everything = place.parts(b)
    places = {p.ref: p.mid for p in everything}
    for p in everything:
        p.rot = 0
    place.write(b, everything, [(60 + 12 * (i % 6), 10 + 9 * (i // 6), 0) for i in range(len(everything))], heap)
    assert all(place.beside(Board(heap), p) for p in place.parts(Board(heap)))
    with open(DEMO + ".json", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["place"] = {"parts": ["C*", "R*", "D*"], "large": ["U*", "Y*"]}
    with open(cfgfile, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    # A failed placement retains its work directory. Use a fresh output for the retry.
    code, text = run("place", heap, "-c", cfgfile, "-o", os.path.join(d, "missing.kicad_pcb"), "--seeds", 2, "--moves", 6000)
    assert "J1" in str(code) and "beside the board" in str(code), (code, text)
    cfg["place"]["at"] = [dict(part="J1", x=17, y=24.4), dict(part="J2", x=12, y=1.6), dict(part="J3", x=32.3, y=19, angle=90),
                          dict(part="J4", x=0.5, y=14, angle=270)] + [dict(part=h, x=places[h][0], y=places[h][1]) for h in ("H1", "H2")]
    with open(cfgfile, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    code, text = run("place", heap, "-c", cfgfile, "-o", out, "--seeds", 2, "--moves", 6000)
    assert not code and "J4 reaches 0.5 mm over the edge" in text, text
    now = {p.ref: p for p in place.parts(Board(out))}
    assert not any(place.beside(Board(out), p) for p in now.values())
    for r in cfg["place"]["at"]:
        p = now[r["part"]]
        assert math.hypot(p.mid[0] - r["x"], p.mid[1] - r["y"]) < 0.001 and (p.a - r.get("angle", 0)) % 360 == 0, r
    code, text = run("parts", heap)
    assert not code and text.count("BESIDE THE BOARD") == len(everything), text


MARK = """  (footprint "Fiducial:Fiducial_1mm_Mask2mm" %s (layer "F.Cu") (uuid "00000000-0000-0000-0000-0000000000%02d") (at %g %g)
    (property "Reference" "%s" (at 0 -2 0) (layer "F.SilkS"))
    (fp_circle (center 0 0) (end 1.25 0) (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))
    (pad "" smd circle (at 0 0) (size 1 1) (property pad_prop_fiducial_glob) (layers "F.Cu" "F.Mask") (solder_mask_margin 0.5) (clearance 0.6)))
"""


def test_marks(d):
    """Alignment marks take corners before the rest is placed; no net pulls them, and they never end up beside the board"""
    path, cfgfile = [os.path.join(d, n) for n in ("m.kicad_pcb", "m.json")]
    with open(DEMO + ".kicad_pcb", encoding="utf-8") as f:
        text = f.read().rstrip()
    with open(DEMO + ".json", encoding="utf-8") as f:
        cfg = json.load(f)

    def place_with(places, seeds=1, moves=3000, **more):
        """places: (x, y, reference, "" or "locked") of every mark -> its place afterwards, and the board"""
        with open(path, "w", encoding="utf-8") as f:
            f.write(text[:-1] + "".join(MARK % ("(locked yes)" * bool(k), i, x, y, r) for i, (x, y, r, k) in enumerate(places)) + ")\n")
        with open(cfgfile, "w", encoding="utf-8") as f:
            json.dump(dict(cfg, place=dict(cfg["place"], **more)), f)
        out = os.path.join(tempfile.mkdtemp(dir=d), "m_out.kicad_pcb")
        code, said = run("place", path, "-c", cfgfile, "-o", out, "--seeds", seeds, "--moves", moves, "--no-render")
        assert code == 0, (code, said)
        b = Board(out)
        return [p for p in place.parts(b) if place.is_mark(p)], b
    beside = [(50 + 5 * i, 5, "REF**", "") for i in range(4)]
    for n, big in ((1, []), (2, []), (3, ["FID*", "REF*", "U*", "Y*"]), (4, [])):
        marks, b = place_with(beside[:n], large=big)
        assert len(marks) == n and not any(place.beside(b, p) for p in marks)
        corners = {(p.x > 17, p.y > 13) for p in marks}
        assert len(corners) == n, "each has a corner of its own"
        if n == 2:
            assert len({c[0] for c in corners}) == len({c[1] for c in corners}) == 2, "two marks take a diagonal"
        for p in marks:
            assert min(p.x, p.y, 34 - p.x, 26 - p.y) > 3.35, "assembly machines hold the board at its edge"
            for q in place.parts(b):
                if q.node is not p.node and q.side == p.side:
                    w, h = q.box if round(q.a / 90) % 2 == 0 else q.box[::-1]
                    gap = math.hypot(max(abs(q.mid[0] - p.x) - w / 2, 0), max(abs(q.mid[1] - p.y) - h / 2, 0))
                    assert gap > 1.25, "%s stands on the mark at %.1f, %.1f" % (q.ref, p.x, p.y)
    marks, b = place_with(beside[:1])
    m, grid = marks[0], os.path.join(d, "grid")
    settings = config.load(cfgfile)
    with contextlib.redirect_stdout(io.StringIO()):
        export(b, grid, settings)
    with open(os.path.join(grid, "nets.txt"), encoding="utf-8") as f:
        nx, ny, layers = map(int, f.read().split("\n")[1].split()[:3])
    who = np.fromfile(os.path.join(grid, "padnet.bin"), np.int16).reshape(layers, ny, nx)[0]
    g = settings["grid_mm"]
    for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)):    # pad 0.5 mm + clearance of the mark 0.6 mm + half a track
        assert who[int((m.y + y * 1.12) / g), int((m.x + x * 1.12) / g)] != 0, "tracks have to keep the clearance the mark asks for"
    marks, b = place_with([(8, 20, "FID1", "locked"), (50, 5, "FID2", ""), (55, 5, "FID3", "")])
    assert (marks[0].x, marks[0].y) == (8, 20) and not any(place.beside(b, p) for p in marks), "a locked mark stays"
    marks, _ = place_with(beside[:2], marks="stay", large=["REF*"])
    assert [(p.x, p.y) for p in marks] == [(50, 5), (55, 5)], "for marks on the frame around the boards"
    marks, _ = place_with([(8, 20, "FID1", ""), (50, 5, "FID2", "")], at=[dict(part="FID2", x=28, y=8)], large=["FID*"])
    assert (marks[1].x, marks[1].y) == (28, 8), "a place from the settings holds"


def test_loose(d):
    """A part without nets cannot wander off the board during the search, even if it is no alignment mark"""
    cfg, b = config.load(DEMO + ".json"), Board(DEMO + ".kicad_pcb")
    cfg["place"]["large"] = ["U*", "Y*", "H*", "J*"]
    for q in b.pads:
        q.net = "" if q.uid in {u.uid for p in place.parts(b) if p.ref in ("J4", "J3", "C5", "R5") for u in p.pads} else q.net
    mov, info = place.problem(b, cfg, d)
    for seed in range(1, 5):
        poses, _ = place.anneal(cli.binary("kpl"), d, 20000, seed, 8000 * (info["first"] > 0))
        assert all(-1 < x < 35 and -1 < y < 27 for p, (x, y, _) in zip(mov, poses) if not any(q.net for q in p.pads)), seed


if __name__ == "__main__":
    for test in (test_heap, test_marks, test_loose, test_demo, test_mirror, test_large, test_wide, test_both_sides, test_joined, test_partners, test_formats, test_tracks):
        with tempfile.TemporaryDirectory() as tmp:
            test(tmp)
    print("ok: placement, large parts, mirrored parts, formats of KiCad 10 and 11")
