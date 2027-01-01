"""Build a deterministic set of reduced commutation circuits, KiCad 10."""

import json
import uuid
from itertools import pairwise
from pathlib import Path

FAMILIES = {
    "buck": (20, 6, 4, "VIN", "SW", "C1", "Q1", "Q2", "L1"),
    "esc": (24, 8, 6, "VBUS", "PH_U", "C2", "Q3", "Q4", "J1"),
}


def variants(family):
    return [
        "straight",
        *[f"in_{i}" for i in range(1, FAMILIES[family][2])],
        "inward",
        "outward",
    ] + (["thin", "parallel"] if family == "buck" else [])


RULES = {
    "min_track_width": 0.16,
    "min_clearance": 0.16,
    "min_copper_edge_clearance": 0.35,
    "min_hole_clearance": 0.2,
    "min_hole_to_hole": 0.25,
    "min_through_hole_diameter": 0.25,
    "min_via_diameter": 0.5,
    "min_via_annular_width": 0.1,
    "min_resolved_spokes": 1,
}
PRO = {
    "board": {"design_settings": {"rules": RULES}},
    "meta": {"filename": "power.kicad_pro", "version": 1},
    "net_settings": {
        "classes": [
            {
                "name": "Default",
                "track_width": 0.6,
                "clearance": 0.16,
                "via_diameter": 0.6,
                "via_drill": 0.3,
            }
        ],
        "meta": {"version": 3},
        "netclass_patterns": [],
    },
}


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def uid(s):
    return f'(uuid "{uuid.uuid5(uuid.NAMESPACE_URL, "urn:loopstudy:" + s)}")'


def footprint(ref, x, y, pads):
    out = [f'(footprint "" (layer "F.Cu") {uid(ref)} (at {x} {y})']
    for k, v, layer in (("Reference", ref, "F.SilkS"), ("Value", "test", "F.Fab")):
        out.append(
            f'(property "{k}" "{v}" (at 0 0) (layer "{layer}") (hide yes) {uid(ref + k)} (effects (font (size 1 1))))'
        )
    for i, (dy, n) in enumerate(pads, 1):
        pad = (
            'thru_hole circle (drill 0.6) (layers "*.Cu" "*.Mask")'
            if n == "REF"
            else 'smd rect (layers "F.Cu" "F.Mask" "F.Paste")'
        )
        out.append(
            f'(pad "{i}" {pad} (at 0 {dy}) (size 1.2 1.2) (net "{n}") {uid(ref + str(i))})'
        )
    return "\n".join(out) + ")"


def zone(net, layer, x, y, X, Y):
    return f'''(zone (net "{net}") (layer "{layer}") {uid(net + "plane")} (hatch edge 0.5)
    (connect_pads yes (clearance 0.2)) (min_thickness 0.2)
    (fill yes (thermal_gap 0.2) (thermal_bridge_width 0.2))
    (polygon (pts (xy {x} {y}) (xy {X} {y}) (xy {X} {Y}) (xy {x} {Y}))))'''


HEADER = """(kicad_pcb (version 20260206) (generator "loopstudy")
    (general (thickness 1.6)) (paper "A4")
    (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal)
    (5 "F.SilkS" user "F.Silkscreen") (1 "F.Mask" user) (3 "B.Mask" user)
    (13 "F.Paste" user) (25 "Edge.Cuts" user) (35 "F.Fab" user))
    (setup (pad_to_mask_clearance 0))"""


def build(family, mode):
    w, h, d, bus, sw, c, hi, lo, load = FAMILIES[family]
    x, y = 100, 80
    X, Y = x + w, y + h
    m = y + h // 2
    board = [
        HEADER,
        footprint(c, x, y, [(0, bus), (h, "PGND")]),
        footprint(hi, X, y, [(0, bus), (2, sw)]),
        footprint(lo, X, Y - 2, [(0, sw), (2, "PGND")]),
        footprint(load, X + 5, m, [(0, sw)]),
        footprint("TP1", 95, 76, [(0, "REF")]),
        f'(gr_rect (start 92 73) (end 136 101) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts") {uid("outline")})',
        zone("REF", "In1.Cu", 93, 74, 135, 100),
    ]

    def route(net, pts, width=0.6):
        for a, b in pairwise(pts):
            board.append(
                f'(segment (locked yes) (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {width}) (layer "F.Cu") (net "{net}") {uid(str((a, b, net)))})'
            )

    route(bus, [(x, y), (X, y)])
    route(sw, [(X, y + 2), (X, m), (X, Y - 2)])
    route(sw, [(X, m), (X + 5, m)])
    if mode != "base":
        if mode.startswith("in_"):
            d = int(mode[3:])
            mode = "inward"
        delta = {"inward": -d, "outward": d}.get(mode, 0)
        pts = (
            [
                (X, Y),
                (X - 2, Y),
                (X - 2 - d, Y + delta),
                (x + 2 + d, Y + delta),
                (x + 2, Y),
                (x, Y),
            ]
            if delta
            else [(X, Y), (x, Y)]
        )
        route("PGND", pts, 0.10 if mode == "thin" else 0.6)
    if mode == "parallel":
        route("PGND", [(X, Y), (X - 3, Y + 3), (x + 3, Y + 3), (x, Y)])
    return "\n".join(board + [")"]) + "\n"


def generate(root):
    root.mkdir(parents=True, exist_ok=False)
    for family, (_, _, _, bus, sw, c, hi, lo, _) in FAMILIES.items():
        target = root / family
        target.mkdir(parents=True, exist_ok=True)
        nets = [bus, sw, "PGND"]
        save(
            target / "plan.json",
            dict(
                auto=["PGND", "REF"],
                manual=[bus, sw],
                power=["PGND"],
                planes={},
                grid_mm=0.05,
                via_cost=250,
                smooth=True,
                audit={
                    "widths_mm": {n: 0.60 for n in nets},
                    "via_pad_gap_mm": 0.05,
                    "reference": [
                        dict(
                            nets=nets,
                            layer="F.Cu",
                            plane="In1.Cu",
                            net="REF",
                            min_percent=100,
                            margin_mm=0.30,
                            cover_width=True,
                            max_vias=0,
                        )
                    ],
                },
            ),
        )
        save(
            target / "loop.json",
            dict(
                layer="F.Cu",
                loops=[
                    dict(
                        id=family,
                        legs=[
                            dict(net=bus, start=c + ".1", end=hi + ".1"),
                            dict(net=sw, start=hi + ".2", end=lo + ".1"),
                            dict(net="PGND", start=lo + ".2", end=c + ".2"),
                        ],
                    )
                ],
            ),
        )
        for variant in ["base"] + variants(family):
            p = target / variant
            p.mkdir(exist_ok=True)
            (p / "power.kicad_pcb").write_text(build(family, variant))
            save(p / "power.kicad_pro", PRO)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for test boards")
    generate(parser.parse_args().output)
