"""Checks differential pairs and equal lengths without KiCad: both tracks side by side, clear of everything, and as long as asked.

usage: python3 tests/test_pairs.py   (needs numpy and the built pfr)
"""
import contextlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kouroute import config, pairs  # noqa: E402
from kouroute.board import Board  # noqa: E402
from kouroute.clean import prune  # noqa: E402
from kouroute.export_grid import export  # noqa: E402
from kouroute.spokes import gap  # noqa: E402
from kouroute.tune import Shape, bent  # noqa: E402

PAD = '(pad "%d" smd rect (at %g %g) (size %g %g) (layers "F.Cu") (net "%s"))'
HEAD = """(kicad_pcb (version 20260206) (generator pcbnew) (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (gr_rect (start 0 0) (end 30 20) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
"""
CLASS = {"name": "Default", "track_width": 0.15, "clearance": 0.15, "via_diameter": 0.5, "via_drill": 0.25,
         "diff_pair_width": 0.2, "diff_pair_gap": 0.15, "diff_pair_via_gap": 0.2}


def part(ref, x, y, pads):
    """pads: [(x, y, w, h, net), ...]"""
    return '(footprint "lib:%s" (layer "F.Cu") (at %g %g) (property "Reference" "%s" (at 0 0) (layer "F.Fab"))\n  %s)' % (
        ref, x, y, ref, "\n  ".join(PAD % ((k + 1,) + v) for k, v in enumerate(pads)))


def column(nets, pitch=0.5):
    return [(0, (k - (len(nets) - 1) / 2) * pitch, 1.2, 0.3, n) for k, n in enumerate(nets)]


def routed(d, parts, **settings):
    """-> board with its pairs, report, lines"""
    path = os.path.join(d, "b.kicad_pcb")
    with open(path, "w", encoding="utf-8") as f:
        f.write(HEAD + "\n".join(parts) + ")\n")
    with open(os.path.join(d, "b.kicad_pro"), "w", encoding="utf-8") as f:
        json.dump({"board": {"design_settings": {"rules": {"min_clearance": 0.1}}}, "net_settings": {"classes": [CLASS]}}, f)
    with open(os.path.join(d, "b.json"), "w", encoding="utf-8") as f:
        json.dump(settings, f)
    cfg, b = config.load(os.path.join(d, "b.json")), Board(path)

    def side_by_side(board, todo, rules, turn, guard):
        info = export(board, d + "/grid", cfg, only=set(), pairs=todo, guard=guard)
        p = subprocess.run([os.path.join(ROOT, "pfr"), d + "/grid", d + "/out.txt", "--iters", "20"], stderr=subprocess.PIPE, universal_newlines=True)
        assert p.returncode == 0, p.stderr
        return pairs.read(d + "/out.txt", info, todo, rules)
    with contextlib.redirect_stdout(io.StringIO()):
        rep = pairs.route(b, cfg, lambda *a: None, side_by_side, lambda board, name: [])
    return b, rep, rep.measure(b)


def check(b, rep):
    """No copper of two nets is closer than it may be, and nothing has a loose end"""
    gaps = {frozenset(p.nets): p.gap for p in rep.pairs}
    shapes = [(t.net, t.layer, q) for t in b.tracks for q in t.polys()] + [(p.net, x, q) for p in b.pads for x in p.polys for q in p.polys[x]]
    for k, (n, x, q) in enumerate(shapes):
        for m, y, r in shapes[:k]:
            if n != m and (x == y or None in (x, y)):
                need = gaps.get(frozenset((n, m)), 0.15)
                near = min(gap(a, c, r) for a, c in zip(q, q[1:] + q[:1]))
                assert near >= need - 0.006, "%s and %s on %s are %.3f mm apart" % (n, m, x, near)
    n = len(b.tracks)
    for net in {t.net for t in b.tracks}:
        prune(b, net)
    assert len(b.tracks) == n, "loose ends"


def main():
    # names
    nets = {"USB_DP", "USB_DM", "D+", "D-", "/a/CK_N", "/a/CK_P", "L_P0", "L_N0", "EN", "SDA"}
    assert pairs.partner("USB_DP", nets) == ("USB_DM", False) and pairs.partner("D-", nets) == ("D+", True)
    assert pairs.partner("/a/CK_P", nets) == ("/a/CK_N", True) and pairs.partner("L_P0", nets) == ("L_N0", True)
    assert pairs.partner("EN", nets) == (None, False) == pairs.partner("SDA", nets)

    # a bend adds as much as it says
    s, line = Shape(0.2, 0.15, 0.35), [(0, 0), (10, 0)]
    for h in (0.2, 0.7, 2.0):
        q = bent(line, [(0, 2, h, 1)], s)
        assert abs(sum(math.dist(a, c) for a, c in zip(q, q[1:])) - 10 - s.gain(h)) < 1e-9 and abs(max(y for _, y in q) - h) < 1e-9

    with tempfile.TemporaryDirectory() as d:
        # two pairs of different length round a part that is in the way; equal length for both
        wall = part("W", 15, 9, [(0, 0, 2, 6, "X")])
        ends = [part("J1", 3, 8, column(["A_P", "A_N", "G", "B_P", "B_N"])), part("J2", 26, 8, column(["A_P", "A_N"])), part("J3", 21, 15, column(["B_P", "B_N"]))]
        b, rep, (data, lines) = routed(d, ends + [wall], pairs=[{"nets": "[AB]_*", "skew": 0.1}], match=[{"nets": "[AB]_*", "within": 0.2}])
        check(b, rep)
        assert len(data["pairs"]) == 2 and all(p["ok"] and p["side_by_side"] > 0.8 and p["vias"] == [0, 0] for p in data["pairs"]), lines
        assert data["match"][0]["ok"], lines
        b.save(d + "/c.kicad_pcb")
        assert rep.measure(Board(d + "/c.kicad_pcb"))[0] == data, "the same after the board is read again"

        # a fence on the front from edge to edge: to the back and up again, both together
        fence = part("W", 15, 10, [(0, k - 9.25, 1, 0.8, "F%d" % k) for k in range(20)])
        ends = [part("J1", 3, 8, column(["U_DP", "U_DM"])), part("J2", 26, 10, column(["U_DP", "U_DM"]))]
        b, rep, (data, lines) = routed(d, ends + [fence], pairs=[{"nets": "U_*", "gap": 0.12}])
        check(b, rep)
        assert data["pairs"][0]["ok"] and data["pairs"][0]["vias"] == [2, 2] and data["pairs"][0]["side_by_side"] > 0.7, lines
        assert data["pairs"][0]["gap_mm"] == 0.15, "KiCad does not know this pair, so the clearance holds between its tracks"

        # crossed pads at one end: round the back of them, or left open for the other search; never a short
        ends = [part("J1", 3, 8, column(["C_P", "C_N"])), part("J2", 26, 8, column(["C_N", "C_P"]))]
        b, rep, (data, lines) = routed(d, ends, pairs=[{"nets": "C_*"}])
        opened = sum(sum(w.open) for p in rep.pairs for w in p.ways)
        assert opened == 1 or data["pairs"][0]["ok"], lines

        # a mistake in the settings
        try:
            routed(d, ends, pairs=[{"nets": "SD*"}])
        except config.ConfigError as e:
            assert "no two nets" in str(e)
        else:
            raise AssertionError("a pattern without a pair is a mistake in the settings")
    print("ok: pairs side by side, on one layer and through vias, and of equal length")


if __name__ == "__main__":
    sys.exit(main())
