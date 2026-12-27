"""Check per-net measurements without running a router or KiCad."""
import math
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kouroute.board import Track
from kouroute.geometry import arc
from kouroute.stats import net_stats

board = SimpleNamespace(pads=[SimpleNamespace(net=n) for n in ("A", "B", "")], tracks=[])
assert net_stats(board)["A"]["min_width_mm"] is None
board.tracks = [Track("A", [(0, 0), (3, 4)], 0.25, "F.Cu"),
                Track("A", [(3, 4)], 0.6, drill=0.3),
                Track("A", [(3, 4), (4, 4)], 0.18, "B.Cu"),
                Track("V", [(1, 1)], 0.6, drill=0.3),
                Track("SIG[0]", arc((1, 0), (0, 1), (-1, 0)), 0.15, "F.Cu")]
stats = net_stats(board)
assert list(stats) == ["A", "B", "SIG[0]", "V"]
assert stats["A"] == dict(tracks=2, vias=1, length_mm=6, min_width_mm=0.18)
assert stats["B"] == dict(tracks=0, vias=0, length_mm=0, min_width_mm=None)
assert stats["V"] == dict(tracks=0, vias=1, length_mm=0, min_width_mm=None)
assert stats["SIG[0]"]["tracks"] == 1 and math.isclose(stats["SIG[0]"]["length_mm"], math.pi, abs_tol=0.001)
board.tracks.reverse()
assert net_stats(board) == stats
print("ok: per-net lengths, widths, track and via counts")
