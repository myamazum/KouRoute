"""Independent checks on the saved boards and a finer plane grid."""

import csv
import json
import shutil
from collections import Counter
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

import shapely as s

from kouroute import drc, place
from kouroute.board import Board

from .compare import signature, validate, write
from .layout import SRC
from .measure import loops, pt


def read(p):
    return json.loads(p.read_text())


def loc(b):
    return sorted(
        (p.ref, round(p.x, 6), round(p.y, 6), round(p.a % 360, 6), p.side)
        for p in place.parts(b)
    )


def verify(d, meta, trunks):
    core = Board(str(d / "layout/core.kicad_pcb"))
    source = Board(str(SRC))
    orig = loc(source)
    report = {}
    rows = []
    for label in ["reference", "balanced", "area"]:
        f = d / (label + ".kicad_pcb")
        q = Board(str(f))
        data = read(d / (label + ".json"))
        assert len(orig) == 331 and loc(q) == orig
        assert len(q.pads) == len(source.pads) == 1099
        assert (
            f.with_suffix(".kicad_pro").read_bytes()
            == SRC.with_suffix(".kicad_pro").read_bytes()
        )
        assert set(q.nets()) == set(source.nets())
        assert len(q.outlines) == len(source.outlines) and all(
            s.Polygon(t).hausdorff_distance(s.Polygon(u)) < 1e-5
            for t, u in zip(q.outlines, source.outlines)
        )
        paths = {
            n: [pt(p) for p in item["variable"]] for n, item in data["loops"].items()
        }
        val = validate(q, paths, core, meta, trunks)
        w = val["trunks"]
        for n in meta:
            assert val["loops"][n]["area_mm2"] == data["loops"][n]["area_mm2"]
            x = val["loops"][n]
            rows.append(
                [
                    label,
                    n,
                    w[n]["width_mm"],
                    w[n]["length_mm"],
                    val["stats"]["by_net"][n],
                    x["area_mm2"],
                    x["abs_signed_mm2"],
                    x["perimeter_xy_mm"],
                ]
            )
        raw = read(d / (label + "_drc.json"))
        assert not raw["unconnected_items"] and not any(
            t["severity"] == "error" for t in raw["violations"]
        )
        fine = loops(q, meta, paths, pitch=0.025)
        stats = val["stats"]
        ex = Counter(signature(t) for t in q.tracks)
        for n, path in paths.items():
            for a, b in pairwise(path):
                key = (n, "F.Cu", 0.5, 0.0, (a, b))
                assert ex[key] == 1
                del ex[key]
        if label == "reference":
            frozen = ex
            before = fine
        else:
            assert ex == frozen
        with TemporaryDirectory() as tmp:
            for suf in [".kicad_pcb", ".kicad_pro"]:
                shutil.copy(f.with_suffix(suf), tmp)
            s2 = drc.summary(
                drc.KiCad().check(
                    str(Path(tmp) / f.name), str(Path(tmp) / "check.json")
                )
            )
            assert s2 == data["drc"]
        diff = {n: round(fine[n]["area_mm2"] - before[n]["area_mm2"], 9) for n in meta}
        assert label == "reference" or max(diff.values()) < 0
        report[label] = {
            "sha256": sha256(f.read_bytes()).hexdigest(),
            "footprints": len(orig),
            "pads": len(q.pads),
            "fixed_items": sum(ex.values()),
            "nets": len(q.nets()),
            "width_2mm": sum(x["width_mm"] == 2 for x in w.values()),
            "min_hole_gap_mm": min(x["hole_gap_mm"] for x in w.values()),
            "drc": s2,
            "area_fine_mm2": {n: t["area_mm2"] for n, t in fine.items()},
            "delta_fine_mm2": diff,
            "area_fine_sum_mm2": sum(x["area_mm2"] for x in fine.values()),
            "area_sum_mm2": sum(x["area_mm2"] for x in val["loops"].values()),
            "length_mm": stats["total_mm"],
            "outside_mm": stats["outside_mm"],
        }
        print(label, stats["total_mm"], report[label]["area_sum_mm2"], s2)
    write(d / "verified.json", report)
    with (d / "phases.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "board",
                "net",
                "trunk_width_mm",
                "trunk_length_mm",
                "net_length_mm",
                "area_mm2",
                "abs_signed_mm2",
                "perimeter_xy_mm",
            ]
        )
        writer.writerows(rows)
