# Joint routing of twelve KouESC phases

[日本語](README.md) · [Source placement](../README.en.md) · [Joint search](../../../docs/pareto.en.md)

> Experimental only. Do not order or power these boards. The 2.0 mm requirement applies to the twelve F.Cu trunks from pad 9 of each low-side FET to its motor terminal. The FET bridges use 0.50 mm, some supply and shunt connections use 0.30 mm, and signal branches can use 0.10 mm. Current capacity, heat dissipation and via-in-pad fabrication have not been qualified.

The [source board](../kouesc_hard.kicad_pcb) has no finished traces. The example retains the original 331 footprints, outline and design rules, routes the signals once and compares three designs with identical signal routes. The straight reference is a reconstruction for this comparison.

## Run

From the repository root, use the [Python dependencies](../../../requirements-pipeline.txt), KiCad CLI 10.x, a C compiler and make. Choose a fresh output directory. No KRT archive is required.

```sh
make verify-kouesc PYTHON=venv/bin/python OUT=out/esc
```

Open `out/esc/kouesc/report.html` for the per-phase comparison and projected paths. Keep each PCB with its matching project file. See `phases.csv` for the measurements, `*_drc.json` for raw KiCad reports and `verified.json` for the independent checks on the saved boards. Discard intermediate boards if the run fails.

To repeat the joint search and verification with recorded signal routes, use the command below. Replay checks the digest of the reference run. The earlier verification ZIP contains the same file at `replay/routeG/full_kouroute/c1_routes.txt`.

```sh
venv/bin/python -m examples.kouesc_hard.pareto out/esc-replay --replay out/esc/kouesc/routes.txt
```

## Measurements

These results used Linux, KiCad 10.0.8, Python 3.12 and a 0.07 mm signal grid. Compiler and platform differences may change signal routing.

| Design | Total projected area (mm²) | Total trace length (mm) | 2.0 mm trunks | Vias | Open | DRC errors | Warnings |
|---|---:|---:|---:|---:|---:|---:|---:|
| reference | 157.396 | 4020.464 | 12 | 666 | 0 | 0 | 398 |
| balanced | 154.764 | 4022.701 | 12 | 666 | 0 | 0 | 398 |
| area | 153.549 | 4024.192 | 12 | 666 | 0 | 0 | 398 |

KiCad reported 199 library warnings and 199 silkscreen overlaps. There is no schematic parity check. Trunks totalled 143.354 mm with at least 1.140 mm to mounting holes. All 10,534 tracks and vias outside the variable bridges matched. Length sums trace centrelines, excluding via barrels and planes.

## Method and limits

1. [layout.py](layout.py) creates the trunks and commutation paths. [signals.py](signals.py) blocks drills through the trunks and reserves space for bridge detours. The opt-in PFR flag `--spread-history` penalizes nearby cells, uses additive congestion and weights the A* heuristic by 1.6. The ordinary router keeps its defaults. When all expected bends match, the example shifts two segments of the U3 pin 7 sense connection on `/VBAT_IN` by 0.040 mm near D104 and R13 to satisfy clearance.
2. [measure.py](measure.py) follows the high and low switches, shunt, GND (In1.Cu), one assigned DC-link capacitor per phase and VBAT (In4.Cu). It excludes the branch to the motor. Inside components it joins pad centres. Within refilled planes it uses a representative straight path or a 0.05 mm grid search avoiding other via drills. Each projected face contributes its area times the absolute winding number to prevent cancellation. These are geometric proxies. The calculation does not model current distribution or parasitic inductance.
3. [compare.py](compare.py) searches a 2.25 mm interval per bridge with a 0.225 mm pitch, two straight steps at each end, turns up to 45° and preserved taps. The smallest area per phase with up to two or four diagonal steps defines each set of twelve caps. The maximum absolute signed area among candidates meeting each cap supplies a necessary pruning condition. Completed layouts are checked against winding-weighted areas. The first feasible solution of `optimize_joint` minimizes total length under the caps and DRC. This run samples the front without enumerating it.
4. [verify.py](verify.py) reopens the boards and checks placement, rules, trunk widths, drill gaps, fixed copper and DRC. Halving the plane pitch gave 159.505 and 155.658 mm² for the straight and area designs. Their difference was 3.8475 mm² at both pitches. In this layout the variable corridors are disjoint. Both solutions attain the sum of the individual diagonal lower bounds. The example establishes neither superiority over independent search nor optimality across all placements and signal routes.
