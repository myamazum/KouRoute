"""Process boundary for the pinned KiCadRoutingTools PCM release. No plugin import."""
import hashlib
import importlib
import io
import os
import platform
import shutil
import sys
import zipfile
from pathlib import Path

from .jsonio import read_json
from .krt_process import run_process

VERSION = "0.25.1"
SHA256 = "53eece5dacd8d8613de4dcf5a5545d82ec09d3dc59d2790c8ff7a24fce601fbf"
PCM_SIZE = 14_941_205


def _dependency(name):
    try:
        return importlib.import_module(name)
    except (ImportError, OSError, ValueError) as exc:
        raise ValueError(f"cannot load {name}: {exc}. Install requirements-pipeline.txt") from exc


def check_geometry():
    """Require the vectorized geometry API and STRtree dwithin queries."""
    s = _dependency("shapely")
    if not s.__version__.startswith("2.") or getattr(s, "geos_version", ()) < (3, 10):
        raise ValueError("Shapely 2.x with GEOS >= 3.10 required. Install requirements-pipeline.txt")


def _platform():
    if (sys.platform, platform.machine()) != ("linux", "x86_64"):
        raise ValueError("KiCadRoutingTools integration requires Linux x86_64")


def check_router():
    """Check the Python dependencies used by the selected KRT commands."""
    _platform()
    check_geometry()
    _dependency("numpy")
    _dependency("scipy.spatial")


def check_archive(archive):
    """Return the very bytes that were verified, without running the plugin."""
    _platform()
    if not archive or not Path(archive).is_file():
        raise ValueError(f"KiCadRoutingTools PCM ZIP not found: {archive}")
    # Only one pinned file is accepted. Bound memory use on a mistaken input.
    with Path(archive).open("rb") as f:
        content = f.read(PCM_SIZE + 1)
    if hashlib.sha256(content).hexdigest() != SHA256:
        raise ValueError(f"expected KiCadRoutingTools PCM {VERSION} ({SHA256})")
    return content


def unpack(archive, dest):
    content = check_archive(archive)
    check_router()
    if Path(dest).exists() and any(Path(dest).iterdir()):
        raise ValueError("KRT extraction requires an empty temporary directory")
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        z.extractall(dest)
    plugins = Path(dest) / "plugins"
    rust = plugins / "rust_router"
    shutil.copyfile(rust / "grid_router-linux-x86_64.so", rust / "grid_router.so")
    return plugins


def _rule_key(entry):
    """KRT compares a rule by its sides, 12-digit gap and optional layer mode."""
    if isinstance(entry, dict):
        if (set(entry) - {"rule", "why", "requirement", "note", "context"}
                or entry.get("context") is not None and not isinstance(entry["context"], dict)):
            raise ValueError("invalid keep_away rule metadata")
        entry = entry.get("rule")
    if not isinstance(entry, str) or len(entry.split()) != 1 or ";" in entry:
        raise ValueError("keep_away expects one rule per entry")
    fields = entry.strip().split(":")
    adjacent = len(fields) == 4 and fields[-1].lower() == "adjacent"
    if len(fields) != 3 + adjacent or not fields[0].strip(",") or not fields[1].strip(","):
        raise ValueError(f"invalid keep_away rule: {entry!r}")
    gap = float(fields[2])
    if not 0 < gap <= 10:
        raise ValueError("KiCadRoutingTools keep_away gap must be positive and at most 10 mm")
    return fields[0], fields[1], format(gap, ".12g"), adjacent


def brief(source, policy):
    path = source.with_suffix(".design-brief.json")
    data = read_json(path) if path.exists() else {}
    if not isinstance(data, dict) or (data.get("keep_away") not in (None, "unknown")
                                     and not isinstance(data["keep_away"], list)):
        raise ValueError("invalid design brief or keep_away list")
    rules = data.setdefault("keep_away", [])
    if rules in (None, "unknown"):
        rules = []
    seen = {_rule_key(entry) for entry in rules}
    if len(seen) != len(rules):
        raise ValueError("duplicate keep_away rule in design brief")
    for rule in policy.get("separation_mm", []):
        if rule["min"] > 0:
            if any(";" in n or n.startswith("class=") for n in rule["a"] + rule["b"]):
                raise ValueError("literal net name conflicts with KRT keep_away syntax")
            spec = "{a}:{b}:{gap}".format(a=",".join(rule["a"]), b=",".join(rule["b"]), gap=rule["min"])
            key = _rule_key(spec)
            if key not in seen:
                rules.append(spec)
                seen.add(key)
    if rules:
        data["keep_away"] = rules
    return data


def read_report(path):
    """Validate the pinned route.py design-rule ledger before considering a repair."""
    report = read_json(path)
    rules = report.get("design_rules") if isinstance(report, dict) else None
    bad = "invalid KiCadRoutingTools design_rules report"
    if not isinstance(rules, dict) or rules.get("escalation_policy") != "off":
        raise ValueError(bad + ": expected escalation_policy off")
    if (any(type(rules.get(k)) is not int or rules[k] < 0 for k in ("count", "fab_tier_escalations"))
            or not isinstance(rules.get("unsupported_rules"), list)
            or not isinstance(rules.get("narrowed"), list)):
        raise ValueError(bad)
    total = 0
    for row in rules["narrowed"]:
        if (not isinstance(row, dict) or type(row.get("count")) is not int or row["count"] <= 0
                or not isinstance(row.get("kind"), str) or not row["kind"]):
            raise ValueError(bad + ": invalid narrowing")
        if row["kind"] == "track_width" and (
                not isinstance(row.get("net_name"), str) or not row["net_name"]
                or any(type(row.get(k)) not in (float, int) for k in ("requested", "delivered"))
                or not 0 < row["delivered"] < row["requested"] <= sys.float_info.max):
            raise ValueError(bad + ": invalid width reduction")
        total += row["count"]
    if total != rules["count"]:
        raise ValueError(bad + ": inconsistent narrowing count")
    return report


def repairable(summary, power):
    """Exit 3 is recoverable only for requested supply widths."""
    rules = summary.get("design_rules") if isinstance(summary, dict) else None
    if not isinstance(rules, dict):
        return False
    issues = rules.get("narrowed")
    return (type(rules.get("fab_tier_escalations")) is int and rules["fab_tier_escalations"] == 0
            and rules.get("unsupported_rules", []) == [] and isinstance(issues, list) and bool(issues)
            and all(isinstance(x, dict) and x.get("kind") == "track_width"
                    and x.get("net_name") in power for x in issues))


def arguments(plan, layers, mode):
    if mode == "smooth":
        return []
    rails = plan["power"]
    opts = ["--strict-sizes", "--no-fix-drc-settings", "--escalation", "off"]
    if rails:
        opts += ["--power-nets", *rails, "--power-nets-widths",
                 *(str(plan["audit"]["widths_mm"][n]) for n in rails)]
    costs = ["-1" if lay in plan["planes"].values() else "1" for lay in layers]
    opts += ["--nets", *plan["auto"], *("!" + name for name in plan["manual"]),
             "--layers", *layers, "--layer-costs", *costs,
             "--grid-step", str(plan["grid_mm"]), "--via-cost", str(plan["via_cost"]),
             "--same-net-pad-clearance", str(plan["audit"].get("via_pad_gap_mm", 0.05)),
             "--no-power-tap-neckdown"]
    return opts + (["--rails-only"] if mode == "rails" else ["--json-out", "router.json"])


def run(plugins, mode, source, dest, plan, layers, timeout):
    program = "pull_straight.py" if mode == "smooth" else "route.py"
    args = [sys.executable, str(plugins / "py_router" / program), str(source), dest.name,
            *arguments(plan, layers, mode)]
    # The subprocess runs in a new directory. Resolve relative import paths
    # against the caller and do not insert that output directory on sys.path.
    paths = [str(plugins / "rust_router")]
    paths.extend(os.path.abspath(p) for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p)
    env = dict(os.environ, KICAD_RIP_PREEXISTING="0", KICAD_FINALIZE_RIP="0",
               PYTHONPATH=os.pathsep.join(paths))
    with (dest.parent / "run.log").open("w") as log:
        return run_process(args, cwd=dest.parent, log=log, env=env, timeout=timeout)
