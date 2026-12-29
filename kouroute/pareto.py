"""Compare checked KouRoute stages without editing the board, plan or selected/."""

import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

from .jsonio import unique


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(data):
    def bad(n):
        raise ValueError(f"invalid JSON number {n}")

    def real(n):
        value = float(n)
        return value if math.isfinite(value) else bad(n)

    return json.loads(
        data, object_pairs_hook=unique, parse_constant=bad, parse_float=real
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


def number(v):
    require(
        type(v) in (int, float) and math.isfinite(v) and v >= 0,
        f"invalid metric: {v!r}",
    )
    return v


def dominates(a, b):
    """Strict Pareto dominance for minimization; equal vectors are retained."""
    require(len(a) == len(b) and len(a) > 0, "objective dimension mismatch")
    return all(x <= y for x, y in zip(a, b)) and any(x < y for x, y in zip(a, b))


def front(rows, ids):
    vectors = {
        r["id"]: (
            round(number(r["outside_mm"]), 6),
            *(number(r["areas_mm2"][k]) for k in ids),
        )
        for r in rows
        if not r["exclusions"]
    }
    require(
        len(vectors) == sum(not r["exclusions"] for r in rows), "duplicate candidate"
    )
    order = sorted(vectors, key=lambda k: (vectors[k], k))
    by = {k: [j for j in order if dominates(vectors[j], vectors[k])] for k in order}
    return {
        "objectives": ["outside_mm"] + ["area_mm2:" + k for k in ids],
        "front": [k for k in order if not by[k]],
        "dominated_by": by,
    }


def signature(doc):
    name = doc["board"]
    require(
        name == Path(name).name and name.endswith(".kicad_pcb") and "\\" not in name,
        "invalid board name",
    )
    inputs = doc["inputs"]
    require(
        name in inputs and Path(name).with_suffix(".kicad_pro").name in inputs,
        "missing project hashes",
    )
    require(
        all(
            isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)
            for s in [*inputs.values(), doc["plan_sha256"]]
        ),
        "invalid input digest",
    )
    require(type(doc["with_schematic"]) is bool, "missing schematic mode")
    return {
        k: doc[k]
        for k in [
            "version",
            "kicad",
            "board",
            "inputs",
            "plan_sha256",
            "with_schematic",
        ]
    }


def collect(label, root, doc, stage, spec, ids):
    from .loopcheck import check

    name = stage["name"]
    op = doc["operation"]
    allowed = {
        "review": {"review"},
        "audit": {"audit"},
        "route": {"krt", "krt_rails", "krt_smooth"},
        "compare": {"krt", "krt_rails", "krt_smooth", "pfr", "pfr_smooth"},
    }
    require(name in allowed.get(op, set()), "unsupported stage or operation")
    cid = label + "/" + name
    flags = []
    metrics = stage.get("metrics", {})
    drc = stage.get("drc", {})
    output = {
        "id": cid,
        "operation": op,
        "was_selected": doc.get("selected") == name,
        "accepted": stage["accepted"],
        "violations": stage["violations"],
        "exclusions": flags,
        "warnings": drc.get("warnings"),
        "vias": metrics.get("vias"),
        "segments": metrics.get("segments"),
        "outside_mm": None,
        "total_mm": None,
        "areas_mm2": dict.fromkeys(ids),
        "loops": [],
        "pcb_sha256": stage.get("pcb_sha256"),
    }
    require(
        type(stage["accepted"]) is bool and isinstance(stage["violations"], list),
        "invalid stage outcome",
    )
    if name.startswith("pfr"):
        flags.append("comparison_only")
    if not stage["accepted"] or stage["violations"]:
        flags.append("rejected")
    if not stage["accepted"] and not stage.get("pcb_sha256"):
        return output
    if stage["accepted"]:
        require(
            doc["status"] in ("checked", "accepted", "no_accepted_krt"),
            f"{cid}: incomplete job",
        )
        fields = ["unconnected", "routing_errors", "other_errors", "excluded"]
        if doc["with_schematic"]:
            fields.append("parity")
        if any(type(drc.get(k)) is not int or drc[k] != 0 for k in fields) or drc.get(
            "parity", 0
        ):
            flags.append("drc")
    for k in ("outside_mm", "total_mm"):
        output[k] = number(metrics[k])
    folder = "start" if name == "audit" else name
    pcb = (root / folder / doc["board"]).read_bytes()
    require(
        digest(pcb) == stage["pcb_sha256"], f"{cid}: board changed since pipeline check"
    )
    code, measurement = check(pcb, spec)
    output["loops"] = measurement["loops"]
    for item in output["loops"]:
        output["areas_mm2"][item["id"]] = item["area_mm2"]
    if code == 2:
        flags.append("unresolved")
    if any(g["status"] == "exceeds" for g in output["loops"]):
        flags.append("area_limit")
    return output


def compare(spec, runs):
    try:
        from .loopcheck import validate_loop
    except ImportError as exc:
        raise ValueError(f"install requirements-pipeline.txt ({exc})") from exc

    config = read(spec)
    require(
        set(config) == {"layer", "loops"}
        and config["layer"] == "F.Cu"
        and isinstance(config["loops"], list),
        "expected layer F.Cu and a list of loops",
    )
    for entry in config["loops"]:
        validate_loop(entry)
    ids = [s["id"] for s in config["loops"]]
    require(
        ids
        and len(ids) == len(set(ids))
        and all(type(i) is str and i.strip() for i in ids),
        "invalid loop IDs",
    )
    rows = []
    common = None
    sources = {}
    for label, root in runs:
        require(
            re.fullmatch("[A-Za-z0-9_][A-Za-z0-9_.-]*", label) and label not in sources,
            "duplicate or invalid run label",
        )
        raw = (root / "result.json").read_bytes()
        doc = read(raw)
        sig = signature(doc)
        if common is None:
            common = sig
        require(
            sig == common,
            f"{label}: different base board, rules, plan, tool version or schematic mode",
        )
        require(
            doc["stages"]
            and doc["status"] in ("accepted", "checked", "rejected", "no_accepted_krt"),
            f"{label}: unfinished pipeline",
        )
        sources[label] = digest(raw)
        for stage in doc["stages"]:
            rows.append(collect(label, root, doc, stage, spec, ids))
    require(
        rows and len({r["id"] for r in rows}) == len(rows),
        "missing or duplicate candidates",
    )
    rows.sort(key=lambda r: r["id"])
    joint = front(rows, ids)
    for r in rows:
        n = r["id"]
        r["state"] = (
            "excluded"
            if r["exclusions"]
            else ("front" if n in joint["front"] else "dominated")
        )
        r["dominated_by"] = joint["dominated_by"].get(n, [])
    return dict(
        schema=1,
        base=common,
        loop_spec_sha256=digest(spec),
        results_sha256=sources,
        length_decimals=6,
        loops=ids,
        rows=rows,
        joint=joint,
        by_loop={i: front(rows, [i]) for i in ids},
    )


def save(result, out):
    from .pareto_view import render

    page = render([result])
    payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    out.mkdir(parents=True, exist_ok=False)
    (out / "pareto.json").write_text(payload + "\n", encoding="utf8")
    (out / "pareto.html").write_text(page, encoding="utf8")
    with (out / "pareto.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        keys = ["id", "state", "outside_mm", "total_mm", "warnings", "vias", "segments"]
        w.writerow(
            [
                *keys,
                *["area_mm2:" + i for i in result["loops"]],
                "dominated_by",
                "exclusions",
                "pcb_sha256",
            ]
        )
        for r in result["rows"]:
            w.writerow(
                [
                    *(r[k] for k in keys),
                    *(r["areas_mm2"][i] for i in result["loops"]),
                    "|".join(r["dominated_by"]),
                    "|".join(r["exclusions"]),
                    r["pcb_sha256"],
                ]
            )


def arguments(p):
    p.add_argument(
        "--loops", required=True, type=Path, help="one common loop definition JSON"
    )
    p.add_argument(
        "--out-dir",
        required=True,
        type=Path,
        help="new directory for JSON, CSV and HTML",
    )
    p.add_argument(
        "runs",
        nargs="+",
        metavar="LABEL=DIR",
        help="KouRoute pipeline output directories for the same project",
    )


def execute(args):
    try:
        runs = []
        for s in args.runs:
            label, sep, root = s.partition("=")
            require(sep and root, "expected LABEL=DIR")
            runs.append((label, Path(root)))
        result = compare(args.loops.read_bytes(), runs)
        save(result, args.out_dir)
        print("Pareto:", ", ".join(result["joint"]["front"]) or "(empty)")
        return 0 if result["joint"]["front"] else 1
    except (
        OSError,
        ImportError,
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        AttributeError,
        OverflowError,
    ) as exc:
        print(f"pareto: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
