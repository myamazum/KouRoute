"""Octilinear search with whole-segment validation on a single layer."""
import heapq
import math
from functools import lru_cache
from itertools import pairwise

import numpy as np

from .flight_audit import EPS

DIR = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))
COST = tuple(math.hypot(*d) for d in DIR)


def advance(a, d, length):
    return tuple(round(x + y * length, 6) for x, y in zip(a, d))


def direction(a, b):
    dx, dy = (round(y - x, 6) for x, y in zip(a, b))
    if (dx and dy and abs(dx) != abs(dy)) or (dx == dy == 0):
        return None
    return DIR.index(((dx > 0) - (dx < 0), (dy > 0) - (dy < 0)))


def octile(a, b):
    x, y = sorted(abs(r - s) for r, s in zip(a, b))
    return y + (math.sqrt(2) - 1) * x


def turn(i, j):
    return i is None or j is None or (i - j) % 8 in (0, 1, 7)


def compact(path):
    route = []
    for p in path:
        if route and route[-1] == p:
            continue
        if len(route) >= 2 and direction(route[-2], route[-1]) == direction(route[-1], p):
            route.pop()
        route.append(p)
    return route


def bridges(a, b):
    """Exact attachment at both ends, even for pads off the search grid."""
    if a == b:
        return
    if direction(a, b) is not None:
        yield [a, b]
        return
    dx, dy = (y - x for x, y in zip(a, b))
    d = min(abs(dx), abs(dy))
    sign = (math.copysign(1, dx), math.copysign(1, dy))
    yield [a, advance(a, sign, d), b]
    yield [a, advance(b, sign, -d), b]


def joinable(route, incoming, outgoing):
    directions = [direction(*edge) for edge in pairwise(route)]
    return (None not in directions and
            all(turn(i, j) for i, j in pairwise([incoming, *directions, outgoing])))


def _extent(corridor, a, vector, size, pitch):
    """Longest grid-aligned prefix whose entire length has reference copper."""
    lo, hi = 0, math.floor(size / pitch)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if corridor.plane_valid(a, advance(a, vector, pitch * mid)):
            lo = mid
        else:
            hi = mid - 1
    return lo * pitch


def bypass(corridor, a, b, width, pitch, incoming=None, outgoing=None):
    """Retain straight portions on either side of a narrow gap in a plane."""
    h = direction(a, b)
    if h is None or corridor.plane_valid(a, b) or not (corridor.valid(a, a) and corridor.valid(b, b)):
        return None
    size = max(abs(x - y) for x, y in zip(a, b))
    v = DIR[h]
    left = _extent(corridor, a, v, size, pitch)
    right = _extent(corridor, b, DIR[(h + 4) % 8], size, pitch)
    choices = []
    for k in range(1, min(256, math.floor((size + EPS) / pitch)) + 1):
        offset = pitch * k
        if offset + EPS < width:
            continue
        start = max(0.0, left - width - offset)
        finish = max(0.0, right - width - offset)
        if start < width:
            start = 0.0
        if finish < width:
            finish = 0.0
        if start + finish + offset * (1 if h % 2 else 2) > size + EPS:
            continue
        p, q = advance(a, v, start), advance(b, v, -finish)
        for side in (1, -1):
            u = advance(p, DIR[(h+side) % 8], offset)
            w = advance(q, DIR[(h-side) % 8], -offset)
            line = compact([a, p, u, w, q, b])
            if joinable(line, incoming, outgoing):
                choices.append(line)
    if choices:
        edges = [e for line in choices for e in pairwise(line)]
        valid = corridor.valid_many(*zip(*edges))
        start = 0
        for line in choices:
            stop = start + len(line) - 1
            if valid[start:stop].all():
                return line
            start = stop
    return None


def astar(corridor, a, b, pitch, incoming=None, outgoing=None, limit=18000):
    """Bounded A* on (x,y,heading). A turn costs half a grid step.

    Edge tests are batched by tile. Exact two-leg bridges allow off-grid
    terminals. The first feasible terminal connection ends the search.
    """
    if a == b or not (corridor.valid(a, a) and corridor.valid(b, b)):
        return None
    for route in bridges(a, b):
        if joinable(route, incoming, outgoing) and all(corridor.valid(*e) for e in pairwise(route)):
            return route

    tile = 12
    offsets = np.indices((tile, tile)).reshape(2, -1).T
    vectors = np.tile(DIR, (tile * tile, 1))

    @lru_cache(maxsize=128)
    def free(tx, ty):
        xy = np.repeat(offsets + np.array([tx, ty]) * tile, 8, axis=0)
        start = np.round(a + pitch * xy, 6)
        end = np.round(a + pitch * (xy + vectors), 6)
        return corridor.valid_many(start, end).reshape(tile, tile, 8)

    initial = (0, 0, incoming)
    queue = [(octile(a, b), 0, 0, initial)]
    distance, pred = {initial: 0}, {initial: None}
    expanded, serial = 0, 0
    while queue and expanded < limit:
        _, _, cost, state = heapq.heappop(queue)
        if cost > distance[state] + EPS:
            continue
        expanded += 1
        x, y, h = state
        here = advance(a, (x, y), pitch)
        if octile(here, b) < 2.1 * pitch:
            for tail in ([[b]] if here == b else bridges(here, b)):
                if not joinable(tail, h, outgoing) or not all(corridor.valid(*e) for e in pairwise(tail)):
                    continue
                path = []
                cur = pred[state]
                while cur is not None:
                    path.append(advance(a, cur[:2], pitch))
                    cur = pred[cur]
                return compact([*reversed(path), *tail])
        edges = free(x // tile, y // tile)[x % tile, y % tile]
        for i, (dx, dy) in enumerate(DIR):
            if not turn(h, i) or not edges[i]:
                continue
            child = x + dx, y + dy, i
            score = cost + pitch * (COST[i] + (0.5 if h is not None and h != i else 0))
            if score + EPS >= distance.get(child, math.inf):
                continue
            distance[child], pred[child] = score, state
            serial += 1
            lower = octile(advance(a, child[:2], pitch), b)
            heapq.heappush(queue, (score + lower, serial, score, child))
    return None
