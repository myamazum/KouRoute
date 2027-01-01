"""Offline comparison of the three verified boards, with XY overlays."""

import json
from html import escape


def drawing(ref, area):
    tail = ref["tail"]
    x, y = zip(*(tail + ref["variable"] + area["variable"]))
    box = (
        f"{min(x) - 0.4} {min(y) - 0.4} {max(x) - min(x) + 0.8} {max(y) - min(y) + 0.8}"
    )

    def line(points, color, dashed=False):
        coords = " ".join(f"{x},{y}" for x, y in points)
        dash = ' stroke-dasharray=".12 .10"' if dashed else ""
        return f'<polyline points="{coords}" stroke="{color}"{dash}/>'

    return (
        f'<svg viewBox="{box}" fill="none" stroke-width=".07" stroke-linejoin="round">'
        + line(tail, "#637587")
        + line(ref["variable"], "#b5520b", True)
        + line(area["variable"], "#006eae")
        + "</svg>"
    )


def table(headers, rows):
    return (
        "<div><table><thead><tr>"
        + "".join(f"<th>{escape(x)}</th>" for x in headers)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table></div>"
    )


def render(root):
    labels = ("reference", "balanced", "area")
    audit = json.loads((root / "verified.json").read_text())
    designs = [json.loads((root / f"{label}.json").read_text()) for label in labels]
    summary = []
    for label, design in zip(labels, designs):
        row = audit[label]
        drc = row["drc"]
        summary.append(
            [
                label,
                f"{row['area_sum_mm2']:.3f}",
                f"{row['area_fine_sum_mm2']:.3f}",
                f"{row['length_mm']:.3f}",
                design["stats"]["vias"],
                row["width_2mm"],
                drc["unconnected"],
                drc["routing_errors"] + drc["other_errors"],
                drc["warnings"],
            ]
        )
    totals = table(
        [
            "Board",
            "ΣA (0.05)",
            "ΣA (0.025)",
            "Length",
            "Vias",
            "2 mm",
            "Open",
            "Errors",
            "Warnings",
        ],
        summary,
    )
    rows, diagrams = [], []
    for net, ref in designs[0]["loops"].items():
        area = designs[-1]["loops"][net]
        rows.append(
            [
                net,
                f"{designs[0]['trunks'][net]['length_mm']:.3f}",
                *[f"{d['loops'][net]['area_mm2']:.3f}" for d in designs],
                *[f"{d['stats']['by_net'][net]:.3f}" for d in designs],
            ]
        )
        diagrams.append(
            f"<figure><b>{escape(net)}</b>{drawing(ref, area)}<figcaption>{escape(' · '.join(ref['parts']))}</figcaption></figure>"
        )
    phases = table(
        ["Phase", "Trunk", "A ref", "A bal", "A area", "L ref", "L bal", "L area"], rows
    )
    (root / "report.html").write_text(
        f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KouESC · 12 phases</title>
<style>body{{max-width:1050px;margin:auto;padding:2em;color:#143554;font:16px/1.6 system-ui}}
div{{overflow:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}}
th,td{{text-align:right;padding:.4em;border-bottom:1px solid #bdd2de}}th{{background:#143554;color:white}}
th:first-child,td:first-child{{text-align:left}}section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(245px,1fr));gap:1em}}
figure{{border:1px solid #bdd2de;margin:0;padding:1em}}svg{{height:170px;width:100%;display:block;margin:.5em auto}}</style>
<h1>KouESC · 12 phases</h1>
<p>設計検討用。製造・通電には使用しないでください。Untested. Do not manufacture or power.</p>
<p>直線基準は同じ配置から再生成しました。面積は内層を含む代表経路のXY投影です。
The straight reference is regenerated. A is winding-weighted projected area (mm²).
Plane grid pitches are in mm. L is trace length (mm), including branches, excluding planes and barrels.</p>
{totals}<h2>各相の面積と配線長 / Phase comparison</h2>{phases}
<h2>転流ループ / Commutation loops</h2>
<p>破線が直線基準、青の実線が面積優先案、灰色は共通区間です。Dashed reference, solid blue area option, grey fixed path. Scales vary.</p>
<section>{"".join(diagrams)}</section></html>""",
        encoding="utf-8",
    )
