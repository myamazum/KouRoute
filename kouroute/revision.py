"""Constrained rerouting of connected boards. All trials start from the same input."""
import copy
import math
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

from . import __version__, drc, krt, partial, placement, plan, regression, scope
from .board import BoardError
from .flight_audit import EPS
from .pipeline import Job, digest, drc_check, read_board, write


def changed_nets(a, b):
    """Count physical differences independently of order, UUIDs and staging locks."""
    left, right = (Counter(map(plan._signature, board.tracks)) for board in (a, b))
    return sorted({item[0] for diff in (left - right, right - left) for item in diff})


def lost_locks(original, candidate):
    """Check identities before introducing any temporary locks in a review."""
    pinned = {t.uid for t in original.tracks if t.node.flag("locked")}
    current = scope.indexed(candidate)
    return {uid for uid in pinned if uid not in current or not current[uid].node.flag("locked")}


def improvement(baseline, stage, objective):
    if objective == "coverage":
        nets = stage["comparison"]["nets"].values()

        def coverage(key):
            rows = [n[key] for n in nets]
            if any(r["coverage_percent"] is None for r in rows):
                return None
            return (math.fsum(r["coverage_percent"] * r["length_mm"] for r in rows)
                    / math.fsum(r["length_mm"] for r in rows))

        before, after = coverage("before"), coverage("after")
        return None if None in (before, after) else after - before
    field = "total_mm" if objective == "length_mm" else objective
    return baseline["metrics"][field] - stage["metrics"][field]


def select(stages):
    """First minimize the scope opened up, then optimize within this size."""
    def score(s):
        m = s["metrics"]
        return (len(s["scope"]), -round(s["improvement"], 9), s["removed"],
                m["vias"], round(m["outside_mm"], 6), s["id"])

    return min((s for s in stages if s["accepted"] and (s["name"].startswith("krt") or s["name"] == "partial")),
               key=score, default=None)


class Revision(Job):
    def __init__(self, args, root):
        # Baseline is a normal audit, without adding zones or changing the project.
        options = copy.copy(args)
        options.audit_only, options.prepare_only = True, False
        super().__init__(options, root)
        self.result["operation"] = "revise"
        self.policy_path = Path(args.policy)
        self.partial = getattr(args, "partial", False)
        self.patches = {}

    def verify_inputs(self):
        super().verify_inputs()
        if digest(self.policy_path) != self.result["policy_sha256"]:
            raise ValueError("revision policy changed during execution")

    def diagnose(self):
        r = self.result
        r["policy_sha256"] = digest(self.policy_path)
        self.prepare()
        self.raw = read_board(self.src)
        self.policy = p = scope.settings(self.raw, plan.read_json(self.policy_path), self.cfg["audit"])
        write(self.root / "policy.json", p)
        self.verify_inputs()
        r["placement"] = placement.assess(self.raw, p["placement"])
        before = r["baseline"] = {"name": "audit"}
        self.evaluate(self.start, before, True)
        self.removable, protected = scope.eligibility(self.raw, self.base, self.cfg, p)
        ranking, proposals, count = scope.proposals(
            self.removable, r["placement"], self.cfg["audit"], before["metrics"], p, board=self.base)
        r.update(eligible=sorted(self.removable), protected=protected, ranking=ranking,
                 scopes=proposals, scope_count=count, objective=p["objective"],
                 search_complete=False, changed=[], input_items=len(self.base.tracks))
        if r["placement"]["violations"] or any(r["before"][k] for k in (
                "unconnected", "routing_errors", "other_errors", "excluded")):
            r.update(status="blocked", error="resolve placement or KiCad violations before rerouting")
            return False
        self.guard = dict(p["guards"])
        # Check all eligible nets even when only one is changed. Repouring can
        # affect the reference of stationary traces on either face.
        self.guard["watch"] = sorted(set(self.guard.get("watch", [])) | set(self.removable))
        if self.removable:
            check = regression.compare(self.base, self.base, [], self.guard)
            if check["violations"]:
                raise ValueError("cannot establish baseline: " + ", ".join(check["violations"]))
            r["monitored"] = self.guard["watch"]
        return True

    def solve_intervals(self):
        """Local proposals never imply permission to remove an entire net."""
        r = self.result
        r["partial"] = True
        r["intervals"] = self.patches
        r["unresolved"] = {}
        requested = set().union(*r["scopes"])
        if self.args.check_board:
            requested = set(changed_nets(self.base, read_board(Path(self.args.check_board))))
        for net in sorted(requested.intersection(self.removable)):
            self.verify_inputs()
            candidates = partial.propose(self.base, net, self.removable[net], self.cfg, self.guard)
            if candidates:
                self.patches[net] = candidates
            else:
                r["unresolved"][net] = "no eligible interval or feasible improvement"
        self.removable = {n: {uid for p in paths for uid in p["removed"]}
                          for n, paths in self.patches.items()}
        r["scopes"] = [ns for ns in r["scopes"] if set(ns) <= self.removable.keys()]
        self.verify_inputs()

    def intervals(self, names):
        return [p for n in names for p in self.patches[n]]

    def local_route(self, job, names):
        patches = self.intervals(names)
        dest = job.path("partial")
        candidate = copy.copy(job.base)
        candidate.tracks = [*job.base.tracks, *partial.additions(patches)]
        candidate.save(str(dest))
        stage = {"name": "partial", "parent": "start", "accepted": False, "violations": []}
        job.evaluate(dest, stage, True)
        job.stages.append(stage)

    def editable_copy(self, names):
        """Leave every route in place. Only release permissible items of proposal 1."""
        editable = set().union(*(self.removable[n] for n in names))
        dest = self.path("edit")
        self.restore(dest)
        plan.lock(self.raw, dest, editable=editable)
        saved = read_board(dest)
        if (changed_nets(self.raw, saved) or scope.indexed(saved).keys() != scope.indexed(self.raw).keys()
                or {t.uid for t in saved.tracks if not t.node.flag("locked")} != editable):
            raise ValueError("unexpected edit mask")
        self.verify_inputs()
        self.result.update(editable=names, editable_items=len(editable), edit_sha256=digest(dest),
                           fixed=len(saved.tracks) - len(editable))

    def trial(self, number, names):
        """Make a fresh locked copy, removing only pre-approved item IDs."""
        child = copy.copy(self)
        child.root = self.root / f"{number:02d}"
        child.root.mkdir()
        child.stages = []
        allowed = set(names)
        removed = set().union(*(self.removable[n] for n in names))
        subset = copy.copy(self.base)
        subset.tracks = [t for t in subset.tracks if t.uid not in removed]
        if len(self.base.tracks) - len(subset.tracks) != len(removed):
            raise ValueError("incomplete withdrawal of eligible copper")
        manual = {t.net for t in subset.tracks if t.net} - allowed - set(self.cfg["power"])
        child.cfg = dict(self.cfg, manual=sorted(manual), auto=sorted(set(self.base.nets()) - manual))
        plan.check(child.cfg, subset)
        child.start = child.path("start")
        child.brief = krt.brief(self.src, child.cfg["audit"])
        child.restore(child.start)
        subset.save(str(child.start))
        write(child.root / "plan.json", child.cfg)
        write(child.root / "scope.json", {"nets": names, "removed": sorted(removed)})
        counts = drc_check(self.tool, child.start, self.args.with_schematic)
        if any(counts.get(k) for k in ("routing_errors", "other_errors", "excluded", "parity")):
            raise ValueError("invalid KiCad state after withdrawing candidate traces")
        child.base = read_board(child.start)
        if (len(child.base.tracks) != len(subset.tracks) or
                plan.invariant(subset, child.base, dict(child.cfg, auto=[]))):
            raise ValueError("retained copper or board data changed in trial preparation")
        child.restore(child.start)
        return child, removed

    def assess_stage(self, job, names, removed, stage):
        stage.update(id=f"{job.root.name}/{stage['name']}", scope=names, removed=len(removed))
        self.stages.append(stage)
        if "pcb_sha256" not in stage:
            return
        pcb = job.root / stage["name"] / self.src.name
        candidate = read_board(pcb)
        if digest(pcb) != stage["pcb_sha256"]:
            raise ValueError("trial board changed after checking")
        errors = stage["violations"]
        # Normal routing may allow additions to untracked or supply nets.
        # They are outside the rerouting scope and must remain unchanged.
        errors.extend(plan.invariant(job.base, candidate, dict(job.cfg, auto=names)))
        if self.partial:
            errors.extend(partial.verify(self.base, candidate, self.intervals(names)))
        if lost_locks(self.raw, candidate):
            errors.append("an original track or via lock was lost")
        grouped = scope.grouped(self.base) | {t.uid for t in self.raw.tracks if t.node.flag("locked")}
        if grouped:
            pinned = scope.indexed(candidate)
            if any(t.uid not in pinned or plan._signature(t) != plan._signature(pinned[t.uid])
                   for t in self.base.tracks if t.uid in grouped):
                errors.append("grouped or locked copper identity changed")
        stage["changed"] = changed_nets(self.base, candidate)
        if set(stage["changed"]) - set(names):
            errors.append("copper outside the trial scope changed")
        if not stage["changed"]:
            errors.append("identical routing")
        before = self.result["baseline"]
        if Counter(stage["drc"]["types"]) - Counter(before["drc"]["types"]):
            errors.append("new or more frequent KiCad findings")
        check = regression.compare(self.base, candidate, names, self.guard)
        stage["comparison"] = check["metrics"]
        errors.extend(check["violations"])
        gain = stage["improvement"] = improvement(before, stage, self.policy["objective"])
        if gain is None or (before["accepted"] and gain <= EPS):
            errors.append("no improvement over the compliant input")
        stage["violations"] = list(dict.fromkeys(errors))
        stage["accepted"] = stage["accepted"] and not errors

    def review(self):
        review = Path(self.args.check_board)
        submitted = read_board(review)
        if lost_locks(self.raw, submitted):
            self.result.update(status="rejected", error="an original track or via lock was lost")
            return 1
        names = changed_nets(self.base, submitted)
        if not names or set(names) - set(self.removable) or len(names) > self.policy["max_nets"]:
            self.result.update(status="rejected", error=f"empty or forbidden scope: {names}")
            return 1
        job, removed = self.trial(1, names)
        dest = job.path("review")
        shutil.copyfile(review, dest)
        if digest(dest) != self.result["review_sha256"]:
            raise ValueError("review copy changed")
        # A designer may have left some of the proposed nets untouched.
        # Freeze those in the verification copy, having checked user locks.
        copied = read_board(dest)
        plan.lock(copied, dest, editable={t.uid for t in copied.tracks if t.net in names})
        stage = {"name": "review"}
        job.evaluate(dest, stage, True)
        self.assess_stage(job, names, removed, stage)
        self.verify_inputs()
        self.result.update(status="checked" if stage["accepted"] else "rejected",
                           reviewed=names, fixed=len(job.base.tracks))
        return 0 if stage["accepted"] else 1

    def run(self):
        if not self.diagnose():
            return 1
        r = self.result
        if self.partial:
            self.solve_intervals()
        if self.args.plan_only:
            if r["scopes"]:
                self.editable_copy(r["scopes"][0])
            r["status"] = "planned"
            return 0
        if self.args.check_board:
            return self.review()
        if r["scopes"]:
            external = not self.partial or self.args.compare
            if external and not self.args.krt:
                raise ValueError("set --krt or KRT_PCM to the KiCadRoutingTools PCM ZIP")
            if self.args.compare and not (Path(__file__).resolve().parents[1] / "pfr").is_file():
                raise ValueError("build the comparison router with make pfr")
            with tempfile.TemporaryDirectory() as td:
                if external:
                    self.plugins = krt.unpack(self.args.krt, td)
                    r["krt"] = {"version": krt.VERSION, "sha256": krt.SHA256}
                for number, names in enumerate(r["scopes"], 1):
                    print(f"trial {number} {names}", flush=True)
                    self.verify_inputs()
                    job, removed = self.trial(number, names)
                    if self.partial:
                        self.local_route(job, names)
                    if external:
                        job.route()
                    for stage in job.stages:
                        self.assess_stage(job, names, removed, stage)
                    write(job.root / "stages.json", job.stages)
        self.verify_inputs()
        r["search_complete"] = (not self.partial and len(r["scopes"]) == r["scope_count"] and
                                all("metrics" in s for s in self.stages if s["name"] == "krt"))
        best = select(self.stages)
        if not best:
            if not self.partial and self.stages and not any("metrics" in s and s["name"].startswith("krt") for s in self.stages):
                raise ValueError("no KRT trial could be evaluated")
            r["status"] = "kept" if r["baseline"]["accepted"] else "no_solution"
            return 0 if r["status"] == "kept" else 1
        self.brief = krt.brief(self.src, self.cfg["audit"])
        self.publish(self.root / best["id"] / self.src.name, best)
        r.update(status="selected", selected=best["id"], changed=best["changed"],
                 fixed=r["input_items"] - best["removed"])
        return 0


def execute(args):
    root = Path(args.out_dir).resolve()
    try:
        root.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 2
    raw = None
    result = {"version": __version__, "operation": args.cmd, "board": Path(args.board).name, "status": "failed", "selected": None, "stages": []}
    try:
        if args.cmd == "revise":
            job = Revision(args, root)
            result = job.result
            code = job.run()
            raw = job.raw
            return code
        source = Path(args.board)
        if source.suffix != ".kicad_pcb":
            raise ValueError("expected a .kicad_pcb")
        result["pcb_sha256"] = digest(source)
        raw = read_board(source)
        rules = plan.read_json(Path(args.config)) if args.config else {}
        placement.validate(rules)
        result["placement"] = placement.assess(raw, rules)
        if digest(source) != result["pcb_sha256"]:
            raise ValueError("board changed during placement assessment")
        write(root / "rules.json", rules)
        result["status"] = "blocked" if result["placement"]["violations"] else "assessed"
        return 1 if result["status"] == "blocked" else 0
    except (ValueError, BoardError, OSError, drc.KiCadError, ImportError, OverflowError) as exc:
        result.update(status="failed", error=str(exc))
        print(exc, file=sys.stderr)
        return 2
    finally:
        write(root / "result.json", result)
        try:
            from . import revision_report
            revision_report.save(root, result, raw)
        except (OSError, ValueError, BoardError, ImportError) as exc:
            result["report_error"] = str(exc)
            write(root / "result.json", result)
        print(result["status"], result["selected"], root / "result.json")
