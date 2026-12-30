# Compare trace length and switching-loop area

[日本語](pareto.ja.md) · [Routing and checks](pipeline.en.md) · [Commands](commands.en.md)

A shorter trace can enclose a larger switching loop. The `pareto` command compares trace length and loop area separately for checked alternatives from the same base board. It leaves the pipeline selection criteria and `selected/` unchanged.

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

### Search space and optimality

- Choose a two-pad net in the plan's `auto` list with `--net`. It must be the board's only open connection and have no existing traces, vias or copper zones. Supply one F.Cu loop in the format below. Route all other legs first. Existing tracks and parts stay fixed.
- Each step advances one pitch along the axis with the larger pad displacement. Transverse steps are 0 or ±1 pitch. Turns are at most 45 degrees. Choose a `--pitch-mm` of at least 10 nm dividing both offsets. The default is `grid_mm` from the plan. Both ends run straight beyond the pad envelopes. Increase the minimum with `--lead-mm`. Use `--band-mm` to limit excursions beyond the transverse span of the two pads.
- The constant width defaults to the larger of the net class width and plan minimum. Override it with `--width-mm`. Each edge must satisfy full-width outline, fixed copper, spacing and applicable reference coverage checks. Enable `cover_width` for a reference rule on this net.
- With pitch p, N steps and d diagonal steps the new length is p[N + (√2 − 1)d]. Existing length and the length inside pads are constant, so we search in order of increasing d. For each position, incoming slope and remaining diagonal count, dynamic programming bounds the sum of signed cross products to the goal. Shift this interval by the sum along the fixed return and current prefix. Half the distance from zero to this interval bounds the area from below.
- Within a length class, search by increasing bound. Skip branches that cannot improve on a shorter feasible path. Reject self-intersections. Refill zones, run DRC, enforce the plan and remeasure both objectives on saved copies. A rejection leaves other paths of the same length available. An optional `max_area_mm2` is inclusive.

A completed search returns one representative per nondominated pair under these grid and inspection constraints. Optimality does not extend to backtracking, layer changes or simultaneous edits of several nets. The geometric area does not predict electromagnetic fields or noise.

### Outputs and exit codes

`search.json` records the grid, counts, checked paths, rejection reasons and completion status. Boards are in directories such as `candidates/r0001/review/`. Each `candidates/r0001/` can be passed to `pareto`. The command leaves selection to you. Reports in `front/` include HTML, JSON and CSV.

Exit codes are 0 for solutions, 1 for a complete search with no solutions and 2 for input or execution errors. The limits are `--max-states` (600000 each for edges and suffix entries), `--max-expansions` (200000 prefixes) and `--max-checks` (64 candidate DRC runs). Exhausting a budget before completion returns 3 with `complete: false` and no `front/`. Increasing the pitch or narrowing the band reduces work and changes the search space.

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
