"""Command line."""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
import tempfile
from pathlib import Path

from . import geometry as G
from . import __version__, clean, config, drc, output, padvias, pairs, reroute, respoke
from .board import Board, BoardError
from .drc import KiCad
from .export_grid import WIDE, export, split_layers
from .render import render
from .routes import read_routes
from .spokes import Spokes, starved
from .tune import Lengths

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
    if not cfg["place"]["wide"] or any(z.name == WIDE for z in board.zones):
        return
    from . import wide
    from .place import parts
    found = wide.strips(board, parts(board), cfg)
    wide.draw(board, found)
    print("    wide copper: %d strips, %d as wide as asked" % (len(found), wide.count(found)[0]))
    for line in wide.lacking(found):
        print("    " + line)


def mend_spokes(kicad, out, cfg, vio, s, routed):
    """Give the pads that lost spokes to the tracks another way into their zone; undo it if that does harm."""
    stem = os.path.splitext(out)[0]
    board = Board(out)                              # with the final zones
    n = Spokes(board, cfg).mend(starved(vio))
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
    routed.tracks = board.tracks
    return s2, vio2


def cmd_route(a):
    cfg = config.load(a.config)
    r, src = cfg["router"], os.path.abspath(a.board)
    out = os.path.abspath(a.output or os.path.splitext(src)[0] + "_routed.kicad_pcb")
    if out == src:
        sys.exit("the output must not overwrite the input board")
    stem, t0 = os.path.splitext(out)[0], time.time()
    work = os.path.abspath(a.work or stem + "_kouroute")
    selected = set(a.reroute_net)
    if selected:
        pcb, directory = output.route_paths(Path(src), out, work)
        out, work = str(pcb), str(directory)
    pfr, kicad = binary("pfr"), KiCad()

    def w(name):
        return os.path.join(work, name)

    def check(board, name):
        """Write the board, let KiCad check it."""
        board.save(w(name + ".kicad_pcb"))
        copy_rules(src, w(name + ".kicad_pcb"))
        return kicad.check(w(name + ".kicad_pcb"), w(name + "_drc.json"))

    print("prepare (KiCad %s)" % kicad.version)
    board = Board(src)
    if not board.rules.found:
        print("    note: no .kicad_pro next to the board, so KiCad's default design rules are used")
    if selected:
        before = reroute.prepare(board, selected, cfg)
        print("    reroute %s, retaining %d tracks and vias" % (sorted(selected), len(before)))
    else:
        if not a.keep_tracks:
            board.tracks = []
        add_planes(board, cfg)
        add_wide(board, cfg)
    os.makedirs(work, exist_ok=not selected)
    if selected:
        output.stage_libraries(Path(src).parent, Path(work))
        # Compare the finished board against the original, not the board
        # after its selected tracks have been removed.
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
            _, vio = mend_spokes(kicad, new, cfg, vio, drc.summary(vio), board)
        return new, vio

    first = None
    if not selected and (cfg["pairs"] or cfg["match"]):
        print("pairs and equal lengths", flush=True)
        first = pairs.route(board, cfg, one_by_one, side_by_side, check, closed)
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

    def finish(path):
        local_stem = os.path.splitext(str(path))[0]
        board.save(str(path))
        copy_rules(src, str(path))
        report = local_stem + "_drc.json"
        vio = kicad.check(str(path), report, save=True)
        result = drc.summary(vio)
        # Whole-board repairs may modify copper outside the selected nets.
        if not selected and starved(vio):
            result, vio = mend_spokes(kicad, str(path), cfg, vio, result, board)
            if starved(vio) and not result["unconnected"]:
                improved, vio = respoke.improve(str(path), vio, cfg, stay, again)
                if improved != str(path):
                    shutil.copyfile(improved, path)
                    shutil.copyfile(os.path.splitext(improved)[0] + "_drc.json", report)
                    with open(report, encoding="utf-8") as f:
                        result = drc.summary(drc.read(json.load(f)))
        saved = Board(str(path))
        if selected:
            reroute.verify(saved, selected, before)
            result.update(rerouted_nets=sorted(selected), retained_tracks_and_vias=len(before),
                          original_drc=original_drc)
        result["necks"] = sorted({t.net for t in saved.tracks if t.uid in thin})
        result.update(tracks=count(saved, False), vias=count(saved, True), version=__version__, kicad=kicad.version,
                      seconds=round(time.time() - t0, 1), open_before=base["unconnected"], cycles=history)
        if first:
            result["equal"], _ = first.measure(saved)
        with open(local_stem + "_result.json", "w") as f:
            json.dump(result, f, indent=1)
        if not a.no_render:
            render(saved, local_stem + ".svg")
        return result

    if selected:
        # Do not publish anything before checking retained copper in the saved board.
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            temporary = Path(tmp)
            output.stage_libraries(Path(src).parent, temporary)
            staged = temporary / Path(out).name
            s = finish(staged)
            files = [(staged, Path(out))]
            for ext in (".kicad_pro", ".kicad_dru", "_drc.json", "_result.json", ".svg"):
                path = Path(str(staged.with_suffix("")) + ext)
                if path.is_file():
                    files.append((path, Path(stem + ext)))
            output.publish(files)
    else:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        s = finish(out)
    print("\n%s\n  open connections %d (was %d), routing errors %d, other errors %d, warnings %d\n  tracks %d, vias %d, %.0f s"
          % (out, s["unconnected"], base["unconnected"], s["routing_errors"], s["other_errors"], s["warnings"], s["tracks"], s["vias"], s["seconds"]))
    necks = s["necks"]
    if first:
        print("\n".join("  " + ln for ln in first.measure(Board(out))[1]))
    if necks:
        print("  thinner than asked for a short way at narrow pins: " + ", ".join(necks))
    # For a selective edit all final DRC errors must be visible in the
    # status, including custom length/skew rules and thermal connection
    # errors. Ordinary routing keeps its upstream exit-code contract.
    if selected and s["other_errors"]:
        print("  selected-net check failed: %d other DRC errors (original %d)"
              % (s["other_errors"], s["original_drc"]["other_errors"]))
        return 1
    return 0 if s["unconnected"] == 0 and s["routing_errors"] == 0 else 1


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
    r.add_argument("-o", "--output", help="routed board; default BOARD_routed.kicad_pcb")
    r.add_argument("--work", help="folder for intermediate files")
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
    m = sub.add_parser("demo", help="try KouRoute: copy a demo board into a new folder and route it")
    m.add_argument("folder", nargs="?", default="kouroute-demo", help="new folder; default kouroute-demo")
    m.add_argument("--layers", type=int, choices=(2, 4), default=4, help="which demo board (default 4)")
    d = sub.add_parser("drc", help="run KiCad's DRC and print a summary")
    d.add_argument("board")
    p = sub.add_parser("render", help="draw every copper layer side by side as SVG")
    p.add_argument("board")
    p.add_argument("svg")
    p.add_argument("--title", default="")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "route":
            return cmd_route(a)
        if a.cmd == "place":
            from .place import cmd_place
            return cmd_place(a, config.load(a.config))
        if a.cmd == "demo":
            return cmd_demo(a)
        if a.cmd == "parts":
            from .place import listing
            b = Board(a.board)
            xs, ys = zip(*[v for o in b.outlines for v in o])
            print("board x %.2f to %.2f, y %.2f to %.2f mm (y goes down), copper %s" % (min(xs), max(xs), min(ys), max(ys), " ".join(b.copper)))
            print("\n".join(listing(b, a.pads)))
        elif a.cmd == "drc":
            print(json.dumps(drc.summary(KiCad().check(a.board, os.path.splitext(a.board)[0] + "_drc.json")), indent=1))
        else:
            render(Board(a.board), a.svg, a.title)
        return 0
    except (config.ConfigError, BoardError, drc.KiCadError, reroute.RerouteError, OSError) as e:
        sys.exit(str(e))
