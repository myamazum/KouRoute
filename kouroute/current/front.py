"""Exact additive three-objective Pareto search over finite option sets."""

from typing import NamedTuple
from bisect import bisect_left


class Point(NamedTuple):
    length_nm: int
    area_um2: int
    loss_nW: int
    choices: tuple


def frontier(points):
    """Sort by length. A prefix minimum over areas detects weak dominance.

    Keep one deterministic witness for ties. All objectives are minimized.
    """
    rows = sorted(points)
    areas = sorted({p.area_um2 for p in rows})
    best = [float("inf")] * (len(areas) + 1)
    out = []
    for p in rows:
        pos = bisect_left(areas, p.area_um2) + 1
        j = pos
        while j and best[j] > p.loss_nW:
            j -= j & -j
        if j:
            continue
        out.append(p)
        while pos < len(best):
            best[pos] = min(best[pos], p.loss_nW)
            pos += pos & -pos
    return out


def product_front(fixed, groups):
    """Options must be independent within a profile. Shared plane losses go in fixed."""
    front = [fixed]
    for options in groups:
        if not options:
            raise ValueError("empty route choice")
        front = frontier(
            Point(
                x.length_nm + y.length_nm,
                x.area_um2 + y.area_um2,
                x.loss_nW + y.loss_nW,
                x.choices + y.choices,
            )
            for x in front
            for y in options
        )
    return front
