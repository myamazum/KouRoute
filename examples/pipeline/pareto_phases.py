"""Three reduced ESC half bridges on two shared, fixed DC rails (KiCad 10)."""

import argparse
from pathlib import Path

if __package__:
    from .pareto_demo import HEADER, PRO, footprint, save, uid, zone
else:
    from pareto_demo import HEADER, PRO, footprint, save, uid, zone


def generate(root, *, control=False):
    base = root / "base"
    base.mkdir(parents=True)
    # Reuse the four-layer stack and file revision of the single-leg fixture.
    board = [
        HEADER,
        footprint("C1", 101.5, 78, [(0, "VBUS"), (11, "PGND")]),
        footprint("TP1", 95, 76, [(0, "REF")]),
        f'(gr_rect (start 92 73) (end 112 95) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts") {uid("outline")})',
        zone("REF", "In1.Cu", 93, 74, 111, 94),
    ]
    loops = []
    phases = []
    for index, (phase, x, span) in enumerate(
        [("U", 100, 7), ("V", 103, 5), ("W", 106, 5)]
    ):
        hi, lo = f"Q{2 * index + 1}", f"Q{2 * index + 2}"
        net = "PH_" + phase
        phases.append(net)
        board.extend(
            [
                footprint(hi, x, 78, [(0, "VBUS"), (2, net)]),
                footprint(lo, x, 80 + span, [(0, net), (9 - span, "PGND")]),
            ]
        )
        loops.append(
            dict(
                id=phase,
                legs=[
                    dict(net="VBUS", start="C1.1", end=hi + ".1"),
                    dict(net=net, start=hi + ".2", end=lo + ".1"),
                    dict(net="PGND", start=lo + ".2", end="C1.2"),
                ],
            )
        )
    for net, y in [("VBUS", 78), ("PGND", 89)]:
        for a, b in [
            ((101.5, y), (100, y)),
            ((101.5, y), (103, y)),
            ((103, y), (106, y)),
        ]:
            board.append(
                f'(segment (locked yes) (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.6) (layer "F.Cu") (net "{net}") {uid(str((a, b, net)))})'
            )
    (base / "power.kicad_pcb").write_text("\n".join(board + [")", ""]))
    save(base / "power.kicad_pro", PRO)
    clearance = 0.3 if control else 0.5
    (base / "power.kicad_dru").write_text(f"""(version 1)
(rule "Phase clearance"
 (condition "A.NetName == 'PH_*' && B.NetName == 'PH_*'")
 (constraint clearance (min {clearance}mm)))
""")
    save(root / "loop.json", dict(layer="F.Cu", loops=loops))
    nets = ["VBUS", "PGND", *phases]
    save(
        root / "plan.json",
        dict(
            auto=phases + ["REF"],
            manual=nets[:2],
            power=phases,
            planes={},
            grid_mm=0.05,
            via_cost=250,
            smooth=True,
            audit=dict(
                widths_mm={n: 0.60 for n in nets},
                via_pad_gap_mm=0.05,
                reference=[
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
            ),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
