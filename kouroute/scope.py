"""Propose sets of signal nets. Existing locked stubs stay on the board."""
import itertools
import math
from collections import Counter, defaultdict

from . import placement, regression
from .flight_audit import EPS, _gap, _shapes
from .reroute import grouped, indexed


def settings(board, data, audit=None):
    options = {"max_trials": 8, "max_nets": 3, "objective": "outside_mm", "placement": {}, "guards": {}}
    if not isinstance(data, dict) or set(data) - set(options) - {"eligible"}:
        raise ValueError("invalid revision policy or unknown option")
    options.update(data)
    if "eligible" not in data and audit:
        options["eligible"] = sorted({n for rule in audit.get("reference", []) for n in rule["nets"]})
    eligible = options.get("eligible")
    if (not isinstance(eligible, list) or not eligible or
            any(not isinstance(n, str) or not n.strip() for n in eligible)
            or len(set(eligible)) != len(eligible) or set(eligible) - set(board.nets())):
        raise ValueError("eligible must list distinct known signal nets")
    for key in ("max_trials", "max_nets"):
        if type(options[key]) is not int or options[key] < 1:
            raise ValueError(f"{key} must be a positive integer")
    if options["objective"] not in ("coverage", "vias", "outside_mm", "length_mm"):
        raise ValueError("expected coverage, vias, outside_mm or length_mm")
    placement.validate(options["placement"])
    regression.validate(board, options["guards"])
    options["guards"] = {"protect_pairs": True, **options["guards"]}
    if options["objective"] == "coverage" and not options["guards"].get("reference"):
        raise ValueError("coverage objective requires guards.reference")
    return options


def eligibility(raw, canonical, cfg, policy):
    """Read user locks before staging. KiCad must preserve track identities."""
    user, saved = indexed(raw), indexed(canonical)
    if user.keys() != saved.keys():
        raise ValueError("KiCad changed copper identifiers on input")
    groups = grouped(raw) | grouped(canonical)
    by_net = defaultdict(list)
    for uid, t in user.items():
        if t.net != saved[uid].net:
            raise ValueError("KiCad changed copper net assignments")
        by_net[t.net].append(t)
    guard = policy["guards"]
    reserved = set(cfg["power"]) | set(cfg["planes"]) | set(guard.get("separate_from", []))
    reserved.update(r["net"] for r in guard.get("reference", {}).values())
    reserved.update(r["net"] for r in cfg["audit"].get("reference", []))
    reserved.update(z.net for z in canonical.zones if not z.rule)
    reserved.update(n for _, n, shapes in canonical.drawings if shapes)
    permitted = set(policy["eligible"]) & set(cfg["auto"])
    pads = Counter(p.net for p in canonical.pads if p.net and p.polys and not p.npth)
    removable, protected = {}, {}
    for n in sorted(set(raw.nets()) | set(by_net)):
        traces = by_net.get(n, [])
        if not n:
            reason = "unassigned"
        elif n in cfg["manual"]:
            reason = "manual"
        elif n in reserved:
            reason = "power, plane, zone or protected copper"
        elif n not in permitted:
            reason = "outside allowlist"
        elif any(t.uid in groups for t in traces):
            reason = "group or tuning pattern"
        elif pads[n] < 2:
            reason = "fewer than two connected pads"
        elif not any(not t.node.flag("locked") and not t.via for t in traces):
            reason = "no unlocked trace"
        else:
            removable[n] = {t.uid for t in traces if not t.node.flag("locked")}
            continue
        protected[n or "(no net)"] = reason
    return removable, protected


def _offenders(board, names, opposite, minimum, kind=None):
    """Resolve one failed group minimum against its opposite set, one net at a time."""
    for net in names:
        distance, _ = _gap(_shapes(board, {net}, kind), opposite)
        if distance is not None and distance + EPS < minimum:
            yield net


def issues(audit, metrics, board=None):
    """Use structured measurements. Never infer a net name from a message."""
    problems = defaultdict(set)
    for n, required in audit.get("widths_mm", {}).items():
        value = metrics["widths_mm"][n]
        if value is None or value + EPS < required:
            problems[n].add("width")
    for rule, check in zip(audit.get("separation_mm", []), metrics["separation_mm"]):
        if check["min_mm"] is not None and check["min_mm"] + EPS < rule["min"]:
            for side, other in (("a", "b"), ("b", "a")):
                names = rule[side]
                if board is not None and len(names) > 1:
                    names = _offenders(board, names, _shapes(board, set(rule[other])), rule["min"])
                for n in names:
                    problems[n].add("separation")
    gap = metrics.get("via_pad_gap_mm")
    if gap is not None and "via_pad_gap_mm" in audit and gap + EPS < audit["via_pad_gap_mm"]:
        # Pads stay fixed. Only the nets carrying a nearby via can resolve this.
        names = [n for n, row in metrics["net_stats"].items() if row["vias"]]
        if board is not None:
            names = _offenders(board, names, _shapes(board, kind="smd"), audit["via_pad_gap_mm"], "via")
        for n in names:
            problems[n].add("via-pad gap")
    for rule, check in zip(audit.get("reference", []), metrics["reference"]):
        if not check:
            continue
        for n, detail in check["by_net"].items():
            percent = detail["percent"]
            if percent is None or percent + EPS < rule["min_percent"]:
                problems[n].add("coverage")
            if check["vias"] > rule["max_vias"] and detail["vias"]:
                problems[n].add("via count")
            surface = detail.get("plane")
            if surface:
                lim = surface.get("limiting") or {}
                if (surface["components"] != 1 or surface["uncovered_mm"] > EPS or
                        lim.get("slack_mm", 0) < -EPS or
                        (surface["min_margin_mm"] or 0) + EPS < rule.get("margin_mm", 0)):
                    problems[n].add("plane edge")
    return problems


def proposals(removable, place, audit, metrics, policy, board=None):
    flags = issues(audit, metrics, board)
    ranking = []
    for n, ids in removable.items():
        net, geom = metrics["net_stats"][n], place["nets"][n]
        ranking.append({"net": n, "reasons": sorted(flags[n]), "removable": len(ids),
                            "length_mm": net["length_mm"], "span_mm": geom["span_mm"], "vias": net["vias"],
                            "via_floor": geom["min_vias"]})
    ranking.sort(key=lambda r: (-len(r["reasons"]), -(r["vias"] - r["via_floor"]),
                                -(r["length_mm"] - r["span_mm"]), r["net"]))
    names = [r["net"] for r in ranking]
    size = min(policy["max_nets"], len(names))
    count = sum(math.comb(len(names), k) for k in range(1, size + 1))
    # Try implicated nets together first, then smaller sets and alternatives.
    implicated = [n for n in names if flags[n]]
    trials = []
    if 0 < len(implicated) <= size:
        trials.append(implicated)
    for k in range(1, size + 1):
        for nets in itertools.combinations(names, k):
            if len(trials) >= policy["max_trials"]:
                return ranking, trials, count
            if list(nets) != implicated:
                trials.append(list(nets))
    return ranking, trials, count
