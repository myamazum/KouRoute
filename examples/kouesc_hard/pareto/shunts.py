"""KouESC-specific alternative shunt escapes. Dimensions in mm. No placement edits."""

import uuid
from itertools import pairwise
from kouroute.board import Track
from .three import (
    Board,
    bridges,
    phase_net,
    PH,
    verify_board,
    check,
    read,
    write,
    loops,
    board_stats,
)
from .arrays import augment

MIX = ("reference", "area", "balanced", "reference", "balanced", "balanced") + (
    "reference",
    "balanced",
    "balanced",
    "reference",
    "area",
    "balanced",
)
ROUTE_SETS = {"mixed": MIX, "short": ("reference",) * 12, "area": ("area",) * 12}
TARGETS = ("1U", "2V", "3V", "4U", "4V")
# Move only the section of the voltage sense line blocking the second M2-V via.
SENSE = "/Cell_M2/VPH_V"
OLD = [(108.965, 92.435), (108.475, 92.435), (107.635, 93.275)]
NEW = [OLD[0], (108.62, 92.09), (108.18, 92.09), (107.635, 92.635), OLD[-1]]


def detour(board):
    for a, b in pairwise(OLD):
        matches = [
            t
            for t in board.tracks
            if t.layer == "In2.Cu"
            and t.net == SENSE
            and t.size == 0.1
            and list(t.pts) == [a, b]
        ]
        if len(matches) != 1:
            raise ValueError("unexpected sense routing")
        board.tracks.remove(matches[0])


def redesign(b, profile):
    detour(b)
    start = len(b.tracks)

    def add(net, pts, w=0.45, layer=None):
        uid = str(uuid.uuid5(uuid.NAMESPACE_URL, repr((net, pts, w, layer))))
        b.tracks.append(Track(net, pts, w, layer, 0 if layer else 0.2, uid))

    for a, z in pairwise(NEW):
        add(SENSE, [a, z], 0.1, "In2.Cu")

    def branch(p, site, top=None, back=None, w=0.4):
        net = phase_net(p).replace("/PH_", "/SH_")
        add(net, [site])
        for q, layer in [(top, "F.Cu"), (back, "B.Cu")]:
            if q:
                add(net, [site, q], w, layer)

    branch("2V", (108.36, 92.49))
    branch("3V", (92.25, 106.75), (91.94, 106.75), (92.09, 107.08), 0.30)
    if profile == "rail":
        branch("1U", (115.35, 106.10))
        branch("1U", (115.20, 106.60), back=(115.2, 106.10))
        branch("4U", (84.90, 93.80), back=(84.9, 94.00))
        branch("4V", (91.75, 93.85))
        branch("4V", (91.15, 93.70), (91.35, 93.75), (91.15, 93.95))
        branch("4V", (92.25, 94.45), top=(91.90, 94.45))
    elif profile not in ("linked", "fan"):
        raise ValueError(profile)
    return b.tracks[start:]


def generate(src, d, profile, setting, routes, meta):
    d.mkdir(parents=True)
    origin = Board(str(src / "area.kicad_pcb"))
    b = Board(str(src / "area.kicad_pcb"))
    paths = {
        phase_net(p): routes[k][phase_net(p)]
        for p, k in zip(PH, ROUTE_SETS[setting], strict=True)
    }
    additions = augment(b, "rail" if profile == "previous" else profile)
    added = b.tracks[len(origin.tracks) :]
    if profile != "previous":
        detour(origin)
        changes = redesign(b, profile)
        added.extend(changes)
        additions.extend(
            dict(net=t.net, points=t.pts, layer=t.layer, width=t.size, uid=t.uid)
            for t in changes
        )
    bridges(b, routes["area"], True)
    for n, path in paths.items():
        for a, c in pairwise(path):
            b.tracks.append(
                Track(
                    n,
                    [a, c],
                    0.5,
                    "F.Cu",
                    uid=str(uuid.uuid5(uuid.NAMESPACE_URL, repr((n, a, c)))),
                )
            )
    b, summary = check(b, d, "layout")
    write(d / "additions.json", additions)
    if (
        any(summary[k] for k in ("unconnected", "routing_errors", "other_errors"))
        or summary["types"] != read(src / "area.json")["drc"]["types"]
        or any(i.get("excluded") for i in read(d / "layout_drc.json")["violations"])
    ):
        raise ValueError(summary)
    w = verify_board(b, origin, paths, routes["area"], added)
    result = dict(
        profile=profile, setting=setting, drc=summary, trunks=w, stats=board_stats(b)
    )
    for pitch in [0.025, 0.05]:
        data = loops(b, meta, paths, pitch)
        write(d / f"loops{pitch}.json", data)
        result[str(pitch)] = sum(v["area_mm2"] for v in data.values())
    write(d / "verified.json", result)
    return result
