# Compare trace length and switching-loop area

[日本語](pareto.ja.md) · [Routing and checks](pipeline.en.md) · [Commands](commands.en.md)

A shorter trace can enclose a larger switching loop. The `pareto` command compares trace length and loop area separately for checked alternatives from the same base board. It leaves the pipeline selection criteria and `selected/` unchanged.

[Joint search on all twelve phases of the six-layer KouESC](../examples/kouesc_hard/pareto/README.en.md)

[KouESC current audit and joint length, loop area and copper loss search](current.en.md)

## Route an open leg automatically

`pareto-route` minimizes both trace length outside pads and loop area while routing one missing leg of a switching loop. It needs no weights. Use the Python dependencies from the [pipeline setup](pipeline.en.md), KiCad CLI 10.x and fresh output directories. KRT is optional.

```sh
python examples/pipeline/pareto_demo.py out/auto-input
for circuit in buck esc
do
  B="out/auto-input/$circuit"
  python -m kouroute pareto-route "$B/base/power.kicad_pcb" -c "$B/plan.json" \
    --loops "$B/loop.json" --net PGND --pitch-mm 1 --lead-mm 2 \
    --out-dir "out/routes-$circuit" || exit 1
done
```

The search reads only the open board and project in `base/`, the plan and the loop definition. Select points in `out/routes-buck/front/pareto.html` and `out/routes-esc/front/pareto.html` to view the corresponding paths.

| Example | Nondominated pairs | Shortest route | Minimum-area route |
|---|---:|---:|---:|
| Synchronous buck | 6 | 42.800 mm, 120 mm² | 46.942 mm, 65 mm² |
| ESC phase U | 8 | 52.800 mm, 192 mm² | 58.599 mm, 101 mm² |

### Single-leg search space and optimality

- Choose a two-pad net in the plan's `auto` list with `--net`. It must be the board's only open connection and have no existing traces, vias or copper zones. Supply one F.Cu loop in the format below. Route all other legs first. Existing tracks and parts stay fixed.
- Each step advances one pitch along the axis with the larger pad displacement. Transverse steps are 0 or ±1 pitch. Turns are at most 45 degrees. Choose a `--pitch-mm` of at least 10 nm dividing both offsets. The default is `grid_mm` from the plan. Both ends run straight beyond the pad envelopes. Increase the minimum with `--lead-mm`. Use `--band-mm` to limit excursions beyond the transverse span of the two pads.
- The constant width defaults to the larger of the net class width and plan minimum. Override it with `--width-mm`. Each edge must satisfy full-width outline, fixed copper, spacing and applicable reference coverage checks. Enable `cover_width` for a reference rule on this net.
- With pitch p, N steps and d diagonal steps the new length is p[N + (√2 − 1)d]. Existing length and the length inside pads are constant, so we search in order of increasing d. For each position, incoming slope and remaining diagonal count, dynamic programming bounds the sum of signed cross products to the goal. Shift this interval by the sum along the fixed return and current prefix. Half the distance from zero to this interval bounds the area from below.
- Within a length class, search by increasing bound. Skip branches that cannot improve on a shorter feasible path. Reject self-intersections. Refill zones, run DRC, enforce the plan and remeasure both objectives on saved copies. A rejection leaves other paths of the same length available. An optional `max_area_mm2` is inclusive.

A completed search returns one representative per nondominated pair under these grid and inspection constraints. Optimality does not extend to backtracking or layer changes. The geometric area does not predict electromagnetic fields or noise.

### Outputs and exit codes

`search.json` records the grid, counts, checked paths, rejection reasons and completion status. Boards are in directories such as `candidates/r0001/review/`. Each `candidates/r0001/` can be passed to `pareto`. The command leaves selection to you. Reports in `front/` include HTML, JSON and CSV.

Exit codes are 0 for solutions, 1 for a complete search with no solutions and 2 for input or execution errors. The limits are `--max-states` (600000 each for edges and suffix entries), `--max-expansions` (200000 prefixes) and `--max-checks` (64 candidate DRC runs). Exhausting a budget before completion returns 3 with `complete: false` and no `front/`. Increasing the pitch or narrowing the band reduces work and changes the search space.

## Route several nets and loops together

Repeat `--net` once per open net. Each must appear in a loop and account for one open connection, with no other opens. Apply the preceding two-pad, constant-width F.Cu constraints to each net with a common pitch. A loop may have several open legs. Several loops can traverse one leg in either direction. Count that trace once in total length.

The reduced three-phase ESC shares capacitor C1 and fixed VBUS and PGND trees. Route each half bridge between its two switches. Traces are 0.6 mm wide with a 0.5 mm phase clearance rule. Component chords connect pad centres. REF is an independent coverage plane. The fixture models neither production footprints nor current ratings.

```sh
B=out/esc-three
python examples/pipeline/pareto_phases.py "$B"
python -m kouroute pareto-route "$B/base/power.kicad_pcb" -c "$B/plan.json" \
  --loops "$B/loop.json" --net PH_U --net PH_V --net PH_W \
  --pitch-mm 1 --band-mm 1 --out-dir out/esc-joint
make verify-joint PYTHON=python OUT=out/esc-test
python tests/run_joint_pareto.py out/esc-control --control
```

The last two commands create separate fixtures for verification with KiCad CLI 10.x and the Python dependencies. No KRT archive is required.

| Method | Candidate DRC runs | Accepted boards | Unique nondominated vectors |
|---|---:|---:|---:|
| Full product | 117 | 89 | 8 |
| Product of local fronts | 8 | 6 | 6 |
| Joint search | 21 | 8 | 8 |

The table uses 0.5 mm clearance. The separate `--control` fixture changes only the phase clearance to 0.3 mm. All 117 boards pass and the three methods return the same eight vectors within that control.

The independent baseline reuses eight checks from the full product. Counts exclude the initial board. The reference independently enumerates transverse steps (13 × 3 × 3), checks length and trapezoidal areas against each saved board, and performs all pairwise comparisons of eligible vectors. See `out/esc-test/joint/oracle/oracle.json`.

At equal length U alone prefers 12.5 to 14.5 mm². With V at 14.5 mm², the former leaves 0.4 mm clearance. Shifting the U bend in the latter leaves about 0.814 mm. Filtering locally loses two vectors (outside length in mm, then U, V and W areas in mm²).

- (19.856854, 14.5, 14.5, 49.5)
- (20.685281, 14.5, 14.5, 47.5)

### Comparison and pruning

Minimize all components. Use the existing `pareto` length convention (mm rounded to six decimals) and individual `loopcheck` areas. Dominance requires no larger component and at least one strictly smaller component. An area sum can mask a regression on one phase.

On a finite domain local filtering preserves the global front exactly if and only if every feasible tuple is weakly dominated (allowing equality) by a feasible tuple of locally nondominated paths. Necessity follows by descent to a global front point. For sufficiency, apply the condition to a global front point. Only equality is possible.

Local filtering suffices if each locally dominated path in any feasible tuple can be replaced by a local dominator while retaining feasibility and worsening no global component. Repeated replacement terminates on finite local fronts and preserves the objective vector of a global optimum. A product feasible set and componentwise nondecreasing aggregation of local objectives suffice. Clearance constraints or a shared loop can violate substitutability. Coupling alone does not imply a lost optimum.

With integer nm coordinates, let Sₖ be the signed cross sum for path k, Cⱼ the contribution of fixed tracks and component chords, and σⱼₖ be +1, −1 or 0 for forward, reverse or absent traversal.

$$
 A_j = \frac{\left|C_j + \sum_k \sigma_{jk} S_k\right|}{2\cdot10^{12}}\quad [\mathrm{mm}^2].
$$

Add the prefix sum to each suffix interval. Negate and swap endpoints for a reversed traversal. The distance from zero to the summed interval bounds each area. With common pitch, total diagonal count orders lengths. The lower bounds need not be jointly attainable.

Expand lexicographically by the bound vector. At a leaf the bound is exact, so a later solution cannot dominate an accepted leaf. Prune branches exceeding any inclusive area limit or bounded componentwise from below by a checked feasible vector. Equality keeps one representative. Rejections never prune alternatives. Reread the boards and verify against `pareto`. Use the first HTML table and JSON `joint.front` for all objectives. Each scatter plot compares only length and one area.

Worst-case work includes the entire Cartesian product. `--max-states` separately bounds edges per grid, total suffix entries, and queue size. Expansion and DRC limits apply across all nets. Interrupted runs cannot certify a complete front.

## Try three buck converter layouts

Set up the [pipeline environment](pipeline.en.md) and run the example from the repository root with KiCad CLI 10.x. KRT is optional for this example. Choose a fresh output directory for every run.

```sh
D=out/loops
python examples/pipeline/pareto_demo.py "$D"
B="$D/buck"
for candidate in straight inward outward
do
  python -m kouroute pipeline "$B/base/power.kicad_pcb" -c "$B/plan.json" \
    --check-board "$B/$candidate/power.kicad_pcb" --out-dir "$D/review/$candidate" || exit 1
done
python -m kouroute pareto --loops "$B/loop.json" --out-dir "$D/front" \
  direct="$D/review/straight" inside="$D/review/inward" outside="$D/review/outward"
```

Open `out/loops/front/pareto.html`. Choose a point or a candidate name to see the loop. The slider shows the smallest area achievable within each length budget.

| Return path | Length outside pads (mm) | Area (mm²) | Result |
|---|---:|---:|---|
| Straight | 42.800 | 120 | Pareto optimal |
| Inward | 46.114 | 72 | Pareto optimal |
| Outward | 46.114 | 168 | Dominated by both other options |

The inward and outward paths have equal length. The inward path encloses less area. The straight path is shorter than the inward path but encloses more area. A candidate is Pareto optimal if no alternative is at least as good in every objective and strictly better in one. The comparison retains ties and is limited to the supplied candidates.

The [generator](../examples/pipeline/pareto_demo.py) also creates a single ESC phase. Set `B` to `"$D/esc"` and use fresh output paths. Additional layouts such as `in_1` vary the inward offset in 1 mm steps. These are simplified test circuits. REF is a separate test plane for coverage checks and carries no PGND connection.

## Use your own board

1. Use the same source project and plan for all pipeline runs. For hand-edited candidates, check each against the same original using `--check-board`. Standalone audits of different source boards cannot be pooled.
2. Identify the branches where current changes between switching states. In a JSON file separate from the routing plan, give the ordered legs by exact net name and reference.pad endpoints. This example uses input capacitor C1 and switches Q1 and Q2.

```json
{
  "layer": "F.Cu",
  "loops": [
    {
      "id": "buck",
      "legs": [
        {
          "net": "VIN",
          "start": "C1.1",
          "end": "Q1.1"
        },
        {
          "net": "SW",
          "start": "Q1.2",
          "end": "Q2.1"
        },
        {
          "net": "PGND",
          "start": "Q2.2",
          "end": "C1.2"
        }
      ]
    }
  ]
}
```

3. Connect consecutive legs through different pads of the same component, including the last and first legs. Optionally add a positive `max_area_mm2` beside each loop's `id`. Equality is allowed.
4. Use `LABEL=DIR` for each completed pipeline run. Start labels with an ASCII letter, digit or underscore. Subsequent characters can also include dots and hyphens. Each stage is a separate candidate.

## Candidate handling

- The length is `metrics.outside_mm`, summed across all nets outside same-net pads. It excludes vertical via travel. Comparison uses six decimal places and preserves the original value. Warnings, via counts and input order do not break ties.
- The checker traces paths on the checked board, joining pad centres inside each component by straight chords. Polygon vertices are rounded to integer nanometres before computing area.
- Rejected stages, PFR reference results, candidates exceeding any area limit and candidates with unresolved measurements are excluded with reasons. Unknown areas are `null`.
- The command compares project input hashes, plan hashes, recorded tool versions and schematic mode across runs. Each checked board must match its recorded hash. Use trusted local `result.json` files because the command reuses the recorded lengths and DRC decisions.
- For multiple loops, the command uses the same eligible candidates for each length–area comparison and for the joint comparison of length and every loop area.

## Outputs and limits

In `pareto.json`, `joint.front` lists the joint optimum set, `by_loop` gives individual fronts and `dominated_by` lists the candidates dominating each option. The CSV reports the joint result and `pareto.html` shows a separate plot for each loop. Exit codes are 0 for a nonempty front, 1 for no eligible candidates and 2 for input or execution errors.

The checker supports KiCad 10 file revision 20260206 with straight F.Cu tracks and surface-mount pads. Pad centres and branches must be segment endpoints. Each net must be a tree. Pours, vias, arcs, parallel paths on a loop net or self-intersecting loops prevent measurement. The area describes planar geometry. Assess current distribution, parasitic inductance and emissions separately.
