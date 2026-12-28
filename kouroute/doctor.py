"""Check dependencies for one workflow without opening a board or running a router."""
import json
import os
from pathlib import Path
import platform
import sys

from . import drc, krt

# Keep optional checks out of the built-in router and out of --help.
PROFILES = {
    "pipeline": ("numpy", "geometry", "kicad10", "router", "archive"),
    "audit": ("numpy", "geometry", "kicad10"),
    "place": ("numpy", "pfr", "kpl"),
    "route": ("numpy", "kicad", "pfr"),
    "reference": ("geometry",),
    "verify": ("numpy", "geometry", "kicad10", "router", "archive", "pfr", "kpl"),
}


def register(sub):
    parser = sub.add_parser("doctor", help="check the local environment without opening a board")
    parser.add_argument("--profile", choices=PROFILES, default="pipeline",
                        help="workflow to check (default: pipeline, verify includes the built router)")
    parser.add_argument("--krt", default=os.environ.get("KRT_PCM"), help="PCM archive, overrides KRT_PCM")
    parser.add_argument("--json", action="store_true", help="print a machine-readable report")


def _probe(key, archive):
    if key == "numpy":
        import numpy
        return numpy.__version__
    if key == "geometry":
        krt.check_geometry()
        import shapely
        return f"Shapely {shapely.__version__}, GEOS {shapely.geos_version_string}"
    if key in ("kicad10", "kicad"):
        tool = drc.KiCad()
        if key == "kicad10" and (tool.kind != "cli" or not tool.version.startswith("10.")):
            raise ValueError(f"set KICAD_CLI to KiCad CLI 10.x (found {tool.kind} {tool.version})")
        return f"{tool.kind} {tool.version}"
    if key == "router":
        krt.check_router()
        import scipy
        return f"{sys.platform} {platform.machine()}, SciPy {scipy.__version__}"
    if key == "archive":
        if not archive:
            raise ValueError(f"set KRT_PCM or --krt to the KiCadRoutingTools {krt.VERSION} PCM ZIP")
        krt.check_archive(Path(archive))
        return f"KiCadRoutingTools {krt.VERSION}, SHA-256 {krt.SHA256}"
    if key in ("pfr", "kpl"):
        root = Path(__file__).resolve().parents[1]
        for name in (key, key + ".exe"):
            path = root / name
            if path.is_file() and os.access(path, os.X_OK):
                return name
        raise ValueError(f"run make {key} in the KouRoute checkout")
    raise ValueError(f"unknown dependency: {key}")


def run(args):
    checks = []
    for key in PROFILES[args.profile]:
        try:
            detail = _probe(key, args.krt)
        except (ImportError, OSError, ValueError, drc.KiCadError) as exc:
            checks.append(dict(name=key, ok=False, detail=str(exc)))
        else:
            checks.append(dict(name=key, ok=True, detail=detail))
    passed = all(check["ok"] for check in checks)
    report = dict(profile=args.profile, python=platform.python_version(), ok=passed, checks=checks)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"KouRoute {args.profile} dependencies (Python {report['python']})")
        for check in checks:
            status = "OK" if check["ok"] else "FAIL"
            print(f"  {status} {check['name']}: {check['detail']}")
    return 0 if passed else 2
