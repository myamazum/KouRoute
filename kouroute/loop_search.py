"""Biobjective path search on a forward grid. Coordinates are integer nm throughout."""

import heapq
from itertools import count, pairwise

NM = 1_000_000


def nm(point):
    return tuple(round(v * NM) for v in point)


def mm(point):
    return tuple(v / NM for v in point)


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def signed_sum(points):
    return sum(cross(a, b) for a, b in pairwise(points))


def area(twice):
    return abs(twice) / (2 * NM**2)


class Incomplete(Exception):
    """A resource limit is distinct from an empty feasible set."""


class Grid:
    """The major axis advances one pitch, the other changes by -1, 0 or +1 pitches."""

    def __init__(self, a, b, pitch, lead, limit):
        self.a, self.b, self.pitch, self.lead = a, b, pitch, lead
        dx, dy = b[0] - a[0], b[1] - a[1]
        self.axis = int(abs(dy) > abs(dx))
        along, across = (dy, dx) if self.axis else (dx, dy)
        if pitch < 10 or lead < 1 or not along or along % pitch or across % pitch:
            raise ValueError(
                "distinct terminals, positive leads and a pitch >= 10 nm dividing both offsets required"
            )
        self.sign = 1 if along > 0 else -1
        self.n, self.target = abs(along) // pitch, across // pitch
        self.band = limit
        if self.n < 2 * lead + abs(self.target):
            raise ValueError("insufficient span for straight pad exits at this pitch")

    def point(self, i, j):
        if self.axis:
            return self.a[0] + j * self.pitch, self.a[1] + self.sign * i * self.pitch
        return self.a[0] + self.sign * i * self.pitch, self.a[1] + j * self.pitch

    def offsets(self, i):
        left = max(0, i - self.lead)
        right = max(0, self.n - self.lead - i)
        lo = max(-left, self.target - right, min(0, self.target) - self.band)
        hi = min(left, self.target + right, max(0, self.target) + self.band)
        return range(lo, hi + 1)

    def graph(self, valid_many, max_states):
        # Only keep reachable prefixes. Test the entire width of each edge.
        if self.n > max_states:
            raise Incomplete("grid exceeds state budget")
        reachable = {0}
        layers = []
        tested = 0
        for i in range(self.n):
            allowed = self.offsets(i + 1)
            slopes = (0,) if i < self.lead or i >= self.n - self.lead else (0, -1, 1)
            edges = [
                (j, k) for j in sorted(reachable) for k in slopes if j + k in allowed
            ]
            tested += len(edges)
            if tested > max_states:
                raise Incomplete("grid exceeds edge budget")
            start = [self.point(i, j) for j, _ in edges]
            end = [self.point(i + 1, j + k) for j, k in edges]
            layer = {}
            reachable = set()
            if edges:
                valid = valid_many([mm(p) for p in start], [mm(p) for p in end])
                for (j, k), a, b, ok in zip(edges, start, end, valid, strict=True):
                    if ok:
                        layer.setdefault(j, []).append((k, cross(a, b)))
                        reachable.add(j + k)
            layers.append(layer)
            if not reachable:
                return []
        return layers


def suffixes(layers, target, max_states):
    """For each (column, offset, incoming slope, diagonal count), bound the signed sum.

    The extrema are sufficient for admissible bounds. Interior values are not
    discarded as paths: the forward search may enumerate them after DRC rejects.
    """
    levels = [None] * (len(layers) + 1)
    levels[-1] = {(target, 0): {0: (0, 0)}}
    states = 1
    for i in reversed(range(len(layers))):
        level = {}
        for j, edges in layers[i].items():
            for prev in (0, -1, 1):
                bounds = {}
                for k, delta in edges:
                    if abs(prev - k) > 1:
                        continue
                    for d, (lo, hi) in levels[i + 1].get((j + k, k), {}).items():
                        key = d + abs(k)
                        small, large = lo + delta, hi + delta
                        if key in bounds:
                            a, b = bounds[key]
                            bounds[key] = min(a, small), max(b, large)
                        else:
                            states += 1
                            if states > max_states:
                                raise Incomplete("suffix state budget exhausted")
                            bounds[key] = small, large
                if bounds:
                    level[j, prev] = bounds
        levels[i] = level
    return levels


def lower(prefix, bounds):
    """Distance of zero to the interval of possible final signed sums."""
    lo, hi = bounds
    return max(0, prefix + lo, -prefix - hi)


def optimize(
    grid,
    valid_many,
    fixed,
    accept,
    stats,
    *,
    max_states=600000,
    max_expansions=200000,
    max_area=None,
):
    """Call accept(points_nm, diagonals, area_mm2) in increasing length, then area.

    fixed is the signed cross sum of the chain returning from grid.b to
    grid.a. Each length class is searched until its first feasible point.
    """
    stats.update(
        expanded=0, completed_paths=0, pruned_classes=0, classes=0, solutions=0
    )
    layers = grid.graph(valid_many, max_states)
    if not layers:
        return
    table = suffixes(layers, grid.target, max_states)
    options = table[0].get((0, 0), {})
    stats["classes"] = len(options)
    stats["suffix_states"] = sum(len(bs) for level in table for bs in level.values())
    serial = count()
    best = None

    def improves(bound):
        value = area(bound)
        return (max_area is None or value <= max_area) and (
            best is None or value < best
        )

    for d in sorted(options):
        bottom = lower(fixed, options[d])
        if not improves(bottom):
            stats["pruned_classes"] += 1
            continue
        # Tie-break by depth. Parent links avoid copying a long path on every push.
        queue = [(bottom, 0, next(serial), 0, 0, d, fixed, (grid.a, None))]
        while queue:
            if stats["expanded"] >= max_expansions:
                raise Incomplete("prefix expansion budget exhausted")
            stats["expanded"] += 1
            bound, neg_i, _, j, prev, left, prefix, link = heapq.heappop(queue)
            i = -neg_i
            if i == grid.n:
                route = []
                while link:
                    p, link = link
                    route.append(p)
                stats["completed_paths"] += 1
                if accept(route[::-1], d, area(bound)):
                    best = area(bound)
                    stats["solutions"] += 1
                    break
                continue
            for k, delta in layers[i][j]:
                remaining = left - abs(k)
                limits = table[i + 1].get((j + k, k), {}).get(remaining)
                if abs(prev - k) > 1 or limits is None:
                    continue
                score = lower(prefix + delta, limits)
                if improves(score):
                    point = grid.point(i + 1, j + k)
                    heapq.heappush(
                        queue,
                        (
                            score,
                            -i - 1,
                            next(serial),
                            j + k,
                            k,
                            remaining,
                            prefix + delta,
                            (point, link),
                        ),
                    )
