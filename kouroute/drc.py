"""KiCad's design rule check.

KiCad 10 and later: `kicad-cli pcb drc` refills the zones, checks the board and writes a JSON report.
KiCad 7 to 9: kicad-cli cannot refill zones yet, so swig.py does the same through the pcbnew module of those versions.
Both give a list of {"type", "error", "items": [{"uuid", "x", "y"}]}.
"""
import json
import os
import re
import shutil
import subprocess
import sys

ROUTING = {"clearance", "shorting_items", "tracks_crossing", "hole_to_hole", "hole_clearance", "solder_mask_bridge",
           "items_not_allowed", "copper_edge_clearance", "track_width", "annular_width", "via_diameter",
           "drill_out_of_range", "via_hole_larger_than_pad"}
CLI = ["/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"]
PYTHON = ["/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3", "/usr/bin/python3"]


class KiCadError(Exception):
    pass


def run(cmd):
    env = dict(os.environ, LC_ALL="C.UTF-8")
    return subprocess.run([str(x) for x in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, encoding="utf-8", errors="replace")


class KiCad:
    """The KiCad on this computer.  KICAD_CLI and KICAD_PYTHON name a different one."""

    def __init__(self):
        self.cmd, self.kind, seen = None, None, []
        for exe in self._candidates():
            try:
                version, text = run([exe, "version"]), run([exe, "pcb", "drc", "--help"])
            except OSError:
                continue
            name = version.stdout.strip().splitlines()[-1] if version.stdout.strip() else "?"
            if "--refill-zones" in text.stdout + text.stderr:
                self.cmd, self.kind, self.version = [exe], "cli", name
                return
            seen.append("%s (KiCad %s, too old for this)" % (exe, name))
        for exe in [os.environ["KICAD_PYTHON"]] if os.environ.get("KICAD_PYTHON") else [sys.executable] + PYTHON:
            try:
                p = run([exe, "-c", "import pcbnew; print('VERSION', pcbnew.Version())"])
            except OSError:
                continue
            m = re.search(r"^VERSION (.*)", p.stdout, re.M)
            if p.returncode == 0 and m:
                self.cmd, self.kind, self.version = [exe, os.path.join(os.path.dirname(os.path.abspath(__file__)), "swig.py")], "pcbnew", m.group(1)
                return
        raise KiCadError("KiCad was not found. KouRoute needs kicad-cli of KiCad 10 or later, or the pcbnew Python module of KiCad 7 to 9.\n"
                         "If it is in an unusual place, set KICAD_CLI (or KICAD_PYTHON) to its path."
                         + "".join("\nlooked at: " + s for s in seen))

    @staticmethod
    def _candidates():
        if os.environ.get("KICAD_CLI"):
            return [os.environ["KICAD_CLI"]]
        base = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "KiCad")
        win = [os.path.join(base, v, "bin", "kicad-cli.exe") for v in (os.listdir(base) if os.path.isdir(base) else [])]
        win.sort(key=lambda p: [int(x) for x in re.findall(r"\d+", p)], reverse=True)
        found = shutil.which("kicad-cli")
        return ([found] if found else []) + [p for p in CLI if os.path.exists(p)] + win

    def check(self, board, report, save=False):
        """Refill the zones, run the DRC and return the violations.  With save, the board file gets the filled zones."""
        if os.path.exists(report):
            os.remove(report)
        if self.kind == "cli":
            args = ["pcb", "drc", "--format", "json", "--units", "mm", "--severity-error", "--severity-warning", "--all-track-errors",
                    "--refill-zones"] + ["--save-board"] * bool(save) + ["--output", report, board]
        else:
            args = [board, report] + ["--save-board"] * bool(save)
        p = run(self.cmd + args)
        # No --exit-code-violations: a nonzero status means the check itself failed.
        if p.returncode or not os.path.isfile(report):
            reason = "exit %d" % p.returncode if p.returncode else "no report"
            raise KiCadError("KiCad could not check %s (%s)\n%s" % (board, reason, (p.stdout + p.stderr).strip()))
        try:
            with open(report, encoding="utf-8") as f:
                return read(json.load(f))
        except (OSError, ValueError) as e:
            raise KiCadError("cannot read KiCad's DRC report %s: %s" % (report, e)) from e


def read(rep):
    """KiCad's JSON report -> list of violations"""
    def coordinate(x):
        return type(x) in (int, float) and -sys.float_info.max <= x <= sys.float_info.max

    bad = "cannot read KiCad's DRC report"
    if not isinstance(rep, dict) or not all(isinstance(rep.get(k), list) for k in ("violations", "unconnected_items")):
        raise KiCadError(bad + ": expected lists of violations and unconnected items")
    # summary() counts open connections by type, not by the list they came from.
    if any(not isinstance(v, dict) or v.get("type") != "unconnected_items" for v in rep["unconnected_items"]):
        raise KiCadError(bad + ": invalid unconnected item")
    out = []
    for v in rep["violations"] + rep["unconnected_items"]:
        if not isinstance(v, dict) or not isinstance(v.get("excluded", False), bool):
            raise KiCadError(bad + ": invalid violation")
        if v.get("excluded") or v.get("severity") == "exclusion":
            continue
        if (not isinstance(v.get("type"), str) or not v["type"] or v.get("severity") not in ("error", "warning")
                or not isinstance(v.get("items", []), list)):
            raise KiCadError(bad + ": invalid violation")
        items = []
        for i in v.get("items", []):
            if not isinstance(i, dict) or not isinstance(i.get("uuid", ""), str):
                raise KiCadError(bad + ": invalid item")
            p = i.get("pos")
            if not isinstance(p, dict) or not all(coordinate(p.get(k)) for k in ("x", "y")):
                raise KiCadError(bad + ": invalid item position")
            items.append({"uuid": i.get("uuid", ""), "x": p["x"], "y": p["y"]})
        if v["type"] == "unconnected_items" and not items:
            raise KiCadError(bad + ": missing unconnected item positions")
        out.append({"type": v["type"], "error": v["severity"] == "error", "items": items})
    return out


def summary(vio):
    s = {"unconnected": 0, "routing_errors": 0, "other_errors": 0, "warnings": 0, "types": {}}
    for v in vio:
        if v["type"] == "unconnected_items":
            s["unconnected"] += 1
            continue
        s["types"][v["type"]] = s["types"].get(v["type"], 0) + 1
        if not v["error"]:
            s["warnings"] += 1
        elif v["type"] in ROUTING:
            s["routing_errors"] += 1
        else:
            s["other_errors"] += 1
    return s


def spots(vio):
    """Where connections are still missing"""
    return [(i["x"], i["y"]) for v in vio if v["type"] == "unconnected_items" for i in v["items"]]
