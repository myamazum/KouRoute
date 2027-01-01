"""Best-first branch and bound for several forward grids and oriented loops."""

import heapq
from itertools import count
from typing import NamedTuple

from .loop_search import Incomplete, area, lower, suffixes


class Prefix(NamedTuple):
    i: int
    j: int
    slope: int
    diagonals: int  # total for this grid, -1 until its class is chosen
    left: int
    signed: int
    link: tuple


def points(link):
    result = []
    while link:
        point, link = link
        result.append(point)
    return result[::-1]


def optimize_joint(
    grids,
    valid,
    fixed,
    signs,
    caps,
    accept,
    stats,
    *,
    max_states=600000,
    max_expansions=200000,
    first_feasible=False,
):
    """signs[l][k] is +1, -1 or 0 for grid k in oriented contour l.

    No local dominance filtering. A leaf can prune other prefixes only after
    accept verifies the entire layout, including any custom KiCad rules.
    With first_feasible, return after the shortest accepted solution under
    the caps. The queue is ordered by a lower bound on total diagonal count.
    This mode does not enumerate the rest of the Pareto front.
    """
    if not grids or len({g.pitch for g in grids}) != 1:
        raise ValueError("joint grids must have a common pitch")
    if not (
        len(fixed) == len(signs) == len(caps) > 0
        and all(len(row) == len(grids) and set(row) <= {-1, 0, 1} for row in signs)
    ):
        raise ValueError("invalid loop incidence matrix")
    stats.update(
        expanded=0, leaves=0, pruned=0, solutions=0, suffix_states=0, peak_queue=0
    )
    graphs, tables, initial = [], [], []
    for g, free in zip(grids, valid, strict=True):
        graph = g.graph(free, max_states)
        if not graph:
            return
        table = suffixes(graph, g.target, max_states - stats["suffix_states"])
        options = table[0].get((0, 0))
        if not options:
            return
        stats["suffix_states"] += sum(len(d) for level in table for d in level.values())
        graphs.append(graph)
        tables.append(table)
        initial.append(
            (
                min(options),
                min(lo for lo, hi in options.values()),
                max(hi for lo, hi in options.values()),
            )
        )

    def bound(state):
        # Include all lengths for unassigned grids. Their shortest lengths
        # and smallest areas need not be attainable simultaneously.
        d = 0
        intervals = []
        for k, p in enumerate(state):
            if p.diagonals < 0:
                length, lo, hi = initial[k]
            else:
                length = p.diagonals
                lo, hi = tables[k][p.i][p.j, p.slope][p.left]
            d += length
            intervals.append((p.signed + lo, p.signed + hi))
        scores = []
        for base, row in zip(fixed, signs):
            low = high = 0
            for sign, (lo, hi) in zip(row, intervals):
                if sign == 1:
                    low += lo
                    high += hi
                elif sign == -1:
                    low -= hi
                    high -= lo
            scores.append(area(lower(base, (low, high))))
        return (d, *scores)

    checked = []

    def covered(key):
        # Equality is safe here: keep one checked board per objective vector.
        return any(all(x <= y for x, y in zip(v, key)) for v in checked)

    queue = []
    serial = count()

    def push(state, depth):
        key = bound(state)
        if covered(key) or any(c is not None and x > c for c, x in zip(caps, key[1:])):
            stats["pruned"] += 1
            return
        if len(queue) >= max_states:
            raise Incomplete("joint queue budget exhausted")
        heapq.heappush(queue, (key, -depth, next(serial), state))
        stats["peak_queue"] = max(stats["peak_queue"], len(queue))

    push(tuple(Prefix(0, 0, 0, -1, 0, 0, (g.a, None)) for g in grids), 0)
    while queue:
        key, neg_depth, _, state = heapq.heappop(queue)
        if covered(key):
            stats["pruned"] += 1
            continue
        if stats["expanded"] >= max_expansions:
            raise Incomplete("joint prefix expansion budget exhausted")
        stats["expanded"] += 1
        # First refine the diagonal counts. Then extend one prefix at a time.
        k = next((i for i, p in enumerate(state) if p.diagonals < 0), None)
        if k is None:
            k = next((i for i, p in enumerate(state) if p.i < grids[i].n), None)
        if k is None:
            stats["leaves"] += 1
            if accept([points(p.link) for p in state], key[0], key[1:]):
                checked.append(key)
                stats["solutions"] += 1
                if first_feasible:
                    return
            continue
        p = state[k]
        if p.diagonals < 0:
            for d in sorted(tables[k][0][0, 0]):
                child = p._replace(diagonals=d, left=d)
                push(state[:k] + (child,) + state[k + 1 :], 1 - neg_depth)
            continue
        for slope, delta in graphs[k][p.i][p.j]:
            j = p.j + slope
            left = p.left - abs(slope)
            if abs(p.slope - slope) > 1 or left not in tables[k][p.i + 1].get(
                (j, slope), {}
            ):
                continue
            link = (grids[k].point(p.i + 1, j), p.link)
            child = Prefix(p.i + 1, j, slope, p.diagonals, left, p.signed + delta, link)
            push(state[:k] + (child,) + state[k + 1 :], 1 - neg_depth)
