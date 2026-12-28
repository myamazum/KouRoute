# Copyright (c) 2026 Mitsuhiro Yamazumi
# SPDX-License-Identifier: MIT
"""Measurements of the tracks and vias in a board, including pre-existing copper."""
import math
from collections import defaultdict


def net_stats(board):
    """Include nets with pads or tracks. Group unassigned tracks and vias under the empty key.
    Lengths use Board's polylines for arcs and omit vertical travel.
    """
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


def check_widths(stats, limits):
    """An absent track width (including via-only or zone-only nets) cannot pass."""
    result = {}
    for name, required in sorted(limits.items()):
        actual = stats.get(name, {}).get("min_width_mm")
        passed = actual is not None and math.isfinite(actual) and actual >= required
        result[name] = dict(required_mm=required, actual_mm=actual, passed=passed,
                            reason="ok" if passed else "no traces" if actual is None else "below minimum or invalid")
    return result
