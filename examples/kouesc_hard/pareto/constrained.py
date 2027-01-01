"""DRC and electrothermal constraints before length/area/loss Pareto reduction.

Every row is a physical, refilled board. Do not discard dominated *partial*
routes before checking feasibility: distributing heat differently may matter.
"""

import argparse
import math
from hashlib import sha256
from pathlib import Path

from kouroute.current.__main__ import DEFAULT, extract
from kouroute.current.run import analyze, write as csv_write
from kouroute.current.front import Point, frontier
from .layout import SRC
from .three import read, write, route_data, rows, ROUTES, verify_board, Board
from .shunts import TARGETS, ROUTE_SETS, generate

PROFILES = ("rail", "linked", "fan")
BASE = "previous-mixed"


def validate(src):
    routes = route_data(src)
    verified = read(src / "verified.json")
    ref = Board(str(src / "area.kicad_pcb"))
    for name in ROUTES:
        f = src / (name + ".kicad_pcb")
        if (
            sha256(f.read_bytes()).hexdigest() != verified[name]["sha256"]
            or f.with_suffix(".kicad_pro").read_bytes()
            != SRC.with_suffix(".kicad_pro").read_bytes()
            or f.with_suffix(".kicad_dru").exists()
        ):
            raise ValueError("input identity or rules")
        verify_board(Board(str(f)), ref, routes[name], routes["area"], [])
    return routes, read(src / "layout/meta.json")


def pareto(records):
    return [
        q.choices[0]
        for q in frontier(
            Point(
                round(v["length_mm"] * 1e6),
                round(v["area_mm2"] * 1e6),
                round(v["mean_W"] * 1e9),
                (v["name"],),
            )
            for v in records
            if v["feasible"]
        )
    ]


def capacity(maxima, c):
    # Constant material coefficients, simultaneous scaling of all injections.
    terms = {
        "peak_A": ("via_limit_A", 1),
        "max_span_mV": ("via_drop_mV", 1),
        "max_loss_mW": ("barrel_loss_mW", 2),
        "via_rise_K": ("rise_K", 2),
        "mean_cu_mV": ("loop_drop_mV", 1),
        "max_rise_K": ("rise_K", 2),
    }
    return min(
        (c["test_A"] * (c[lim] / maxima[k]) ** (1 / p), k)
        for k, (lim, p) in terms.items()
        if maxima[k] > 0
    )


def summary(d, c):
    a = d / "audit"
    meta = read(d / "verified.json")
    checks = read(a / "constraints.json")
    run = read(a / "run.json")
    if (
        run["settings"] != c
        or checks["limits"] != c
        or checks["states"] != 1320
        or run["sha256"]["checked"]
        != sha256((d / "layout.kicad_pcb").read_bytes()).hexdigest()
    ):
        raise ValueError("different board, settings or incomplete audit")
    phases = {r["phase"]: r for r in rows(a, "phase")}
    if d.name != BASE and any(
        float(phases[k]["SH_effective"]) <= 1.001 for k in TARGETS
    ):
        raise ValueError("no second conducting path")
    stats = meta["stats"]
    dc = meta["drc"]
    if (
        len(meta["trunks"]) != 12
        or any(v["width_mm"] != 2 for v in meta["trunks"].values())
        or dc["unconnected"]
        or dc["routing_errors"]
        or dc["other_errors"]
    ):
        raise ValueError("geometric constraints")
    byvia = rows(a, "via_constraints")
    limit, reason = capacity(checks["maxima"], c)
    four = [r for r in rows(a, "states") if int(r["motors"]) == 4]
    if len(four) != 1296 or len(byvia) != checks["vias"]:
        raise ValueError("incomplete data")
    return dict(
        name=d.name,
        feasible=checks["feasible"],
        length_mm=stats["total_mm"],
        area_mm2=meta["0.025"],
        coarse_mm2=meta["0.05"],
        mean_W=checks["mean_W"],
        mean_drop_mV=math.fsum(float(r["mean_cu_mV"]) for r in four) / len(four),
        min_four_W=min(float(r["cu_W"]) for r in four),
        heat_budget_W=2 * checks["h"] * checks["area_mm2"] * 1e-6 * c["rise_K"],
        model_ceiling_A=limit,
        binding=reason,
        vias=stats["vias"],
        evaluated=checks["vias"],
        **checks["maxima"],
        **{"over_" + k: n for k, n in checks["violations"].items()},
        electrical_over=sum(
            bool(set(v["violations"].split()) - {"via_rise_K"}) for v in byvia
        ),
        shunt_peak_A=max(float(phases[k]["SH_peak_A"]) for k in TARGETS),
        unconnected=dc["unconnected"],
        errors=dc["routing_errors"] + dc["other_errors"],
        warnings=dc["warnings"]
    )


def report(root, c):
    entries = [summary(root / BASE, c)]
    certificates = {}
    for prof in PROFILES:
        data = []
        for setting in ROUTE_SETS:
            d = root / (prof + "-" + setting)
            entries.append(summary(d, c))
            # SH nets have fixed port current independent of any PH bridge choice.
            data.append(
                {
                    (r["net"], r["x_mm"], r["y_mm"]): float(r["peak_A"])
                    for r in rows(d / "audit", "via_constraints")
                    if "/SH_" in r["net"]
                }
            )
        if any(
            v.keys() != data[0].keys()
            or any(abs(v[k] - i) > 1e-5 for k, i in data[0].items())
            for v in data
        ):
            raise ValueError("phase bridge changed shunt currents")
        key = max(data[0], key=data[0].get)
        amps = data[0][key]
        if amps > c["via_limit_A"] + 1e-5:
            certificates[prof] = dict(
                via=key,
                peak_A=amps,
                limit_A=c["via_limit_A"],
                excluded_route_labels=len(ROUTES) ** 12,
            )
    options = entries[1:]
    front = pareto(options)
    if certificates and any(
        v["feasible"] and v["name"].split("-")[0] in certificates for v in options
    ):
        raise ValueError("inconsistent certificate")
    scaled = pareto([{**v, "feasible": v["model_ceiling_A"] >= 2} for v in options])
    result = dict(
        status="MODEL_FEASIBLE" if front else "NO_FEASIBLE_CANDIDATE",
        front=front,
        evaluated=[v["name"] for v in options],
        baseline=BASE,
        settings=c,
        route_sets=ROUTE_SETS,
        fixed_shunt_exclusions=certificates,
        scaled_2A_front=scaled,
    )
    csv_write(root / "comparison.csv", entries)
    write(root / "result.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--config", type=Path, default=DEFAULT)
    args = p.parse_args()
    if not __debug__:
        p.error("enable assertions")
    src = args.source.resolve()
    routes, meta = validate(src)
    c = read(args.config)
    if not math.isfinite(c["via_limit_A"]) or c["via_limit_A"] <= 0:
        p.error("invalid via_limit_A")
    root = args.out_dir.resolve()
    root.mkdir(parents=True)
    for prof in ("previous",) + PROFILES:
        for setting in (("mixed",) if prof == "previous" else ROUTE_SETS):
            d = root / (prof + "-" + setting)
            generate(src, d, prof, setting, routes, meta)
            b = extract(d / "layout.kicad_pcb", d / "geometry.json.gz")
            opt = argparse.Namespace(
                config=str(args.config),
                out=str(d / "audit"),
                uniform=False,
                plane=0.05,
                fine=0.025,
                all_states=True,
            )
            analyze(opt, {"checked": b})
    result = report(root, c)
    print(result["status"], result["front"])
    return 0 if result["front"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
