"""Select replaceable intervals without ever widening a trial to a whole net."""
from collections import Counter
from itertools import pairwise

import shapely as s

from . import path_search as search
from . import plan, scope, spans
from .board import Track
from .corridor import Corridor
from .flight_audit import EPS


def _heading(board, net, layer, point, removed, incoming):
    # A single continuation defines a direction even when it is locked.
    directions = []
    for t in board.tracks:
        if t.net == net and t.uid not in removed and t.layer == layer and point in (t.pts[0], t.pts[-1]):
            other = t.pts[1] if point == t.pts[0] else t.pts[-2]
            directions.append(search.direction(other, point) if incoming else search.direction(point, other))
    return directions[0] if len(directions) == 1 else None


def _connected_only_at_ends(board, net, layer, removed, route):
    """Reject a crossing of the retained centreline on the same signal."""
    line = s.LineString(route)
    if not line.is_simple:
        return False
    ends = s.MultiPoint([route[0], route[-1]])
    for t in board.tracks:
        if t.net != net or t.uid in removed or (not t.via and layer != t.layer):
            continue
        other = s.Point(t.pts[0]) if t.via else s.LineString(t.pts)
        if not line.intersection(other).difference(ends).is_empty:
            return False
    return True


def _attempt(board, net, chain, left, right, corridor, pitch, repair):
    old = chain["points"][left:right + 1]
    removed = chain["uids"][left:right]
    a, b = old[0], old[-1]
    layer, width = chain["layer"], chain["width"]
    original = s.LineString(old)
    if not repair and original.length <= search.octile(a, b) + EPS:
        return None
    start = _heading(board, net, layer, a, removed, True)
    end = _heading(board, net, layer, b, removed, False)
    # A local offset keeps both the original lead-in and lead-out when possible.
    path = None
    if repair and len(removed) == 1:
        path = search.bypass(corridor, a, b, width, pitch, start, end)
    method = "offset"
    step = pitch
    if path is None:
        # First seek a feasible coarse route on long spans. Fall back to the
        # requested pitch. Always test the actual segments, even on the coarse grid.
        for factor in ([4, 1] if repair and original.length >= 8 and pitch <= 0.1 else [1]):
            step = round(pitch * factor, 6)
            path = search.astar(corridor, a, b, step, start, end, limit=30000 if repair else 0)
            method = "bridge" if path and len(path) <= 3 else "astar"
            if path:
                break
    if not path or not _connected_only_at_ends(board, net, layer, removed, path):
        return None
    # Recheck after merging collinear grid edges, at the file's coordinate precision.
    if not all(corridor.valid(*e) for e in pairwise(path)):
        return None
    new = s.LineString(path)
    if original.equals(new) or (not repair and new.length + EPS >= original.length):
        return None
    return {"net": net, "layer": layer, "width_mm": width, "removed": removed, "before": old,
            "after": path, "old_mm": original.length, "new_mm": new.length, "method": method,
            "pitch_mm": step, "reference": corridor.plane is not None}


def _windows(first, last, length):
    """Expand the affected span by adding adjacent segments, one at a time."""
    for count in range(last - first + 1, min(length, last - first + 7) + 1):
        for start in range(max(0, last + 1 - count), min(first, length - count) + 1):
            yield start, start + count


def propose(board, net, removable, cfg, guard):
    pitch = cfg["grid_mm"]
    if not 1e-6 <= pitch <= 10 or abs(round(pitch, 6) - pitch) > EPS:
        raise ValueError("partial search needs a 0.000001 to 10 mm grid with at most six decimals")
    corridors, targets, easy = {}, [], []
    for chain in spans.chains(board, net, removable):
        key = chain["layer"], chain["width"]
        if key not in corridors:
            corridors[key] = Corridor(board, net, *key, cfg["audit"], guard)
        c = corridors[key]
        bad = [i for i, edge in enumerate(pairwise(chain["points"])) if not c.valid(*edge)]
        if bad:
            targets.append((chain, c, bad))
        else:
            easy.append((chain, c))
    if targets:
        patches = []
        for chain, c, bad in targets:
            for lft, right in _windows(bad[0], bad[-1], len(chain["uids"])):
                patch = _attempt(board, net, chain, lft, right, c, pitch, True)
                if patch:
                    patches.append(patch)
                    break
            else:
                return []
        return patches

    # For a compliant signal, seek a strictly shorter connection. Prefer
    # fewer opened segments and preserve the other turns of a long trace.
    for count in range(2, 9):
        options = []
        for chain, c in easy:
            for start in range(len(chain["uids"]) - count + 1):
                patch = _attempt(board, net, chain, start, start + count, c, pitch, False)
                if patch:
                    options.append(patch)
        if options:
            return [min(options, key=lambda p: p["new_mm"] - p["old_mm"])]
    return []


def additions(patches):
    return [Track(p["net"], [a, b], p["width_mm"], p["layer"])
            for p in patches for a, b in pairwise(p["after"])]


def verify(base, candidate, patches):
    """Require identical retained objects and the same attachment pairs.

    Walk the replacement chains independently of the search. Do not accept an
    extra floating cycle, a branch or a shortcut to some other fixed endpoint.
    """
    removed = {uid for p in patches for uid in p["removed"]}
    fixed = {t.uid: t for t in base.tracks if t.uid not in removed}
    seen = scope.indexed(candidate)
    if any(uid not in seen or plan._signature(t) != plan._signature(seen[uid])
           or not seen[uid].node.flag("locked") for uid, t in fixed.items()):
        return ["retained segment identity, geometry or lock changed"]
    expected = Counter()
    graph = {}
    terminals = set()
    for p in patches:
        key = p["net"], p["layer"], p["width_mm"]
        pair = tuple(sorted((p["before"][0], p["before"][-1])))
        terminals.update((key, point) for point in pair)
        expected[key, pair] += 1
    for uid, t in seen.items():
        if uid in fixed:
            continue
        if not spans._plain(t):
            return ["only ordinary straight segments can replace a partial route"]
        key = t.net, t.layer, t.size
        for a, b in (t.pts, reversed(t.pts)):
            graph.setdefault((key, a), []).append((uid, b))
    if any(len(ns) != 2 for v, ns in graph.items() if v not in terminals):
        return ["a partial route has unexpected branches or endpoints"]
    visited, observed = set(), Counter()
    for key, pt in sorted(terminals):
        for uid, b in graph.get((key, pt), []):
            if uid in visited:
                continue
            trace = [pt, b]
            visited.add(uid)
            while (key, b) not in terminals:
                options = [e for e in graph[key, b] if e[0] not in visited]
                if len(options) != 1:
                    return ["ambiguous partial route"]
                uid, b = options[0]
                visited.add(uid)
                trace.append(b)
            if not _connected_only_at_ends(base, key[0], key[1], removed, trace):
                return ["replacement crosses itself or retained copper of the same net"]
            observed[key, tuple(sorted((pt, b)))] += 1
    if expected != observed or len(visited) != len(seen) - len(fixed):
        return ["partial route changed attachment points, width, layer or topology"]
    return []
