"""Command line."""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from . import __version__, clean, config, drc, reroute
from .board import Board, BoardError
from .drc import KiCad
from .output import fresh, publish, route_paths, stage_libraries
from .render import render
from .routes import read_routes
from .stats import net_stats

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def binary(name):
    for d in (ROOT, os.path.join(HERE, "bin")):     # built by make; built by uv or pip
        for p in (os.path.join(d, name), os.path.join(d, name + ".exe")):
            if os.path.isfile(p):
                return p
    sys.exit("%s is not built yet: run `make` in %s" % (name, ROOT))


def copy_rules(src, dst):
    """The project file holds the design rules; without it KiCad checks against its own defaults."""
    for ext in (".kicad_pro", ".kicad_dru"):
        a, b = os.path.splitext(src)[0] + ext, os.path.splitext(dst)[0] + ext
        if os.path.exists(a) and os.path.abspath(a) != os.path.abspath(b):
            shutil.copyfile(a, b)


def run_pfr(args, log_path, verbose):
    with open(log_path, "w") as log:
        p = subprocess.Popen([str(x) for x in args], stderr=subprocess.PIPE, universal_newlines=True)
        last, shown = "", time.time()
        for ln in p.stderr:
            log.write(ln)
            log.flush()
            last = ln.strip() or last
            if verbose or time.time() - shown > 20:
                print("    " + last, flush=True)
                shown = time.time()
    if p.wait():
        sys.exit("pfr failed: " + last)
    print("    " + last, flush=True)


def add_planes(board, cfg):
    from .export_grid import split_layers
    _, planes = split_layers(board, cfg)
    for net, layers in planes.items():
        if net not in board.nets():
            sys.exit('"planes": the board has no net called ' + net)
        for layer in layers:
            if not any(z.net == net and layer in z.layers and not z.rule for z in board.zones):
                board.add_zone(net, layer)
                print("    added a %s plane on %s" % (net, layer))


def add_wide(board, cfg):
    """Draw the wide copper that the settings ask for, unless kouroute place has done so"""
    from .export_grid import WIDE
    if not cfg["place"]["wide"] or any(z.name == WIDE for z in board.zones):
        return
    from . import wide
    from .place import parts
    found = wide.strips(board, parts(board), cfg)
    wide.draw(board, found)
    print("    wide copper: %d strips, %d as wide as asked" % (len(found), wide.count(found)[0]))
    for line in wide.lacking(found):
        print("    " + line)


def mend_spokes(kicad, out, cfg, vio, s, protected):
    """Give the pads that lost spokes to the tracks another way into their zone; undo it if that does harm."""
    from .spokes import Spokes, starved
    stem = os.path.splitext(out)[0]
    board = Board(out)                              # with the final zones
    n = Spokes(board, cfg, protected).mend(starved(vio))
    if not n:
        return s, vio
    old = [stem + ".kicad_pcb.bak", stem + "_drc.json.bak"]
    for a, b in zip((out, stem + "_drc.json"), old):
        shutil.copyfile(a, b)
    board.save(out)
    vio2 = kicad.check(out, stem + "_drc.json", save=True)
    s2 = drc.summary(vio2)
    good = all(s2[k] <= s[k] for k in ("unconnected", "routing_errors", "other_errors"))
    for a, b in zip((out, stem + "_drc.json"), old):
        if good:
            os.remove(b)
        else:
            os.replace(b, a)
    print("    pads with too few spokes to a zone: %d, now %d" % (len(starved(vio)) // 2, len(starved(vio2 if good else vio)) // 2))
    if not good:
        return s, vio
    return s2, vio2


def cmd_route(a):
    src = Path(os.path.abspath(a.board))
    out, work = route_paths(src, a.output, a.work)
    try:
        from . import padvias, pairs, respoke, geometry as G
        from .tune import Lengths
        from .spokes import starved
        from .export_grid import export
    except ImportError as exc:
        sys.exit(f"route requires NumPy ({exc})")
    cfg = config.load(a.config)
    r, pfr, kicad = cfg["router"], binary("pfr"), KiCad()
    t0 = time.time()
    selected = set(a.reroute_net)

    def w(name):
        return os.path.join(work, name)

    def check(board, name):
        """Write the board, let KiCad check it."""
        board.save(w(name + ".kicad_pcb"))
        copy_rules(src, w(name + ".kicad_pcb"))
        return kicad.check(w(name + ".kicad_pcb"), w(name + "_drc.json"))

    print("prepare (KiCad %s)" % kicad.version)
    board = Board(str(src))
    if not board.rules.found:
        print("    note: no .kicad_pro next to the board, so KiCad's default design rules are used")
    for pour in cfg["pours"]:
        if pour["net"] not in board.nets():
            raise config.ConfigError("no such pour net: " + pour["net"])
        for layer in pour["layers"]:
            board.layer(layer)
    if selected:
        before = reroute.prepare(board, selected, cfg)
        print("    reroute %s, retaining %d tracks and vias" % (sorted(selected), len(before)))
    else:
        if not a.keep_tracks:
            board.tracks = []
        add_planes(board, cfg)
        add_wide(board, cfg)
    work.mkdir(parents=True)
    stage_libraries(src.parent, work)
    if selected:
        original = w("original.kicad_pcb")
        shutil.copyfile(src, original)
        copy_rules(src, original)
        original_drc = drc.summary(kicad.check(original, w("original_drc.json")))
    start = w("start.kicad_pcb")
    board.save(start)
    copy_rules(src, start)
    base = drc.summary(kicad.check(start, w("start_drc.json"), save=True))
    board = Board(start)                            # now with filled planes
    if selected:
        reroute.verify(board, selected, before)
    fixed = {t.uid for t in board.tracks}
    if not selected:
        padvias.stitch(board, cfg)
        padvias.add(board, cfg)
    stay = {t.uid for t in board.tracks}
    print("  open connections %d, errors before routing %d" % (base["unconnected"], base["routing_errors"] + base["other_errors"]))
    best, radius, history, thin = None, float(cfg["ripup_mm"]), [], set()

    def negotiate(name, limit, via_cost=r["via_cost"], iterations=r["iterations"]):
        args = [pfr, w(name + "_grid"), w(name + "_routes.txt"), "--iters", iterations, "--time", limit[0], "--patience", limit[1], "--pf", r["pf_start"],
                "--pf-mul", r["pf_mul"], "--pf-max", r["pf_max"], "--history", r["history"], "--via-cost", via_cost,
                "--max-expand", r["max_expand"], "--neck", cfg["neck_mm"], "--conflicts", w(name + "_conflicts.txt")]
        run_pfr(args + ["--greedy"] * bool(r["greedy"]) + ["--reroute-all"] * bool(r["reroute_all"]), w(name + "_pfr.log"), a.verbose)

    def side_by_side(board, todo, rules, turn, guard):
        """Route differential pairs.  -> those that found no way"""
        name = "pairs%d" % turn
        info = export(board, w(name + "_grid"), cfg, only=set(), pairs=todo, guard=guard)
        negotiate(name, (r["time_limit_s"], 25))
        return pairs.read(w(name + "_routes.txt"), info, todo, rules)

    def one_by_one(board, only, keep, guard):
        """Route what is open of these nets"""
        for k in range(2):
            attempt(board, "first%d" % k, k > 0, keep, only=only, limit=(r["time_limit_s"], 25), guard=guard)
            lengths = Lengths(board)
            if all(lengths.net(n) for n in only):   # everything is joined
                break

    def closed(board):
        """Pads that no track can reach any more, however the others go"""
        info = export(board, w("closed_grid"), cfg)
        if not info["nets"]:
            return []
        negotiate("closed", (r["time_limit_s"], 1), iterations=1)
        net, out = None, []
        with open(w("closed_routes.txt")) as f:
            for tk in map(str.split, f):
                if tk and tk[0] == "NET":
                    net = info["nets"][tk[1]]["name"]
                elif tk and tk[0] == "F":
                    x, y = info["x0"] + (int(tk[3]) + 0.5) * info["g"], info["y0"] + (int(tk[2]) + 0.5) * info["g"]
                    layer = info["layers"][int(tk[1])]
                    out += [p for p in board.pads if p.net == net and any(G.inside(x, y, q) or math.dist((x, y), (p.x, p.y)) < info["g"] for q in p.polys.get(layer, []))]
        return out

    def attempt(board, name, retry, keep, reserved=(), limit=(r["time_limit_s"], r["patience"]), only=None, guard=()):
        """Route what is open, then take off what breaks a rule.  -> violations"""
        if selected:
            only = selected if only is None else selected & only
        info = export(board, w(name + "_grid"), cfg, retry, reserved, only, guard=guard)
        if info["nets"]:
            negotiate(name, limit, r["via_cost"] * (5 if only and not selected else 1))
            thin.update(read_routes(board, w(name + "_routes.txt"), info))
        vio = check(board, name)
        for _ in range(6):                          # removing one item can uncover another violation
            if not clean.strip(board, vio, keep):
                break
            vio = check(board, name)
        return vio

    def again(path, todo, held, number, far):
        """Carry out the plans of respoke.py on the board at path.  -> path and violations of the new board"""
        board, gone = Board(path), set().union(*(p.nets for p in todo))
        keep = stay | {t.uid for p in held + todo for t in p.new}
        board.tracks = [t for t in board.tracks if t.net not in gone or t.uid in keep] + [t for p in todo for t in p.new]
        print("  room for %d pads: %d nets again" % (len({p.pad for p in todo}), len(gone)), flush=True)
        name, reach = "s%d" % number, float(cfg["ripup_mm"])
        if far:
            clean.ripup(board, [p.spot for p in todo], 2 * reach, sorted(cfg["planes"]), keep)
        rounds = 2 if far else 1                    # far: move more of the neighbours as well
        for k in range(rounds):
            vio = attempt(board, name, False, keep, [(p.net, p.layer, p.spot, p.radius) for p in held + todo], (60, 25))
            if not drc.spots(vio):
                break
            if k < rounds - 1:
                clean.ripup(board, drc.spots(vio), reach * (k + 1), sorted(cfg["planes"]), keep)
        new = w(name + ".kicad_pcb")
        vio = kicad.check(new, w(name + "_drc.json"), save=True)
        if starved(vio):
            _, vio = mend_spokes(kicad, new, cfg, vio, drc.summary(vio), keep)
        return new, vio

    first = None
    if not selected and (cfg["pairs"] or cfg["match"]):
        print("pairs and equal lengths", flush=True)
        first = pairs.route(board, cfg, one_by_one, side_by_side, check, closed)
        if first:
            fixed, stay = fixed | first.uids, stay | first.uids
            print("\n".join("  " + ln for ln in first.measure(board)[1]))
    elif not selected:
        hint = pairs.likely(board)
        if hint:
            print("  these look like differential pairs; name them under \"pairs\" to have them routed side by side: "
                  + ", ".join("%s / %s" % v for v in hint[:8]) + (" ..." if len(hint) > 8 else ""))
    for c in range(1, int(cfg["cycles"]) + 1):
        t1 = time.time()
        print("cycle %d" % c, flush=True)
        if c >= 3:                                  # plain rerouting got stuck: make room around the open pads
            clean.ripup(board, best["open"], radius, sorted(cfg["planes"]), fixed)
        vio = attempt(board, "c%d" % c, c > 1, fixed)
        s = drc.summary(vio)
        history.append(dict(cycle=c, unconnected=s["unconnected"], routing_errors=s["routing_errors"], tracks=count(board, False),
                            vias=count(board, True), seconds=round(time.time() - t1, 1)))
        print("  open connections %(unconnected)d, routing errors %(routing_errors)d, tracks %(tracks)d, vias %(vias)d" % history[-1])
        s.update(tracks=board.tracks, open=drc.spots(vio))
        if best is None or (s["unconnected"], s["routing_errors"]) < (best["unconnected"], best["routing_errors"]):
            best, radius = s, float(cfg["ripup_mm"])
        elif c >= 3:
            radius += 0.5
        board.tracks = best["tracks"]
        if best["unconnected"] == 0:
            break
    print("finish")
    for p in ([] if selected else cfg["pours"]):
        for name in p["layers"]:
            board.add_zone(p["net"], board.layer(name), p.get("clearance", 0.2), p.get("min_width", 0.2), p.get("priority", 0),
                           p.get("pads", "thermal"))
    # KiCad can rewrite the project and create .kicad_prl even during a check.
    # Validate in a private directory before publishing a new set of files.
    with TemporaryDirectory(dir=work) as folder:
        root = Path(folder)
        target = root / out.name
        stage_libraries(src.parent, root)
        board.save(str(target))
        copy_rules(src, target)
        report = root / (out.stem + "_drc.json")
        vio = kicad.check(str(target), str(report), save=True)
        s = drc.summary(vio)
        # Both repair passes can change nets outside a selected reroute.
        if not selected and starved(vio):
            s, vio = mend_spokes(kicad, str(target), cfg, vio, s, stay)
            if starved(vio) and not s["unconnected"]:
                path, _ = respoke.improve(str(target), vio, cfg, stay, again)
                if path != str(target):
                    shutil.copyfile(path, target)
                    shutil.copyfile(os.path.splitext(path)[0] + "_drc.json", report)
                    s = drc.summary(drc.read(json.loads(report.read_text(encoding="utf-8"))))
        board = Board(str(target))
        necks = sorted({t.net for t in board.tracks if t.uid in thin})
        s.update(necks=necks, tracks=count(board, False), vias=count(board, True), net_stats=net_stats(board),
                 version=__version__, kicad=kicad.version,
                 seconds=round(time.time() - t0, 1), open_before=base["unconnected"], cycles=history)
        if selected:
            reroute.verify(board, selected, before)
            s.update(rerouted_nets=sorted(selected), retained_tracks_and_vias=len(before),
                     original_drc=original_drc)
        if first:
            s["equal"], lines = first.measure(board)
        result = root / (out.stem + "_result.json")
        result.write_text(json.dumps(s, indent=1), encoding="utf-8")
        files = [target, report]
        for ext in (".kicad_pro", ".kicad_dru"):
            path = target.with_suffix(ext)
            if path.is_file():
                files.append(path)
        if not a.no_render:
            svg = target.with_suffix(".svg")
            render(board, svg)
            files.append(svg)
        publish((path, out.parent / path.name) for path in files + [result])
    print("\n%s\n  open connections %d (was %d), routing errors %d, other errors %d, warnings %d\n  tracks %d, vias %d, %.0f s"
          % (out, s["unconnected"], base["unconnected"], s["routing_errors"], s["other_errors"], s["warnings"], s["tracks"], s["vias"], s["seconds"]))
    if first:
        print("\n".join("  " + ln for ln in lines))
    if necks:
        print("  thinner than asked for a short way at narrow pins: " + ", ".join(necks))
    if selected and s["other_errors"]:
        print("  selected-net check failed: %d other DRC errors (original %d)"
              % (s["other_errors"], s["original_drc"]["other_errors"]))
        return 1
    return 0 if s["unconnected"] == 0 and s["routing_errors"] == 0 else 1


def cmd_drc(a):
    src = Path(os.path.abspath(a.board))
    report = fresh(Path(a.output) if a.output else src.with_name(src.stem + "_drc.json"), ".json")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        board = root / src.name
        shutil.copyfile(src, board)
        copy_rules(src, board)
        stage_libraries(src.parent, root)
        checked = root / "report.json"
        summary = drc.summary(KiCad().check(str(board), str(checked)))
        publish([(checked, report)])
    print(json.dumps(summary, indent=1))


def cmd_render(a):
    output = fresh(Path(a.svg), ".svg")
    with TemporaryDirectory() as folder:
        svg = Path(folder) / "board.svg"
        render(Board(a.board), svg, a.title)
        publish([(svg, output)])


def cmd_demo(a):
    """Copy a demo board into a new folder and route it"""
    name = "demo_%dlayer" % a.layers
    src = next((d for d in (os.path.join(HERE, "examples"), os.path.join(ROOT, "examples")) if os.path.exists(os.path.join(d, name + ".kicad_pcb"))), None)
    if not src:
        sys.exit("the demo boards are missing from this copy of KouRoute")
    if os.path.exists(a.folder):
        sys.exit("%s exists already: remove it, or name another folder: kouroute demo FOLDER" % a.folder)
    KiCad()                                         # says so if there is no KiCad, before anything is written
    os.makedirs(a.folder)
    for ext in (".kicad_pcb", ".kicad_pro", ".json"):
        shutil.copyfile(os.path.join(src, name + ext), os.path.join(a.folder, name + ext))
    board = os.path.join(a.folder, name + ".kicad_pcb")
    bad = main(["route", board, "-c", os.path.join(a.folder, name + ".json")])
    print("\n%s\n  before: %s\n  after:  %s   (open it in KiCad)\n  picture: %s"
          % (("NG: some connections or errors are left", "OK: the demo board is fully routed")[not bad],
             board, os.path.join(a.folder, name + "_routed.kicad_pcb"), os.path.join(a.folder, name + "_routed.svg")))
    return bad


def count(board, via):
    return sum(t.via == via for t in board.tracks)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="kouroute", description="autorouter for KiCad boards, with a placer for small parts")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("route", help="route a placed board and check it with KiCad's DRC")
    r.add_argument("board", help="placed .kicad_pcb (its .kicad_pro next to it holds the design rules)")
    r.add_argument("-c", "--config", help="settings file (JSON)")
    r.add_argument("-o", "--output", help="new routed board; default BOARD_routed.kicad_pcb")
    r.add_argument("--work", help="new directory for intermediate files")
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--reroute-net", action="append", default=[], metavar="NAME",
                      help="reroute only this exact signal net, keeping locked copper (repeat for more nets)")
    mode.add_argument("--keep-tracks", action="store_true", help="keep the tracks and vias already on the board as fixed copper")
    r.add_argument("--no-render", action="store_true", help="do not draw the SVG")
    r.add_argument("-v", "--verbose", action="store_true", help="show every iteration of the router")
    q = sub.add_parser("place", help="place the parts that the settings name, everything else stays; then use route")
    q.add_argument("board", help=".kicad_pcb with a closed outline; parts still beside it are fine if the settings place them")
    q.add_argument("-c", "--config", help="settings file (JSON), the same one as for route")
    q.add_argument("-o", "--output", help="new board; default BOARD_placed.kicad_pcb")
    q.add_argument("--drop-tracks", action="store_true", help="leave the tracks and vias of the board out of the new one")
    q.add_argument("--seeds", type=int, default=6, help="how many placements to make (default 6)")
    q.add_argument("--seed", type=int, default=1, help="random number of the first one")
    q.add_argument("--moves", type=int, default=0, help="steps per placement; default 1000 per part or group, at least 20000")
    q.add_argument("--jobs", type=int, default=os.cpu_count() or 1, help="how many to work on at the same time")
    q.add_argument("--no-render", action="store_true", help="do not draw the SVG")
    t = sub.add_parser("parts", help="list the parts: reference, value, footprint, side, size and place of the middle, nets")
    t.add_argument("board")
    t.add_argument("--pads", action="store_true", help="also every pad with its place and net")
    t.add_argument("--json", action="store_true", help="list parts in JSON instead of text")
    t.add_argument("--check", metavar="FILE", help="check exact pad pairs from a JSON file; output JSON")
    m = sub.add_parser("demo", help="try KouRoute: copy a demo board into a new folder and route it")
    m.add_argument("folder", nargs="?", default="kouroute-demo", help="new folder; default kouroute-demo")
    m.add_argument("--layers", type=int, choices=(2, 4), default=4, help="which demo board (default 4)")
    d = sub.add_parser("drc", help="run KiCad's DRC and print a summary")
    d.add_argument("board")
    d.add_argument("-o", "--output", help="new JSON report; default BOARD_drc.json")
    p = sub.add_parser("render", help="draw every copper layer side by side as SVG")
    p.add_argument("board")
    p.add_argument("svg", help="new SVG file")
    p.add_argument("--title", default="")
    i = sub.add_parser("init-plan", help="write a starting pipeline plan with the board's exact net names")
    i.add_argument("board", help="placed .kicad_pcb with a matching .kicad_pro")
    i.add_argument("-o", "--output", required=True, help="new .json file, never overwritten")
    q = sub.add_parser("pipeline", help="route via KiCadRoutingTools and check project-specific constraints")
    q.add_argument("board")
    q.add_argument("-c", "--config", required=True, help="explicit routing plan (JSON)")
    q.add_argument("--out-dir", required=True, help="new directory, must not exist")
    q.add_argument("--krt", default=os.environ.get("KRT_PCM"), help="KiCadRoutingTools PCM zip (or KRT_PCM)")
    q.add_argument("--with-schematic", action="store_true", help="stage project sheets and check ERC and PCB parity")
    operation = q.add_mutually_exclusive_group()
    operation.add_argument("--audit-only", action="store_true", help="check the input board as routed, without adding planes or running a router")
    operation.add_argument("--check-board", help="audit a KiCad-edited candidate without routing")
    operation.add_argument("--compare", action="store_true", help="also evaluate PFR and its KRT postprocessing")
    operation.add_argument("--prepare-only", action="store_true", help="validate inputs and refill planes without routing")
    q.add_argument("--timeout", type=int, default=300, help="seconds per KRT step")
    h = sub.add_parser("placement", help="measure component placement without editing the board")
    h.add_argument("board")
    h.add_argument("-c", "--config", help="optional placement limits (JSON)")
    h.add_argument("--out-dir", required=True, help="new directory for JSON and HTML results")
    move = sub.add_parser("relocate", help="propose individual footprint moves and rotations")
    move.add_argument("board")
    move.add_argument("-c", "--config", required=True, help="allowed components and placement limits")
    move.add_argument("--out-dir", required=True, help="new directory for proposal previews")
    v = sub.add_parser("revise", help="select a limited reroute on an already connected board")
    v.add_argument("board")
    v.add_argument("-c", "--config", required=True, help="existing pipeline plan")
    v.add_argument("--policy", required=True, help="allowed signals and comparison requirements (JSON)")
    v.add_argument("--out-dir", required=True, help="new directory for all trials and results")
    v.add_argument("--with-schematic", action="store_true", help="require ERC and schematic parity")
    v.add_argument("--timeout", type=int, default=300, help="seconds per KRT step")
    v.add_argument("--krt", default=os.environ.get("KRT_PCM"), help="KiCadRoutingTools PCM zip")
    v.add_argument("--partial", action="store_true",
                   help="search between retained trace ends, respecting full-width reference copper")
    mode = v.add_mutually_exclusive_group()
    mode.add_argument("--plan-only", action="store_true", help="assess and propose scopes without routing")
    mode.add_argument("--compare", action="store_true", help="also test PFR without selecting its output")
    mode.add_argument("--check-board", help="verify one edited copy, detecting the modified nets")
    q = sub.add_parser("pareto-route", help="generate length/area Pareto routes for open switching-loop legs")
    q.add_argument("board", help="KiCad 10 board with open two-pad nets")
    q.add_argument("-c", "--config", required=True, help="pipeline plan")
    q.add_argument("--loops", required=True, help="one or more loops in the pareto JSON format")
    q.add_argument("--net", required=True, action="append", help="open automatic net; repeat for joint routing")
    q.add_argument("--out-dir", required=True, help="new directory for checked boards and reports")
    q.add_argument("--pitch-mm", type=float, help="grid pitch, defaults to grid_mm in the plan")
    q.add_argument("--lead-mm", type=float, default=0, help="minimum straight exit at both pads")
    q.add_argument("--band-mm", type=float, help="limit travel beyond the transverse span of the pads")
    q.add_argument("--width-mm", type=float, help="constant trace width, defaults to class width or plan minimum, whichever is larger")
    q.add_argument("--max-checks", type=int, default=64, help="maximum number of candidate DRC runs")
    q.add_argument("--max-states", type=int, default=600000, help="limit on grid edges and suffix entries")
    q.add_argument("--max-expansions", type=int, default=200000, help="maximum number of prefixes expanded")
    q.add_argument("--with-schematic", action="store_true", help="also run ERC and schematic parity checks")
    from . import doctor, pareto
    pareto.arguments(sub.add_parser("pareto", help="compare trace length and loop areas across checked pipeline runs"))
    current = sub.add_parser("current-audit", help="estimate DC copper losses for the six-layer KouESC example")
    current.add_argument("board", type=Path)
    current.add_argument("--out-dir", type=Path, required=True)
    current.add_argument("-c", "--config", type=Path)
    current.add_argument("--uniform", action="store_true")
    current.add_argument("--all-states", action="store_true", help="evaluate local via constraints in all 1320 states")
    doctor.register(sub)
    a = ap.parse_args(argv)
    try:
        if a.cmd in ("route", "place", "drc"):
            from . import custom_rules
            if custom_rules.validate(a.board):
                print("note: .kicad_dru structure checked only; verify constraint names and conditions "
                      "in KiCad's custom rules editor", file=sys.stderr)
        if a.cmd == "current-audit":
            try:
                from .current.__main__ import audit, DEFAULT
                audit(a.board.resolve(), a.out_dir, a.config or DEFAULT, a.uniform, all_states=a.all_states)
            except (ImportError, ValueError, OSError, KeyError, subprocess.CalledProcessError, RuntimeError) as exc:
                print(exc, file=sys.stderr)
                return 2
            return 0
        if a.cmd == "pareto-route":
            try:
                from .pareto_route import execute
            except ImportError as exc:
                print(f"install requirements-pipeline.txt ({exc})", file=sys.stderr)
                return 2
            return execute(a)
        if a.cmd == "pareto":
            return pareto.execute(a)
        if a.cmd == "doctor":
            return doctor.run(a)
        if a.cmd in ("placement", "revise", "relocate"):
            try:
                if a.cmd == "relocate":
                    from .relocate import execute
                else:
                    from .revision import execute
            except ImportError as exc:
                print(f"install requirements-pipeline.txt ({exc})", file=sys.stderr)
                return 2
            return execute(a)
        if a.cmd in ("init-plan", "pipeline"):
            from .pipeline import execute, init_plan
            try:
                return init_plan(a) if a.cmd == "init-plan" else execute(a)
            except (ValueError, OSError, BoardError, ImportError) as e:
                print(e, file=sys.stderr)
                return 2
        if a.cmd == "route":
            return cmd_route(a)
        if a.cmd == "place":
            try:
                from .place import cmd_place
            except ImportError as exc:
                sys.exit(f"place requires NumPy ({exc})")
            return cmd_place(a, config.load(a.config))
        if a.cmd == "demo":
            return cmd_demo(a)
        if a.cmd == "parts":
            from .place import listing
            b = Board(a.board)
            if not b.outlines:
                raise BoardError("board has no closed outline")
            if a.json or a.check:
                from .parts_report import report
                from .jsonio import read_json
                try:
                    checks = read_json(Path(a.check)) if a.check else {}
                    if not isinstance(checks, dict):
                        raise ValueError("expected a JSON object with optional pairs")
                    result = report(b, a.pads, checks)
                    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
                except (ValueError, OverflowError, OSError) as e:
                    print(str(e), file=sys.stderr)
                    return 2
                return int(any(not r["passed"] for r in result["pairs"]))
            xs, ys = zip(*[v for o in b.outlines for v in o])
            print("board x %.2f to %.2f, y %.2f to %.2f mm (y goes down), copper %s" % (min(xs), max(xs), min(ys), max(ys), " ".join(b.copper)))
            print("\n".join(listing(b, a.pads)))
        elif a.cmd == "drc":
            cmd_drc(a)
        else:
            cmd_render(a)
        return 0
    except (config.ConfigError, BoardError, drc.KiCadError, reroute.RerouteError, OSError) as e:
        sys.exit(str(e))
