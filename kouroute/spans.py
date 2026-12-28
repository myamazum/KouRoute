"""Find straight, same-width chains whose endpoints can safely be kept fixed."""
import math
from collections import defaultdict

import shapely as s

from . import scope
from .sexpr import Node

EPS = 1e-9
_FIELDS = {"start", "end", "width", "layer", "net", "locked", "uuid", "tstamp"}


def _plain(t):
    """Do not replace arcs, degenerate segments or special per-track attributes."""
    if t.via or len(t.pts) != 2 or t.pts[0] == t.pts[1] or t.size <= 0:
        return False
    return t.node is None or (t.node[0] == "segment" and all(
        v == "locked" or (isinstance(v, Node) and v and v[0] in _FIELDS) for v in t.node[1:]))


def _sections(edges, pinned, layer):
    """Stop a chain whenever its joint cannot be eliminated."""
    ends = defaultdict(list)
    for key, t in edges.items():
        for xy in t.pts:
            ends[xy].append(key)
    stops = {xy for xy, incident in ends.items()
             if xy in pinned or len(incident) != 2 or edges[incident[0]].size != edges[incident[1]].size}
    used = set()
    for start in sorted(stops):
        for uid in sorted(ends[start]):
            if uid in used:
                continue
            here, points, uids = start, [start], []
            while True:
                used.add(uid)
                uids.append(uid)
                a, b = edges[uid].pts
                here = b if a == here else a
                points.append(here)
                if here in stops:
                    break
                left, right = ends[here]
                uid = right if left == uid else left
            # A ring without two distinct attachment points is not a replacement span.
            if here != start:
                yield {"points": points, "uids": uids, "width": edges[uid].size, "layer": layer}


def _envelope(track):
    """Allow for the sagitta of the equal-angle chords used by geometry.arc."""
    r = track.size / 2
    if len(track.pts) > 2:
        a, b, c = track.pts[:3]
        # The midpoint deviation over two chords bounds that over one chord.
        r += math.dist(b, ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2))
    return r


def _layer(tracks, pads, layer, allowed):
    objects, radii, owners = [], [], []
    edges, pinned = {}, set()
    for t in tracks:
        if t.via:
            geom = s.Point(t.pts[0])
        elif t.layer == layer:
            geom = s.LineString(t.pts)
            if t.uid in allowed and _plain(t):
                edges[t.uid] = t
        else:
            continue
        objects.append(geom)
        radii.append(_envelope(t))
        owners.append(t)
    if not edges:
        return
    for pad in pads:
        for poly in pad.polys.get(layer, ()):
            objects.append(s.Polygon(poly))
            radii.append(0)
            owners.append(None)

    tree = s.STRtree(objects)
    largest = max(radii)
    blocked = set()
    for uid, t in edges.items():
        line = s.LineString(t.pts)
        radius = t.size / 2
        for i in tree.query(line, predicate="dwithin", distance=radius + largest + EPS):
            other = owners[i]
            if t is other:
                continue
            shape, reach = objects[i], radius + radii[i] + EPS
            if line.distance(shape) > reach:
                continue
            if other is not None and other.via and line.contains(shape):
                blocked.add(uid)
                continue
            if other is not None and not other.via:
                # DE-9IM entries 0,1 test this line's interior against the
                # other trace's interior and boundary. Reject even a T junction
                # very close to this line's endpoint.
                if not line.relate(shape).startswith("FF"):
                    blocked.add(uid)
                    continue
                common = set(t.pts).intersection((other.pts[0], other.pts[-1]))
                if common:
                    if other.uid not in edges:
                        pinned.update(common)
                    continue
            # An end disc still contacts this pad, via or trace after replacement.
            # An interior-only connection has no such guarantee. Keep the entire
            # segment in that case, including the trunk of an unsplit T junction.
            hits = {p for p in t.pts if s.Point(p).distance(shape) <= reach}
            if len(hits) != 1:
                blocked.add(uid)
                continue
            pinned.update(hits)
            # Preserve the opposite trunk when the two endpoint discs
            # alone cannot maintain this off-centre contact.
            if (other is not None and other.uid in edges and
                    not any(math.dist(p, q) <= reach for p in hits for q in other.pts)):
                blocked.add(other.uid)
    for uid in blocked:
        pinned.update(edges.pop(uid).pts)
    yield from _sections(edges, pinned, layer)


def chains(board, net, removable):
    """Return maximal open chains. Each uid joins two consecutive points.

    The caller supplies original unlocked IDs from scope.eligibility. KiCad's
    normalized working board has temporary locks on *all* tracks. A subset of
    a chain may be replaced if its endpoints, layer and width are preserved.
    """
    if (not net or any(z.net == net and not z.rule for z in board.zones)
            or any(n == net and polys for _, n, polys in board.drawings)):
        return []
    tracks = [t for t in board.tracks if t.net == net]
    if len({t.uid for t in tracks}) != len(tracks):
        raise ValueError("duplicate copper identity")
    pads = [pad for pad in board.pads if not pad.npth and pad.net == net]
    allowed = set(removable) - scope.grouped(board)
    return [span for layer in board.copper for span in _layer(tracks, pads, layer, allowed)]
