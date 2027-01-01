"""Route with KouRoute PFR, blocking drill holes through all 2 mm paths."""

import itertools
from pathlib import Path

import numpy as np

from kouroute import clean, cli, config, drc, export_grid
from kouroute.board import Board, Track
from kouroute.routes import read_routes

from .layout import SRC, build


def export_reserved(board, path, cfg, meta):
    ret = export_grid.export(board, path, cfg)
    nx, ny, nl = map(
        int, (Path(path) / "nets.txt").read_text().splitlines()[1].split()[:3]
    )
    f = Path(path) / "vblock.bin"
    block = np.fromfile(f, dtype=np.uint8).reshape(ny, nx)
    g = ret["g"]
    grid = export_grid.Grid(
        ret["x0"],
        ret["y0"],
        ret["x0"] + (nx - 0.01) * g,
        ret["y0"] + (ny - 0.01) * g,
        g,
    )
    for t in board.tracks:
        if t.layer == "F.Cu" and "/PH_" in t.net and t.size == 2.0:
            j, i, mask = grid.mask(t.pts, 1.13)
            block[j : j + mask.shape[0], i : i + mask.shape[1]] |= mask
    # Reserve the swept copper of the phase bridges, including possible tap points.
    padfile = Path(path) / "padnet.bin"
    plane = np.fromfile(padfile, dtype="<i2").reshape(nl, ny, nx)
    for net, t in meta.items():
        a, z = t["pre"][-1], t["post"][0]
        dx = 1 if a[0] < 100 else -1
        dy = 1 if a[1] > 100 else -1
        small = t["h"][1] in "14" and net[-1] in "UV"
        for w in [0.225] if small else [0.225, 0.45]:
            e = 0.90 if small else 0.45
            sweep = [
                (a[0], a[1] + dy * e),
                (a[0] + dx * w, a[1] + dy * (e + w)),
                (a[0] + dx * w, z[1] - dy * (0.45 + w)),
                (z[0], z[1] - dy * 0.45),
            ]
            for arr, dist, value in ((block, 0.59, 1), (plane[0], 0.411, -1)):
                j, i, mask = grid.mask(sweep, dist)
                arr[j : j + mask.shape[0], i : i + mask.shape[1]][mask] = value
    plane.tofile(padfile)
    block.tofile(f)
    return ret


def correct_sense(tracks):
    """Shift only the matching B.Cu bends of the U3.7 sense lead, in mm."""
    net = "/VBAT_IN"
    bends = {
        (103.645, 120.855): (103.605, 120.895),
        (104.695, 123.095): (104.735, 123.135),
        (104.695, 124.075): (104.735, 124.035),
    }
    before = [
        (103.645, 117.425),
        (103.645, 120.855),
        (104.555, 121.765),
        (104.555, 122.955),
        (104.695, 123.095),
        (104.695, 124.075),
        (104.135, 124.635),
    ]
    segments = {
        (tuple(t.pts[0]), tuple(t.pts[1])): t
        for t in tracks
        if t.net == net and t.layer == "B.Cu" and t.size == 0.3
    }
    edges = list(itertools.pairwise(before))
    if not all(e in segments for e in edges):
        return False
    for e in edges:
        segments[e].pts = [bends.get(p, p) for p in e]
    lead = (103.605, 117.465)
    segments[edges[0]].pts[0] = lead
    tracks.append(Track(net, [before[0], lead], 0.3, "B.Cu"))
    return True


def route(root, replay=None):
    board, meta, trunks = build(root / "layout")
    cfg = config.load(Path(__file__).with_name("settings.json"))
    cli.add_planes(board, cfg)
    start = root / "start.kicad_pcb"
    board.save(str(start))
    cli.copy_rules(SRC, start)
    kicad = drc.KiCad()
    if kicad.kind != "cli" or not kicad.version.startswith("10."):
        raise RuntimeError("KiCad CLI 10.x required")
    kicad.check(str(start), str(root / "start_drc.json"), save=True)
    board = Board(str(start))
    fixed = {t.uid for t in board.tracks}
    grid = root / "grid"
    info = export_reserved(board, grid, cfg, meta)
    output = root / "routes.txt"
    if replay:
        import hashlib

        data = replay.read_bytes()
        if (
            hashlib.sha256(data).hexdigest()
            != "3ad60f0bf1ae1eed94c461139db0ec036a0a2700e9da503cef73f7e953076856"
        ):
            raise ValueError("not the recorded KouESC run")
        output.write_bytes(data)
    else:
        r = cfg["router"]
        cli.run_pfr(
            [
                cli.binary("pfr"),
                grid,
                output,
                "--spread-history",
                "--iters",
                r["iterations"],
                "--pf",
                r["pf_start"],
                "--pf-mul",
                r["pf_mul"],
                "--pf-max",
                r["pf_max"],
                "--history",
                r["history"],
                "--via-cost",
                r["via_cost"],
                "--max-expand",
                r["max_expand"],
            ],
            root / "pfr.log",
            False,
        )
    read_routes(board, output, info)
    if correct_sense(board.tracks):
        print("Adjusted /VBAT_IN by 0.040 mm at D104 and R13")
    path = root / "signals.kicad_pcb"
    for _ in range(7):
        board.save(str(path))
        cli.copy_rules(SRC, path)
        violations = kicad.check(str(path), str(root / "signals_drc.json"))
        if not clean.strip(board, violations, fixed):
            break
    else:
        raise RuntimeError("cleanup did not converge")
    summary = drc.summary(violations)
    print("signals", summary)
    if any(summary[k] for k in ("routing_errors", "other_errors", "unconnected")):
        raise RuntimeError("signal routing failed, see signals_drc.json")
    return path, meta, trunks
