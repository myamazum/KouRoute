"""Checks pfr alone, without KiCad: three nets want the same gap in a wall and have to share out the three gaps.

usage: python3 tests/test_pfr.py   (needs numpy and the built pfr)
"""
import os
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NX, NY, G = 120, 80, 0.05
RQT = 0.1           # 0.1 mm track and 0.1 mm clearance: radius + half clearance


def main(*options):
    wall = np.ones(NY, bool)
    for c in (12, 40, 68):                          # three gaps, each wide enough for one track
        wall[c - 1:c + 2] = False
    padnet = np.zeros((1, NY, NX), "<i2")
    padnet[0, wall, 58:62] = -1
    rows = {1: 30, 2: 40, 3: 50}
    with tempfile.TemporaryDirectory() as d:
        padnet.tofile(d + "/padnet.bin")
        np.zeros((1, NY, NX), "<i2").tofile(d + "/vpad.bin")
        np.ones((NY, NX), np.uint8).tofile(d + "/vblock.bin")
        np.zeros((NY, NX), np.uint8).tofile(d + "/planes.bin")
        with open(d + "/nets.txt", "w") as f:
            f.write("KOUROUTE 1\n%d %d 1 %g 0 %g 0.3 0.5 3\n1\n" % (NX, NY, G, RQT))
            for n, r in rows.items():
                f.write("NET %d 0 %g 0.3 2\nT 1 0 %d 5\nT 1 0 %d 114\n" % (n, RQT, r, r))
        p = subprocess.run([os.path.join(ROOT, "pfr"), d, d + "/out.txt", *options], stderr=subprocess.PIPE, universal_newlines=True)
        assert p.returncode == 0, p.stderr
        first, last = p.stderr.strip().splitlines()[0], p.stderr.strip().splitlines()[-1]
        assert "conflict_cells 0 " not in first, "the nets should overlap at first"
        assert "conflict_cells 0 nets_in_conflict 0 failed 0" in last, last
        cells, net = {}, None
        for ln in open(d + "/out.txt"):
            t = ln.split()
            if t and t[0] == "NET":
                net = int(t[1])
            elif t and t[0] == "P":
                v = list(map(int, t[1:]))
                cells.setdefault(net, []).extend(zip(v[1::3], v[2::3]))
    assert set(cells) == set(rows)
    for n, r in rows.items():                       # both ends reached
        assert (r, 5) in cells[n] and (r, 114) in cells[n]
        assert all(padnet[0, j, i] != -1 for j, i in cells[n]), "went through the wall"
    pts = {n: np.array(c, float) * G for n, c in cells.items()}
    for a in pts:
        for b in pts:
            if a < b:                               # 0.1 mm wide tracks, 0.1 mm apart -> centres 0.2 mm apart
                dist = np.hypot(*(pts[a][:, None, :] - pts[b][None, :, :]).transpose(2, 0, 1)).min()
                assert dist >= 0.2 - 1e-9, "nets %d and %d are only %.3f mm apart" % (a, b, dist)
    print("ok: %s" % last)


def test_neck():
    """A 0.3 mm track cannot leave a pin between two others: it needs a neck there, and only there."""
    wide = 0.2                                      # reach of a 0.3 mm track with 0.1 mm clearance
    padnet = np.zeros((1, NY, NX), "<i2")
    padnet[0, :, 0:20] = -1                         # neighbours left and right of a slot three cells wide
    padnet[0, 39:42, 5:20] = 0
    with tempfile.TemporaryDirectory() as d:
        padnet.tofile(d + "/padnet.bin")
        np.zeros((1, NY, NX), "<i2").tofile(d + "/vpad.bin")
        np.ones((NY, NX), np.uint8).tofile(d + "/vblock.bin")
        np.zeros((NY, NX), np.uint8).tofile(d + "/planes.bin")
        with open(d + "/nets.txt", "w") as f:
            f.write("KOUROUTE 2\n%d %d 1 %g 0 %g 0.3 0.5 1\n1\nNET 1 0 %g 0.3 %g 2\nT 1 0 40 10\nT 1 0 40 100\n" % (NX, NY, G, RQT, wide, RQT))

        def run(*opt):
            p = subprocess.run([os.path.join(ROOT, "pfr"), d, d + "/out.txt"] + list(opt), stderr=subprocess.PIPE, universal_newlines=True)
            assert p.returncode == 0, p.stderr
            with open(d + "/out.txt") as f:
                return p.stderr.strip().splitlines(), [ln.split() for ln in f if ln[:2] in ("P ", "N ")]
        log, lines = run()
        assert "failed 1" in log[-1] and len(log) == 1, "what cannot be routed must not be tried again and again"
        log, lines = run("--neck", "1")
        assert "conflict_cells 0 nets_in_conflict 0 failed 0" in log[-1], log[-1]
        assert {ln[0] for ln in lines} == {"P", "N"}
        for ln in lines:
            i = [int(x) for x in ln[3::3]]
            if ln[0] == "N":
                assert min(i) == 10 and max(i) <= 10 + 1 / G, "the neck is too long"
            else:
                assert min(i) >= 20 and max(i) == 100, "a wide track in the slot"
        assert not run("--neck", "0.2")[1], "a neck that is too short leads nowhere"
    print("ok: neck at a narrow pin")


if __name__ == "__main__":
    test_neck()
    main()
    sys.exit(main("--spread-history"))
