"""Checks reading and writing boards in the styles of KiCad 7, 10 and 11, and both kinds of DRC report.  Needs no KiCad."""
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kouroute import clean, drc, swig  # noqa: E402
from kouroute.board import Board, Track  # noqa: E402

BOARD = """(kicad_pcb (version %(version)s) (generator pcbnew)
  (layers (0 "F.Cu" signal "TOP") (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  %(table)s
  (footprint "lib:A" (layer "F.Cu") %(at1)s (property "Reference" "R1")
    (pad "1" smd rect (at -1 0 90) (size 0.6 0.4) (layers "F.Cu" "F.Mask") %(sig_pad)s)
    (pad "2" thru_hole oval (at 1 0 90) (size 1.2 0.8) (drill 0.4) (layers "*.Cu") %(gnd_pad)s))
  (footprint "lib:B" (layer "B.Cu") %(at2)s (property "Reference" "R2")
    (pad "1" smd roundrect (at 2 0 30) (size 1 0.5) (layers "B.Cu") (roundrect_rratio 0.25) %(sig_pad)s))
  (gr_rect (start 0 0) (end 30 20) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
  (gr_circle (center 25 5) (end 26 5) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
  (segment (start 10 11) (end 10 14) (width 0.2) (layer "TOP") %(sig)s %(id)s)
  (via (at 10 14) (size 0.5) (drill 0.25) (layers "F.Cu" "B.Cu") %(sig)s)
  (zone %(gnd_zone)s (layer "B.Cu") (polygon (pts (xy 1 1) (xy 9 1) (xy 9 9))))
)
"""
OLD = dict(version="20221018", table='(net 0 "") (net 1 "SIG[0]") (net 2 "GND")', sig_pad='(net 1 "SIG[0]")', gnd_pad='(net 2 "GND")',
           sig="(net 1)", gnd_zone='(net 2) (net_name "GND")', at1="(at 10 10 90)", at2="(at 20 10 30)", id="(tstamp T1)")
V10 = dict(OLD, version="20260206", table="", sig_pad='(net "SIG[0]")', gnd_pad='(net "GND")', sig='(net "SIG[0]")',
           gnd_zone='(net "GND")', id='(uuid "T1")')
V11 = dict(V10, version="20261217", at1="(transform (translate 10 10) (rotate 90) (scale 1 1))",
           at2="(transform (translate 20 10) (rotate 30) (scale 1 1))")


def near(a, b, tol=1e-6):
    return len(a) == len(b) and all(abs(x - y) < tol for x, y in zip(a, b))


def boards(d):
    for name, style in (("7", OLD), ("10", V10), ("11", V11)):
        path = os.path.join(d, name + ".kicad_pcb")
        with open(path, "w", encoding="utf-8") as f:
            f.write(BOARD % style)
        with open(os.path.join(d, name + ".kicad_pro"), "w", encoding="utf-8") as f:
            json.dump({"board": {"design_settings": {"rules": {"min_copper_edge_clearance": 0.3}}},
                       "net_settings": {"classes": [{"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.5, "via_drill": 0.25},
                                                    {"name": "Power", "clearance": None, "track_width": 0.4, "priority": 0}],
                                        "netclass_patterns": [{"netclass": "Power", "pattern": "G*"}]}}, f)
        yield name, path


def test_board(name, path):
    b = Board(path)
    sig, gnd, back = b.pads
    # KiCad turns counter-clockwise on screen, and y points down: (-1, 0) turned by 90 degrees is (0, 1)
    assert near((sig.x, sig.y), (10, 11)) and near((gnd.x, gnd.y), (10, 9)) and near((back.x, back.y), (20 + 3 ** 0.5, 9)), name
    assert [p.net for p in b.pads] == ["SIG[0]", "GND", "SIG[0]"] and b.nets() == ["GND", "SIG[0]"]
    assert list(sig.polys) == ["F.Cu"] and list(gnd.polys) == ["F.Cu", "B.Cu"] and list(back.polys) == ["B.Cu"]
    xs, ys = zip(*sig.polys["F.Cu"][0])
    assert near((max(xs) - min(xs), max(ys) - min(ys)), (0.4, 0.6)), "a pad turned by 90 degrees"
    assert len(b.outlines) == 1 and len(b.holes) == 1 and b.zones[0].net == "GND"
    assert b.tracks[0].layer == "F.Cu" and b.tracks[0].uid == "T1" and b.tracks[1].via and b.layer("TOP") == "F.Cu"
    assert b.rules.edge == 0.3 and b.rules.sizes("GND") == [0.4, 0.15, 0.5, 0.25] and b.rules.sizes("SIG[0]")[0] == 0.2

    b.tracks = b.tracks[1:] + [Track("GND", [(1, 2), (3, 4)], 0.25, "B.Cu"), Track("SIG[0]", [(10, 14), (12, 14)], 0.2, "B.Cu")]
    b.add_zone("GND", "F.Cu")
    out = path.replace(".kicad_pcb", "_out.kicad_pcb")
    b.save(out)
    c = Board(out)
    assert [t.via for t in c.tracks] == [True, False, False] and c.tracks[1].net == "GND" and near(c.tracks[1].pts[1], (3, 4))
    assert len(c.zones) == 2 and c.zones[1].layers == ["F.Cu"] and c.zones[1].net == "GND" and len(c.pads) == 3
    with open(out, encoding="utf-8") as f:
        text = f.read()
    assert ("(net 2)" in text, "tstamp" in text) == ((True, True) if name == "7" else (False, False)), "new items in the file's own style"
    clean.prune(c, "GND")                           # joined to nothing, so it goes
    assert [t.net for t in c.tracks] == ["SIG[0]", "SIG[0]"]


REPORT = """** Drc report for board.kicad_pcb **
** Found 2 DRC violations **
[clearance]: Clearance violation (netclass 'Default' clearance 0.1270 mm; actual 0.0500 mm)
    Rule: netclass 'Default'; %serror
    @(1.0000 mm, 2.0000 mm): Track [DATA[0]] on F.Cu, length 1.5000 mm
    @(3.0000 mm, 4.0000 mm): Via [/A/B] on F.Cu - B.Cu
[track_dangling]: Track has unconnected end
    Local override; %swarning
    @(5.0000 mm, -6.0000 mm): Track [GND] on B.Cu, length 0.2000 mm

** Found 1 unconnected pads **
[unconnected_items]: Missing connection between items
    Local override; %serror
    @(7.0000 mm, 8.0000 mm): Pad 1 [+3V3] of U1 on F.Cu
    @(9.0000 mm, 8.0000 mm): Pad 2 [+3V3] of C1 on F.Cu

** Found 0 Footprint errors **
** End of Report **
"""


def test_reports():
    empty = """** Drc report for board.kicad_pcb **
** Found 0 DRC violations **
** Found 0 unconnected pads **
** End of Report **
"""
    assert not drc.read(swig.parse(empty))
    for word in ("Severity: ", ""):                 # KiCad 7, KiCad 8 and 9
        text = REPORT % ((word,) * 3)
        rep = swig.parse(text)
        vio = drc.read(json.loads(json.dumps(rep)))
        s = drc.summary(vio)
        assert (s["unconnected"], s["routing_errors"], s["other_errors"], s["warnings"]) == (1, 1, 0, 1), s
        assert drc.spots(vio) == [(7.0, 8.0), (9.0, 8.0)]
        assert [swig.net_of(i["description"]) for v in rep["violations"] for i in v["items"]] == ["DATA[0]", "/A/B", "GND"]
        for bad in (text.split("[unconnected_items]")[0], text.split("** End")[0],
                    text.replace("Found 2 DRC", "Found 1 DRC"), text.replace("Found 1 unconnected", "Found 2 unconnected"),
                    text.replace("[unconnected_items]", "[open]"), text.replace("; " + word + "error", ""),
                    text.replace("7.0000 mm", "missing mm"), text.replace("1.0000 mm", "1e999 mm"),
                    text.replace("2.0000 mm): Track", "2.0000 mm: Track"),
                    "\n".join(line for line in text.splitlines() if "@(" not in line)):
            try:
                swig.parse(bad)
            except SystemExit as e:
                assert "cannot read" in str(e)
            else:
                raise AssertionError(bad)
    assert swig.report_name("/BUS{slash}A{unknown}") == "/BUS/A{unknown}"


def test_check(tmp):
    tool = drc.KiCad.__new__(drc.KiCad)              # no discovery or KiCad installation needed
    report = os.path.join(tmp, "drc.json")

    def sample(**fields):
        entry = {"type": "clearance", "severity": "error", **fields}
        return json.dumps({"violations": [entry, {"excluded": True}, {"severity": "exclusion"}], "unconnected_items": []})

    def check(text, status=0):
        def run(cmd):
            assert not os.path.exists(report)       # a stale report must not count
            if text is not None:
                with open(report, "w") as f:
                    f.write(text)
            return subprocess.CompletedProcess(cmd, status, "", "check failed" if status else "")

        with patch.object(drc, "run", run):
            return tool.check("board.kicad_pcb", report)

    for kind in ("cli", "pcbnew"):
        tool.kind, tool.cmd = kind, [kind]
        assert check(sample()) == [{"type": "clearance", "error": True, "items": []}]
        missing = '{"violations": [], "unconnected_items": [{"type": "unconnected_items", "severity": "error"}]}'
        located = missing.replace('"severity": "error"', '"severity": "error", "items": [{"pos": {"x": 1, "y": 2}}]')
        assert drc.summary(check(located))["unconnected"] == 1
        wrong_type = located.replace('"type": "unconnected_items"', '"type": "open"')
        for text, code in [(missing, 0), (wrong_type, 0), (sample(), 5), (None, 0), ("{", 0), ("[]", 0), (sample(severity=None), 0),
                           (sample(type=[]), 0), (sample(items=[None]), 0), (sample(items=[{"uuid": "missing-pos"}]), 0),
                           (sample(items=[{"pos": {"x": float("inf"), "y": 0}}]), 0),
                           (sample(items=[{"pos": {"x": 10**400, "y": 0}}]), 0), (sample(items=[{"pos": {"x": 0}}]), 0)]:
            try:
                check(text, code)
            except drc.KiCadError as e:
                assert not code or ("exit 5" in str(e) and "check failed" in str(e))
            else:
                raise AssertionError((kind, text, code))


with tempfile.TemporaryDirectory() as tmp:
    for args in boards(tmp):
        test_board(*args)
    test_check(tmp)
test_reports()
print("ok: boards of KiCad 7, 10 and 11, DRC reports")
