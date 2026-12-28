"""Check per-net measurements, optionally against a routed board and its result file."""
import json
import math
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kouroute.board import Board
from kouroute.stats import net_stats, check_widths
from kouroute import config, cli


BOARD = """(kicad_pcb (version %(version)s) (generator pcbnew)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  %(table)s
  (gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts"))
  (footprint "lib:A" (layer "F.Cu") (at 3 4)
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") %(pad)s)
    (pad "2" smd rect (at 2 0) (size 1 1) (layers "F.Cu")))
  (segment (start 3 4) (end 6 8) (width 0.25) (layer "F.Cu") %(a)s)
  (via (at 6 8) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") %(a)s)
  (segment (start 6 8) (end 7 8) (width 0.18) (layer "B.Cu") %(a)s)
  (arc (start 11 4) (mid 10 5) (end 9 4) (width 0.15) (layer "F.Cu") %(sig)s)
  (via (at 12 8) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") %(v)s)
  (via (at 13 8) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") %(none)s)
  (segment (start 13 8) (end 15 8) (width 0.2) (layer "B.Cu") %(none)s))
"""
NUMBERED = dict(version="20221018", table='(net 0 "") (net 1 "A") (net 2 "B") (net 3 "SIG[0]") (net 4 "V") (net 5 "unused")',
                pad='(net 2 "B")', a="(net 1)", sig="(net 3)", v="(net 4)", none="(net 0)")
NAMED = dict(version="20260206", table="", pad='(net "B")', a='(net "A")', sig='(net "SIG[0]")', v='(net "V")', none="")


def test_stats():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "stats.kicad_pcb")
        for style in (NUMBERED, NAMED):
            with open(path, "w") as f:
                f.write(BOARD % style)
            board = Board(path)
            stats = net_stats(board)
            assert list(stats) == ["", "A", "B", "SIG[0]", "V"]
            assert stats[""] == dict(tracks=1, vias=1, length_mm=2, min_width_mm=0.2)
            assert stats["A"] == dict(tracks=2, vias=1, length_mm=6, min_width_mm=0.18)
            assert stats["B"] == dict(tracks=0, vias=0, length_mm=0, min_width_mm=None)
            assert stats["V"] == dict(tracks=0, vias=1, length_mm=0, min_width_mm=None)
            assert stats["SIG[0]"]["tracks"] == 1 and math.isclose(stats["SIG[0]"]["length_mm"], math.pi, abs_tol=0.001)
            checks = check_widths(stats, {"A": .18, "SIG[0]": .16, "B": .1, "V": .1, "zone": .1})
            assert checks["A"]["passed"] and not checks["SIG[0]"]["passed"]
            assert all(checks[n]["reason"] == "no traces" for n in ("B", "V", "zone"))
            assert check_widths(stats, {"/other/A": .1})["/other/A"]["actual_mm"] is None
            for value in (True, 0, -1, "0.2", float("inf"), float("nan"), 10**400):
                cfg_path = os.path.join(tmp, "cfg.json")
                with open(cfg_path, "w") as f:
                    json.dump({"min_widths_mm": {"A": value}}, f)
                try:
                    config.load(cfg_path)
                except config.ConfigError:
                    pass
                else:
                    raise AssertionError(value)
            with open(cfg_path, "w") as f:
                f.write('{"min_widths_mm":{"A":0.2,"A":0.3}}')
            try:
                config.load(cfg_path)
            except config.ConfigError:
                pass
            else:
                raise AssertionError("duplicate width limit")
            with open(cfg_path, "w") as f:
                json.dump({"min_widths_mm": {"unknown": 0.2}}, f)
            with patch.object(cli, "binary", side_effect=AssertionError("should fail before routing")):
                try:
                    cli.main(["route", path, "-c", cfg_path])
                except SystemExit as exc:
                    assert "unknown net" in str(exc)
                else:
                    raise AssertionError("unknown net")
            board.tracks.reverse()
            assert net_stats(board) == stats
            board.tracks.clear()
            assert net_stats(board) == {"B": stats["B"]}  # an unassigned pad alone creates no entry
    print("ok: per-net lengths, widths, track and via counts")


def check_result(path):
    board = Board(path)
    with open(os.path.splitext(path)[0] + "_result.json") as f:
        result = json.load(f)
    stats = result["net_stats"]
    assert stats == net_stats(board)
    for key, via in (("tracks", False), ("vias", True)):
        assert sum(row[key] for row in stats.values()) == result[key] == sum(t.via == via for t in board.tracks)
    print("ok: net_stats and totals match", os.path.basename(path))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        test_stats()
    else:
        check_result(sys.argv[1])
