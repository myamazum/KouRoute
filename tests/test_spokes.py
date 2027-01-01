"""Checks that pads with too few spokes to a zone get another way in, and only where there is room.  Needs no KiCad."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kouroute import config, padvias, respoke  # noqa: E402
from kouroute.board import Board  # noqa: E402
from kouroute.spokes import Spokes, starved  # noqa: E402

# a pad of 1 x 1 mm in a gap of 0.3 mm; the only spoke goes left, a track of another net passes on the right
BOARD = """(kicad_pcb (version 20260206) (generator pcbnew)
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (footprint "lib:A" (layer "F.Cu") (at 10 10)
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "GND"))
    (pad "2" smd rect (at -5 0) (size 1 1) (layers "F.Cu") (net "GND")))
  (gr_rect (start 0 0) (end 20 20) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
  %s
  (zone (net "GND") (layer "F.Cu") (connect_pads (clearance 0.2)) (min_thickness 0.2)
    (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3))
    (polygon (pts (xy 2 2) (xy 18 2) (xy 18 18) (xy 2 18)))
    (filled_polygon (layer "F.Cu") (pts (xy 2 2) (xy 10.9 2) (xy 10.9 9.2) (xy 9.2 9.2) (xy 9.2 9.85) (xy 9.6 9.85) (xy 9.6 10.15)
      (xy 9.2 10.15) (xy 9.2 10.8) (xy 10.9 10.8) (xy 10.9 18) (xy 2 18)))))
"""
SEG = '(segment (start %g %g) (end %g %g) (width 0.2) (layer "F.Cu") (net "%s") (uuid "%s"))'
RIGHT = SEG % (11.2, 2, 11.2, 18, "SIG", "R")


def mended(items, protected=()):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "b.kicad_pcb")
        with open(path, "w", encoding="utf-8") as f:
            f.write(BOARD % "\n  ".join(items))
        b = Board(path)
        old = {t.uid for t in b.tracks}
        n = Spokes(b, config.load(None), protected).mend(starved([{"type": "starved_thermal", "items": [{"x": 10, "y": 10}]}]))
        return n, [t for t in b.tracks if t.uid not in old], old - {t.uid for t in b.tracks}


def main():
    n, new, _ = mended([RIGHT])
    (x, y), end = new[0].pts
    assert n == 1 and len(new) == 1 and (x, y) == (10, 10) and new[0].net == "GND" and new[0].layer == "F.Cu", new
    assert abs(end[1] - 10) > 0.8 and end[0] < 10.9, "up or down, the left has a spoke and the right a track"

    # tracks above and below as well: there is no way out
    n, new, _ = mended([RIGHT, SEG % (9, 9, 11.2, 9, "SIG", "U"), SEG % (9, 11, 11.2, 11, "SIG", "D")])
    assert n == 0 and not new, new

    # a bent track to a via in the zone is pulled straight
    via = '(via (at 10.4 8.6) (size 0.5) (drill 0.25) (layers "F.Cu" "B.Cu") (net "GND") (uuid "V"))'
    n, new, gone = mended([RIGHT, via, SEG % (10, 10, 10, 9.4, "GND", "A"), SEG % (10, 9.4, 10.4, 8.6, "GND", "B")])
    assert n == 1 and gone == {"A", "B"} and [t.pts for t in new] == [[(10, 10), (10.4, 8.6)]], (new, gone)
    # Protect either segment of a bent run, even when the other is new.
    for uid in ("A", "B"):
        _, _, gone = mended([RIGHT, via, SEG % (10, 10, 10, 9.4, "GND", "A"),
                              SEG % (10, 9.4, 10.4, 8.6, "GND", "B")], {uid})
        assert not gone, "spoke repair removed protected copper"
    # and a straight one is enough as it is
    n, new, gone = mended([RIGHT, via, SEG % (10, 10, 10.4, 8.6, "GND", "A")])
    assert n == 0 and not new and not gone

    # closed in by movable tracks: plan a way out, and name the nets that have to give way
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "b.kicad_pcb")
        shut = [RIGHT] + [SEG % (*v, n, n) for v, n in (((2, 9.1, 11.2, 9.1), "U"), ((2, 10.9, 11.2, 10.9), "D"))]
        with open(path, "w", encoding="utf-8") as f:
            f.write(BOARD % "\n  ".join(shut))
        b = Board(path)
        (p,) = respoke.plans(b, config.load(None), [(10, 10)], set(), [])
        assert len(p.nets) == 1 and p.nets <= {"SIG", "U", "D"} and [t.via for t in p.new] == [False, True], (p.nets, p.new)
        assert respoke.plans(Board(path), config.load(None), [(10, 10)], {"R", "U", "D"}, []) == [], "tracks that must stay"

    # a pad of 1 x 1 mm takes 2 x 2 vias of 0.4 mm; the zone on F.Cu stands in for the plane, its fill covers one pad
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "b.kicad_pcb")
        with open(path, "w", encoding="utf-8") as f:
            f.write(BOARD % RIGHT)
        b, cfg = Board(path), config.load(None)
        cfg.update(planes={"GND": "F.Cu"}, pad_vias=[{"nets": "G*", "min_size": 1.0, "pitch": 0.5, "via": 0.4, "drill": 0.2}])
        assert padvias.add(b, cfg) == 4 and sum(t.via and abs(t.pts[0][0] - 5) < 0.31 for t in b.tracks) == 4
        cfg["pad_vias"][0]["min_size"] = 1.1
        assert padvias.add(Board(path), cfg) == 0, "the pads are too small"
    print("ok: ways from pads into zones")


main()
