"""Measurements of the tracks and vias in a board, including pre-existing copper."""
import math
from collections import defaultdict


def net_stats(board):
    """Centreline lengths in mm, using Board's polylines for arcs. No vertical length."""
    groups = defaultdict(list)
    for pad in board.pads:
        if pad.net:
            groups[pad.net]  # include nets with pads but no tracks
    for t in board.tracks:
        groups[t.net].append(t)
    result = {}
    for name, items in sorted(groups.items()):
        traces = [t for t in items if not t.via]
        length = math.fsum(math.dist(a, b) for t in traces for a, b in zip(t.pts, t.pts[1:]))
        result[name] = dict(tracks=len(traces), vias=len(items) - len(traces),
                            length_mm=length, min_width_mm=min((t.size for t in traces), default=None))
    return result
