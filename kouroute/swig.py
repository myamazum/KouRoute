"""KiCad 7 to 9 only: refill zones and run the DRC through the pcbnew module, and write the report as JSON in the form
that kicad-cli of KiCad 10 uses.  Runs as a program of its own, because it may need KiCad's own Python.

usage: python swig.py BOARD REPORT.json [--save-board]
"""
import collections
import json
import math
import os
import re
import sys

# KiCad 7: "; Severity: error", later versions: "; error"
SEVERITY = re.compile(r";\s*(?:Severity:\s*)?(error|warning|exclusion)\b")
ESCAPES = {"slash": "/", "backslash": "\\", "lt": "<", "gt": ">", "colon": ":", "dblquote": '"', "quote": "'",
           "bar": "|", "comma": ",", "dollar": "$", "space": " ", "tab": "\t", "return": "\n", "brace": "{"}
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
ITEM = re.compile(r"@\((" + NUMBER + r") mm, (" + NUMBER + r") mm\): (\S.*)")


def parse(text):
    """KiCad's text report -> {"violations": [...], "unconnected_items": [...]}"""
    bad = "cannot read KiCad's DRC report"
    if "** Drc report" not in text or not text.rstrip().endswith("** End of Report **"):
        sys.exit(bad + ": incomplete or unsupported report")
    out = {"violations": [], "unconnected_items": []}
    remaining, section = {}, None
    for blk in re.split(r"\n(?=\[|\*\* )", text):
        if blk.startswith("** "):
            header = re.match(r"\*\* Found (\d+) (.+?) \*\*", blk)
            section = header.group(2) if header else None
            if header:
                if section in remaining:
                    sys.exit(bad + ": duplicate section " + section)
                remaining[section] = int(header.group(1))
        elif blk.startswith("["):
            rule = re.match(r"\[([^\]\n]+)\]:", blk)
            severity = SEVERITY.search(blk.partition("\n")[2])
            if not rule or not severity or section is None:
                sys.exit(bad + ": invalid violation")
            if (section == "unconnected pads") != (rule.group(1) == "unconnected_items"):
                sys.exit(bad + ": inconsistent unconnected item")
            remaining[section] -= 1
            items = []
            for line in blk.splitlines()[1:]:
                line = line.strip()
                if not line.startswith("@"):
                    continue
                item = ITEM.fullmatch(line)
                if item is None:
                    sys.exit(bad + ": invalid item position")
                x, y = map(float, item.groups()[:2])
                if not math.isfinite(x) or not math.isfinite(y):
                    sys.exit(bad + ": invalid item position")
                items.append({"uuid": "", "description": item.group(3), "pos": {"x": x, "y": y}})
            if rule.group(1) == "unconnected_items" and not items:
                sys.exit(bad + ": missing unconnected item positions")
            v = {"type": rule.group(1), "severity": severity.group(1), "items": items}
            out["unconnected_items" if v["type"] == "unconnected_items" else "violations"].append(v)
    if not {"DRC violations", "unconnected pads"} <= remaining.keys() or any(remaining.values()):
        sys.exit(bad + ": missing section or inconsistent counts")
    return out


def net_of(desc):
    """"Track [NET] on F.Cu, length ..." -> NET.  The name itself may hold brackets, as in DATA[0]."""
    m = re.search(r"\[(.*)\] (?:on|of)\b", desc)
    return m.group(1) if m else ""


def report_name(net):
    """KiCad stores some characters as {name}; the report shows them as they are."""
    return re.sub(r"\{(\w+)\}", lambda m: ESCAPES.get(m.group(1), m.group(0)), net)


def main(path, report, save=False):
    import pcbnew
    board = pcbnew.LoadBoard(path)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    units = pcbnew.EDA_UNITS_MM if hasattr(pcbnew, "EDA_UNITS_MM") else pcbnew.EDA_UNITS_MILLIMETRES
    if not pcbnew.WriteDRCReport(board, report + ".txt", units, True):
        sys.exit("KiCad could not run its design rule check")
    with open(report + ".txt", encoding="utf-8", errors="replace") as f:
        res = parse(f.read())
    os.remove(report + ".txt")
    by_net = collections.defaultdict(list)          # the text report has no identifiers: find the items again by place
    for t in board.GetTracks():
        by_net[report_name(t.GetNetname())].append([t, t.GetClass() == "PCB_VIA", False])
    for v in res["violations"]:
        for i in v["items"]:
            kind = i["description"].split()[0]
            if kind not in ("Track", "Via", "Arc"):
                continue
            pt = pcbnew.VECTOR2I(pcbnew.FromMM(i["pos"]["x"]), pcbnew.FromMM(i["pos"]["y"]))
            for r in by_net.get(net_of(i["description"]), []):
                t = r[0]
                if not r[2] and r[1] == (kind == "Via") and (
                        t.GetPosition() == pt or (not r[1] and (t.GetEnd() == pt or t.HitTest(pt, pcbnew.FromMM(0.01))))):
                    i["uuid"], r[2] = t.m_Uuid.AsString(), True
                    break
    if save:
        pcbnew.SaveBoard(path, board)
    with open(report, "w", encoding="utf-8") as f:
        json.dump(res, f)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--save-board" in sys.argv[3:])
