"""Jointly select a via layout and twelve phase routes at fixed placement."""

import argparse, csv, json, math, uuid
import shapely as s
from collections import Counter
from pathlib import Path
from itertools import pairwise
from kouroute.board import Board, Track
from kouroute.current.front import Point, frontier, product_front
from kouroute.current.model import PH
from kouroute.current.__main__ import audit, DEFAULT
from .arrays import augment, PROFILES
from .compare import check, signature, write
from .measure import loops, pt, polygon_metrics, width, board_stats
from .layout import SRC, trunks
from .verify import loc

ROUTES = ("reference", "balanced", "area")
FIXED = {k: v for m in range(1, 5) for k, v in trunks(m).items()}


def read(path):
    return json.loads(path.read_text())


def rows(folder, key):
    with (folder / (key + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def route_data(src):
    return {
        label: {
            k: [pt(x) for x in record["variable"]]
            for k, record in read(src / (label + ".json"))["loops"].items()
        }
        for label in ROUTES
    }


def score(d, label):
    # Each phase sources and sinks for 1/3 of the equal-weight four-motor states.
    amps = read(d / "run.json")["settings"]["test_A"]
    return {
        r["phase"]: (float(r["HT_mohm"]) + float(r["TL_mohm"])) * amps**2 / 3000
        for r in rows(d, "phase")
        if r["board"] == label
    }


def mean(d, label):
    states = [
        float(r["cu_W"])
        for r in rows(d, "states")
        if r["board"] == label and int(r["motors"]) == 4
    ]
    if len(states) != 1296:
        raise ValueError("incomplete state sweep")
    return math.fsum(states) / len(states)


def phase_net(p):
    return f"/Cell_M{p[0]}/PH_{p[1]}"


def choose(routes, phases, profiles):
    all_points = []
    counts = {}
    for name, (length, watts, measures) in profiles.items():
        groups = []
        for p in PH:
            n = phase_net(p)
            tail = [pt(x) for x in measures[n]["tail"]]
            options = []
            for label in ROUTES:
                path = routes[label][n]
                if path[0] != tail[-1] or path[-1] != tail[0]:
                    raise ValueError(n)
                area = polygon_metrics(path + tail)["area_mm2"]
                options.append(
                    Point(
                        round(sum(math.dist(a, b) for a, b in pairwise(path)) * 1e6),
                        round(area * 1e6),
                        round(phases[label][p] * 1e9),
                        (label,),
                    )
                )
            groups.append(options)
        # The measured anchor is the all-area board for this particular via layout.
        fixed = Point(
            round(length * 1e6) - sum(g[-1][0] for g in groups),
            0,
            round(watts * 1e9) - sum(g[-1][2] for g in groups),
            (name,),
        )
        pf = product_front(fixed, groups)
        counts[name] = dict(
            combinations=math.prod(len({o[:3] for o in g}) for g in groups),
            front=len(pf),
        )
        all_points.extend(pf)
    return frontier(all_points), counts


def bridges(b, paths, remove=False):
    keep = []
    keys = {(n, pt(a), pt(c)) for n, path in paths.items() for a, c in pairwise(path)}
    for t in b.tracks:
        if (
            t.size == 0.5
            and t.layer == "F.Cu"
            and len(t.pts) == 2
            and (t.net, *map(pt, t.pts)) in keys
        ):
            keys.remove((t.net, *map(pt, t.pts)))
        else:
            keep.append(t)
    if keys:
        raise ValueError(f"missing bridge segments: {keys}")
    if remove:
        b.tracks = keep
    return Counter(map(signature, keep))


def verify_board(b, origin, paths, oldpaths, added):
    if (
        loc(b) != loc(origin)
        or b.outlines != origin.outlines
        or b.copper != origin.copper
    ):
        raise ValueError("changed placement, outline or stack")
    expected = bridges(origin, oldpaths)
    for t in added:
        expected[signature(t)] += 1
    if bridges(b, paths) != expected:
        raise ValueError("unexpected copper")
    w = width(b, FIXED)
    if (
        len(w) != 12
        or min(t["hole_gap_mm"] for t in w.values()) < 0
        or min(t["npth_gap_mm"] for t in w.values()) < 1
    ):
        raise ValueError("trunk violation")
    return w


def materialize(src, folder, name, choices, routes, meta):
    folder.mkdir(parents=True)
    origin = Board(str(src / "area.kicad_pcb"))
    b = Board(str(src / "area.kicad_pcb"))
    additions = augment(b, name)
    added = b.tracks[len(origin.tracks) :]
    # The same via mask must be feasible for every route considered with it.
    # No new top-side traces are allowed. Use a conservative centreline gap.
    sites = [s.Point(t.pts[0]) for t in added if t.via]
    if any(t.layer == "F.Cu" for t in added) or (
        sites
        and any(
            min(s.distance(s.LineString(line), sites)) < 0.59
            for assignment in routes.values()
            for line in assignment.values()
        )
    ):
        raise ValueError("via profile overlaps a switching corridor")
    paths = {
        phase_net(p): routes[label][phase_net(p)]
        for p, label in zip(PH, choices, strict=True)
    }
    bridges(b, routes["area"], True)
    for n, path in paths.items():
        for a, c in pairwise(path):
            b.tracks.append(
                Track(
                    n,
                    [a, c],
                    0.5,
                    "F.Cu",
                    uid=str(uuid.uuid5(uuid.NAMESPACE_URL, repr((n, a, c)))),
                )
            )
    b, summary = check(b, folder, "layout")
    write(folder / "additions.json", additions)
    if (
        any(summary[k] for k in ["routing_errors", "other_errors", "unconnected"])
        or summary["types"] != read(src / "area.json")["drc"]["types"]
    ):
        raise ValueError(f"DRC rejected {name}: {summary}")
    w = verify_board(b, origin, paths, routes["area"], added)
    result = dict(
        drc=summary, trunks=w, stats=board_stats(b), profile=name, choices=choices
    )
    for pitch in [0.05, 0.025]:
        data = loops(b, meta, paths, pitch)
        write(folder / f"loops{pitch}.json", data)
        result[str(pitch)] = sum(t["area_mm2"] for t in data.values())
    write(folder / "verified.json", result)
    return result


def report(root, routes, phases, profiles, coarse):
    front, counts = choose(routes, phases, profiles)
    fine_limit = sum(t["area_mm2"] for t in profiles["base"][2].values())
    coarse_limit = sum(t["area_mm2"] for t in coarse["base"].values())

    def format_point(x):
        name, *labels = x.choices
        cross = sum(
            polygon_metrics(
                routes[l][phase_net(p)]
                + [pt(t) for t in coarse[name][phase_net(p)]["tail"]]
            )["area_mm2"]
            for p, l in zip(PH, labels)
        )
        return dict(
            profile=name,
            choices=labels,
            length_mm=x[0] * 1e-6,
            area_mm2=x[1] * 1e-6,
            coarse_mm2=cross,
            mean_W=x[2] * 1e-9,
        )

    points = list(map(format_point, front))
    write(root / "front.json", dict(phases=PH, counts=counts, front=points))
    with (root / "front.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["profile", "length_mm", "area_mm2", "coarse_mm2", "mean_W"] + PH)
        for q in points:
            w.writerow(
                [
                    q[k]
                    for k in (
                        "profile",
                        "length_mm",
                        "area_mm2",
                        "coarse_mm2",
                        "mean_W",
                    )
                ]
                + q["choices"]
            )
    # Policy for highlighting one point, not a weighted optimization objective.
    ok = [
        q
        for q in points
        if q["area_mm2"] <= fine_limit + 0.000007
        and q["coarse_mm2"] <= coarse_limit + 1e-7
    ]
    if not ok:
        raise ValueError("No frontier point within both reference area limits")
    return min(ok, key=lambda q: (q["mean_W"], q["length_mm"]))


def finish(src, root, routes, meta, choice, config):
    d = root / "candidate"
    info = materialize(src, d, choice["profile"], choice["choices"], routes, meta)
    audit(d / "layout.kicad_pcb", d / "audit", config)
    actual = mean(d / "audit", "checked")
    if (
        abs(actual - choice["mean_W"]) > 1e-6
        or abs(info["stats"]["total_mm"] - choice["length_mm"]) > 2e-5
        or abs(info["0.025"] - choice["area_mm2"]) > 7e-6
        or abs(info["0.05"] - choice["coarse_mm2"]) > 1e-6
    ):
        raise ValueError(("factorization did not reproduce", actual, choice))
    write(
        root / "result.json",
        dict(status="MODEL_ONLY", choice=choice, verified_mean_W=actual),
    )
    print("MODEL_ONLY", choice, actual)


def main():
    from kouroute.current.__main__ import extract
    from kouroute.current.run import analyze
    from hashlib import sha256

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="verified KouESC Pareto example output"
    )
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    args = parser.parse_args()
    if not __debug__:
        parser.error("geometry assertions require Python without -O")
    src = args.source.resolve()
    root = args.out_dir.resolve()
    root.mkdir(parents=True)
    routes = route_data(src)
    meta = read(src / "layout/meta.json")
    verified = read(src / "verified.json")
    ref = Board(str(src / "area.kicad_pcb"))
    geometries = {}
    for label in ROUTES:
        pcb = src / (label + ".kicad_pcb")
        if (
            sha256(pcb.read_bytes()).hexdigest() != verified[label]["sha256"]
            or pcb.with_suffix(".kicad_pro").read_bytes()
            != SRC.with_suffix(".kicad_pro").read_bytes()
            or pcb.with_suffix(".kicad_dru").exists()
        ):
            raise ValueError("unexpected input board or rules")
        verify_board(Board(str(pcb)), ref, routes[label], routes["area"], [])
        geometries[label] = extract(pcb, root / (label + ".json.gz"))

    def solve(folder, items):
        opts = argparse.Namespace(
            config=str(args.config),
            out=str(folder),
            uniform=False,
            plane=0.05,
            fine=0.025,
        )
        analyze(opts, items)

    solve(root / "before", geometries)
    phases = {n: score(root / "before", n) for n in ROUTES}
    profiles = {}
    coarse = {}
    for name in PROFILES:
        folder = root / name
        info = materialize(src, folder, name, ["area"] * 12, routes, meta)
        if name == "base":
            watts = mean(root / "before", "area")
        else:
            data = extract(folder / "layout.kicad_pcb", folder / "geometry.json.gz")
            solve(folder / "audit", {name: data})
            if any(
                abs(v - phases["area"][p]) > 1e-8
                for p, v in score(folder / "audit", name).items()
            ):
                raise ValueError("via changes coupled to a phase trace")
            watts = mean(folder / "audit", name)
        profiles[name] = (
            info["stats"]["total_mm"],
            watts,
            read(folder / "loops0.025.json"),
        )
        coarse[name] = read(folder / "loops0.05.json")
    choice = report(root, routes, phases, profiles, coarse)
    finish(src, root, routes, meta, choice, args.config)


if __name__ == "__main__":
    main()
