# Placement checks and selective rerouting

Use `placement` to inspect component positions and `revise` to choose which existing signals to reroute. Neither command moves parts or overwrites the original project. Each run needs a fresh output directory.

## Run the example

Follow the [setup instructions](pipeline.en.md). Placement needs Python and Shapely. Revision also requires KiCad CLI 10.x. Invoking KRT needs the KRT PCM ZIP via `KRT_PCM` or `--krt`. From the repository root run

```sh
D=examples/pipeline/revision
B="$D/signals.kicad_pcb"
python -m kouroute placement "$B" -c "$D/placement.json" --out-dir out/measure
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --plan-only --out-dir out/plan
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --out-dir out/route
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --check-board out/route/selected/signals.kicad_pcb --out-dir out/review
```

Each directory contains a Japanese HTML report and machine-readable `result.json`. In `out/plan/edit/` only four segments of OUT1 are editable. A locked OUT1 stub, OUT2 and PWM stay fixed. To check a manual edit, give the edited PCB to `--check-board`. The automatic run tries OUT1 and OUT2 independently. The OUT1 route shortens the combined length outside pads by about 2.49 mm. OUT2 offers no improvement. Only the selected KRT design is published to `selected/`.

## Placement rules

Without a configuration file, `placement` reports measurements, including missing geometry. A rules file can specify the following example limits in millimetres. Choose limits for the board under review.

```json
{
  "courtyard_gap_mm": 0.15,
  "edge_gap_mm": 0.3,
  "pairs": [{"a":"U1.1","b":"C1.1","max_mm":2.5,"same_side":true}]
}
```

Courtyard gaps are measured on each face independently. Edge distances include outline cutouts. The contours use stroke centre lines with polygonal approximations of arcs. Either clearance rule requires complete courtyard data. Each named pad must be unique. Distances refer to XY pad anchors. The optional same-face requirement applies to footprints.

For each U-numbered component, two-terminal C-numbered components sharing two nets are grouped by net pair and value. The report shows the candidate minimizing the longer of the two corresponding distances. A capacitor may appear more than once. Verify its function against the schematic and use `pairs` for required connections.

## Selecting a scope

Use a [pipeline plan](pipeline.en.md) with `-c` and a separate revision policy with `--policy`. This example tests one signal at a time.

```json
{
  "eligible": ["S1","S2"],
  "max_nets": 1, "max_trials": 2, "objective": "coverage",
  "guards": {
    "watch": ["S3"], "protect_pairs": true, "separate_from": ["PWM"],
    "reference": {"F.Cu": {"layer":"In1.Cu","net":"GND"}}
  },
  "placement": {}
}
```

- Begin with a connected board without DRC errors or exclusions. Use `--with-schematic` to require ERC and schematic parity. Existing zones are refilled. No planes are added. Unmet `placement` limits stop all trials.
- `eligible` restricts `auto`. If omitted, it defaults to the union of `audit.reference[].nets`. An empty list is an error. Manual, power, reference, zone, copper drawing, grouped, tuning-pattern and `separate_from` nets are protected. Declare circuit roles in the plan. Put high-current, differential or tuned connections you need to preserve in `manual`.
- A trial removes only unlocked tracks and vias of the chosen nets. Lock individual stubs in KiCad to keep them. To restrict changes to sections of an individual signal, see [partial rerouting](partial.en.md). It ranks signals by unsatisfied conditions, then excess vias over a geometric floor, then length minus maximum pad span. The via floor is 0 or 1 assuming ordinary plated holes. Branches can account for some of the excess length.
- When possible the first trial groups implicated nets, then combinations are tried in increasing size. Defaults are three nets per trial and eight trials. `scope_count` counts all combinations within the size limit. There is no global optimality guarantee.
- `--plan-only` keeps all copper and creates an edit copy for the first proposal, if any. Each automatic trial starts from the original. `--check-board` derives the actual changed nets and enforces eligibility and `max_nets` even if the combination was never proposed.
- The checks cover placement, pads, outline, zone definitions, locked copper, project DRC, routing limits and increases in KiCad findings by category. Equal counts do not guarantee identical warning locations.
- All eligible signals plus `watch` must retain minimum trace width and avoid via count increases. Minimum pairwise copper gaps and gaps to `separate_from` may not decrease. Newly shared copper layers between previously disjoint signals are rejected. Setting `protect_pairs` to false disables only the within-signal-set gap check.
- `guards.reference` maps signal layers to adjacent planes. Each monitored signal must maintain the fraction of its entire length whose centre line lies above mapped copper. Unmapped traces still contribute to total length. For continuous copper under the full trace width, set `cover_width` to true in `audit.reference`. These measurements cannot establish EMI, impedance, current capacity or mechanical fit.
- `objective` minimizes `outside_mm` (default, total length outside pads), `length_mm` (total length) or `vias` (total count), or maximizes `coverage` (length-weighted coverage of monitored nets). A passing original must improve. An original with audit violations must be fully repaired. Among accepted KRT candidates the fewest opened nets take priority, then the largest improvement. PFR with `--compare` is comparison only.

## Results

|Exit|Status|Meaning|
|---|---|---|
|0|`assessed`, `planned`|Measurements or proposals ready. No edit copy when no proposal exists.|
|0|`selected`, `checked`|A routing result was published, or a supplied edit passed without publication.|
|0|`kept`|The original passed and no acceptable improvement was found.|
|1|`blocked`, `no_solution`, `rejected`|Input or placement gate failed, no repair in this search, or supplied edit rejected.|
|2|`failed`|Configuration, file or tool failure. A pre-existing output directory also returns 2.|

Run `make test-pipeline` for unit tests and `make verify OUT=out/check` for local integration tests including KiCad and KRT.
