"""Route copies, audit every candidate, publish only an accepted KRT result."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, config, drc, flight_audit, krt, plan, project, report as html_report
from .board import Board, BoardError
from .cli import add_planes, copy_rules


def read_board(path, *, require_project=False):
    # A malformed input must not be mistaken for a successful, empty design.
    path = Path(path)
    try:
        pro = path.with_suffix(".kicad_pro")
        if require_project:
            if path.is_symlink():
                raise ValueError(f"ambiguous project path: {path.name}")
            if not pro.is_file():
                raise ValueError(f"the original project is required: {pro.name}")
            project.validate_settings(pro)
        elif pro.exists() and not isinstance(plan.read_json(pro), dict):
            raise ValueError(f"expected a project object in {pro.name}")
        board = Board(str(path))
        if board.text[:board.root.start].strip() or board.text[board.root.end:].strip():
            raise BoardError(f"unexpected data outside the board in {path.name}")
        return board
    except (AttributeError, IndexError, KeyError, TypeError, OverflowError) as exc:
        raise BoardError(f"malformed board or project for {path.name}: {exc}") from exc


def init_plan(args):
    """Enumerate nets without guessing power ratings or design limits."""
    path = Path(args.output)
    if path.suffix != ".json" or path.name.endswith(".design-brief.json"):
        raise ValueError("choose a new .json plan, separate from the KRT design brief")
    if Path(args.board).suffix != ".kicad_pcb":
        raise ValueError("expected a .kicad_pcb")
    board = read_board(args.board, require_project=True)
    data = dict(auto=board.nets(), manual=[], power=[], planes={}, grid_mm=0.05,
                via_cost=35, smooth=True, audit={})
    plan.check(data, board)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        json.dump(data, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(f"{path}: {len(data['auto'])} nets, {len(board.copper)} layers, {len(board.tracks)} existing tracks/vias")
    print("All nets permit additional routing. Review manual, power, planes and audit before routing.")
    return 0


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drc_check(tool, pcb, parity=False):
    report = pcb.parent / "drc.json"
    if report.exists():
        report.unlink()
    cmd = tool.cmd + ["pcb", "drc", "--refill-zones", "--save-board", "--all-track-errors",
                      "--format", "json", "--units", "mm", "--severity-all", "-o", report, pcb]
    if parity:
        cmd.insert(-1, "--schematic-parity")
    result = drc.run(cmd)
    if result.returncode or not report.is_file():
        raise ValueError(f"KiCad DRC failed (exit {result.returncode}): {result.stderr}")
    doc = plan.read_json(report)
    counts = drc.summary(drc.read(doc))
    severities = doc.get("included_severities")
    if (not isinstance(severities, list) or not all(x in severities for x in ("error", "warning", "exclusion"))
            or doc.get("source") != pcb.name or doc.get("coordinate_units") != "mm"):
        raise ValueError("incomplete KiCad DRC report or wrong board")
    important = drc.ROUTING | {"unconnected_items", "invalid_outline", "hole_to_edge",
                               "via_dangling", "track_dangling", "microvia_drill_out_of_range"}
    if parity:
        if not isinstance(doc.get("schematic_parity"), list):
            raise ValueError("missing KiCad schematic parity result")
        counts["parity"] = len(doc["schematic_parity"])
        important |= {"net_conflict", "missing_footprint", "extra_footprint", "duplicate_footprints",
                      "schematic_parity", "footprint_symbol_mismatch"}
    ignored = doc.get("ignored_checks")
    if not isinstance(ignored, list) or any(not isinstance(r, dict) or not isinstance(r.get("key"), str)
                                           for r in ignored):
        raise ValueError("missing or malformed KiCad ignored checks")
    skipped = {r["key"] for r in ignored} & important
    if skipped:
        raise ValueError(f"critical DRC checks disabled: {sorted(skipped)}")
    counts["excluded"] = sum(bool(v.get("excluded") or v.get("severity") == "exclusion") for k in ("unconnected_items", "violations") for v in doc[k])
    return counts


def select(stages):
    # PFR is opt-in evidence only. Failed smoothing cannot hide a clean parent.
    ok = [s for s in stages if s["accepted"] and s["name"].startswith("krt")]
    def score(stage):
        m = stage["metrics"]
        return (stage["drc"]["warnings"], m["vias"], round(m["outside_mm"], 6), m["segments"])
    return min(ok, key=score) if ok else None


class Job:
    def __init__(self, args, root):
        self.args, self.root = args, root
        self.src = Path(args.board).resolve()
        self.stages = []
        self.assets = {}
        self.result = dict(version=__version__, status="failed", selected=None, stages=self.stages, board=self.src.name,
                           operation=("audit" if args.audit_only else "review" if args.check_board else
                                      "prepare" if args.prepare_only else "compare" if args.compare else "route"),
                           with_schematic=args.with_schematic)

    def path(self, name):
        directory = self.root / name
        directory.mkdir()
        return directory / self.src.name

    def restore(self, pcb):
        for rel, original in self.assets.items():
            target = pcb.parent / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
        copy_rules(str(self.src), str(pcb))
        dru = pcb.with_suffix(".kicad_dru")
        if dru.exists() and not self.src.with_suffix(".kicad_dru").exists():
            dru.unlink()
        if self.brief is not None:
            write(pcb.with_suffix(".design-brief.json"), self.brief)

    def inputs(self):
        paths = [self.src.with_suffix(ext) for ext in
                 (".kicad_pcb", ".kicad_pro", ".kicad_dru", ".design-brief.json")]
        return {str(p.relative_to(self.src.parent)): digest(p)
                for p in [*paths, *self.assets.values()] if p.exists()}

    def verify_inputs(self):
        if (self.inputs() != self.result["inputs"] or
                digest(Path(self.args.config)) != self.result["plan_sha256"]):
            raise ValueError("source project or plan changed during execution")
        if self.args.check_board and digest(Path(self.args.check_board)) != self.result["review_sha256"]:
            raise ValueError("review board changed during execution")

    def prepare(self):
        if self.src.suffix != ".kicad_pcb" or self.args.timeout <= 0:
            raise ValueError("expected a .kicad_pcb and positive timeout")
        if Path(self.args.board).is_symlink():
            raise ValueError("use the original board path rather than a symbolic link")
        for ext in (".kicad_pro", ".kicad_dru", ".design-brief.json"):
            p = self.src.with_suffix(ext)
            if p.is_symlink() or p.exists() and not p.is_file():
                raise ValueError(f"ambiguous project path: {p.name}")
        self.tool = drc.KiCad()
        if self.tool.kind != "cli" or not self.tool.version.startswith("10."):
            raise ValueError("pipeline currently supports KiCad CLI 10.x")
        initial = self.inputs()
        raw = read_board(self.src, require_project=True)
        if self.args.with_schematic:
            self.assets, self.result["external_references"] = project.assets(self.src, raw)
        self.result.update(kicad=self.tool.version, inputs=self.inputs(), plan_sha256=digest(Path(self.args.config)))
        if any(self.result["inputs"].get(path) != value for path, value in initial.items()):
            raise ValueError("source project changed while loading")
        if self.args.check_board:
            self.result["review_sha256"] = digest(Path(self.args.check_board))
        project.validate_rules(self.src)
        self.cfg = plan.load(Path(self.args.config), raw)
        self.brief = None if self.args.audit_only else krt.brief(self.src, self.cfg["audit"])
        write(self.root / "plan.json", self.cfg)
        start = self.path("start")
        if not self.args.audit_only:
            add_planes(raw, {"planes": self.cfg["planes"], "routing_layers": None})
        raw.save(str(start))
        plan.lock(Board(str(start)), start)
        self.restore(start)
        if self.args.with_schematic:
            counts = self.result["erc"] = project.erc(self.tool, start)
            if counts["errors"] or counts["exclusions"]:
                raise ValueError("resolve schematic errors and exclusions before routing")
        self.result["before"] = drc_check(self.tool, start, self.args.with_schematic)
        if self.result["before"].get("parity"):
            raise ValueError("schematic and PCB do not match")
        self.base = read_board(start)
        self.result["fixed"] = len(self.base.tracks)
        plan.verify_start(raw, self.base)
        self.start = start
        for name, layer in self.cfg["planes"].items():
            if not any(z.net == name and z.fills.get(layer) and not z.rule for z in self.base.zones):
                raise ValueError(f"no filled plane for {name} on {layer}")
        violations = plan.invariant(self.base, self.base, self.cfg)
        if violations:
            raise ValueError(str(violations))
        self.restore(start)
        if self.args.audit_only:
            return
        if any(self.result["before"][key] for key in ("routing_errors", "other_errors", "excluded")):
            raise ValueError("resolve pre-existing DRC errors first (including exclusions)")
        # Early rejection for insufficient separation at fixed pads and existing tracks.
        checks = {k: v for k, v in self.cfg["audit"].items() if k in ("separation_mm", "via_pad_gap_mm")}
        errors = flight_audit.audit(self.base, checks, fixed_only=True)["violations"]
        if errors:
            raise ValueError("fixed copper: " + ", ".join(errors))

    def evaluate(self, path, stage, usable):
        if path == self.start:  # --audit-only checks the original geometry after refill
            stage["drc"] = self.result["before"]
            candidate = self.base
        else:
            # Ignore router-supplied rule edits. All candidates use the source project.
            self.restore(path)
            stage["drc"] = drc_check(self.tool, path, self.args.with_schematic)
            candidate = read_board(path)
        immutable = plan.invariant(self.base, candidate, self.cfg)
        stage.update(flight_audit.audit(candidate, self.cfg["audit"]))
        stage["violations"].extend(immutable)
        for field in ("unconnected", "routing_errors", "other_errors", "excluded", "parity"):
            if stage["drc"].get(field):
                stage["violations"].append(f"KiCad {field}: {stage['drc'][field]}")
        stage["accepted"] = usable and not stage["violations"]
        stage["pcb_sha256"] = digest(path)
        self.restore(path)
        return not immutable

    def pfr(self, dest):
        cfg = self.cfg
        widths = cfg["audit"].get("widths_mm", {})
        # KouRoute also matches the last path component. Never apply one
        # hierarchy's manual-net rule or width to an automatic sibling.
        for net in cfg["auto"]:
            if config.matches(net, cfg["manual"]) or any(
                    n != net and n in cfg["auto"] and config.matches(net, n) for n in widths):
                raise ValueError(f"ambiguous PFR short-name rule for {net}")
        options = dict(skip_nets=cfg["manual"], planes=cfg["planes"], grid_mm=cfg["grid_mm"],
                       net_rules=[{"nets": [n], "width": w} for n, w in widths.items() if n in cfg["auto"]])
        settings = dest.parent / "pfr.json"
        write(settings, options)
        cmd = [sys.executable, str(Path(__file__).resolve().parent), "route", str(self.start),
               "--keep-tracks", "--no-render", "-c", str(settings), "-o", str(dest)]
        with (dest.parent / "run.log").open("w") as log:
            return subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=False).returncode

    def step(self, name, mode, source):
        dest = self.path(name)
        stage = dict(name=name, parent=source.parent.name, accepted=False, violations=[])
        self.stages.append(stage)
        print(f"checking {name}", flush=True)
        began = time.monotonic()
        try:
            code = self.pfr(dest) if mode == "pfr" else krt.run(
                self.plugins, mode, source, dest, self.cfg, self.base.copper, self.args.timeout)
            stage["exit"] = code
            repair = False
            if mode == "route" and code in (0, 3):
                report = krt.read_report(dest.parent / "router.json")
                repair = code == 3 and krt.repairable(report, self.cfg["power"])
                policy = report.get("design_rules", {})
                if (policy.get("unsupported_rules") or policy.get("fab_tier_escalations") != 0 or
                        (policy.get("narrowed") and not repair)):
                    stage["violations"].append("KRT reports unsupported or relaxed rules")
                    return None
            if code and not repair:
                stage["violations"].append(f"router exited {code}, see run.log")
                return None
            if not self.evaluate(dest, stage, not repair):
                return None
            if repair:
                stage["violations"].append("KRT requested supply width repair")
            return dest
        except (ValueError, BoardError, OSError, drc.KiCadError, subprocess.TimeoutExpired) as exc:
            stage.update(accepted=False, violations=[str(exc)])
            return None
        finally:
            resources = dest.parent / "resources.json"
            if mode != "pfr" and resources.is_file():
                stage["resources"] = plan.read_json(resources)
            stage["elapsed_s"] = round(time.monotonic() - began, 3)

    def route(self):
        for name, mode in [("krt", "route")] + ([("pfr", "pfr")] if self.args.compare else []):
            parent = self.step(name, mode, self.start)
            if parent and mode == "route" and self.stages[-1]["exit"] == 3:
                parent = self.step("krt_rails", "rails", parent)
            if parent and self.cfg["smooth"]:
                self.step(name + "_smooth", "smooth", parent)

    def publish(self, chosen, best):
        # Publish the entire project together, without leaving a partial selected/ after a copy failure.
        with tempfile.TemporaryDirectory(dir=self.root) as td:
            staging = Path(td) / "selected"
            staging.mkdir()
            dest = staging / self.src.name
            self.restore(dest)
            shutil.copyfile(chosen, dest)
            if digest(dest) != best["pcb_sha256"]:
                raise ValueError("candidate changed after verification")
            for rel, expected in self.result["inputs"].items():
                if rel not in (self.src.name, self.src.with_suffix(".design-brief.json").name):
                    if digest(staging / rel) != expected:
                        raise ValueError(f"project input changed during copying: {rel}")
            self.verify_inputs()
            staging.rename(self.root / "selected")

    def run(self):
        self.prepare()
        self.verify_inputs()
        if self.args.prepare_only:
            self.result["status"] = "prepared"
            return 0
        if self.args.check_board or self.args.audit_only:
            path = self.start if self.args.audit_only else self.path("review")
            if self.args.check_board:
                shutil.copyfile(self.args.check_board, path)
                if digest(path) != self.result["review_sha256"]:
                    raise ValueError("review input changed while copying")
            stage = dict(name="audit" if self.args.audit_only else "review", accepted=False, violations=[])
            self.stages.append(stage)
            self.evaluate(path, stage, True)
            self.verify_inputs()
            self.result["status"] = "checked" if stage["accepted"] else "rejected"
            return 0 if stage["accepted"] else 1
        if self.args.compare and not any((Path(__file__).resolve().parents[1] / binary).is_file()
                                         for binary in ("pfr", "pfr.exe")):
            raise ValueError("build the optional comparison router with make pfr before --compare")
        if not self.args.krt:
            raise ValueError("set --krt or KRT_PCM to the KiCadRoutingTools PCM ZIP")
        with tempfile.TemporaryDirectory() as td:
            self.plugins = krt.unpack(self.args.krt, td)
            self.result["krt"] = dict(version=krt.VERSION, sha256=krt.SHA256)
            self.route()
        self.verify_inputs()
        best = select(self.stages)
        if best is None:
            self.result["status"] = "no_accepted_krt"
            return 1
        chosen = self.root / best["name"] / self.src.name
        self.publish(chosen, best)
        self.result.update(status="accepted", selected=best["name"])
        return 0


def execute(args):
    root = Path(args.out_dir).resolve()
    root.mkdir(parents=True, exist_ok=False)
    job = Job(args, root)
    try:
        return job.run()
    except (ValueError, BoardError, OSError, drc.KiCadError, ImportError) as exc:
        job.result["error"] = str(exc)
        print(exc, file=sys.stderr)
        return 2
    finally:
        write(root / "result.json", job.result)
        try:
            html_report.save(root, job.result, getattr(job, "cfg", None))
        except (OSError, ValueError, BoardError) as exc:
            job.result["report_error"] = str(exc)
            write(root / "result.json", job.result)
            print(f"could not render preview: {exc}", file=sys.stderr)
        print(job.result["status"], job.result["selected"], root / "result.json")
