# Compare component placement proposals

`relocate` varies the location and orientation of one approved surface-mount part at a time. Each candidate starts from the original project. Combining separate proposals may cause interference.

```sh
D=examples/pipeline/revision
python -m kouroute relocate "$D/signals.kicad_pcb" -c "$D/relocate.json" --out-dir out/move
```

From the repository root this example moves TP2 toward TP1. The first proposal reduces the pad distance from 14 to 12 mm. Open `out/move/report.html` to compare candidates or inspect `result.json` for coordinates, counts and exclusion reasons. Use a new output directory each time.

## Configure pad pairs

This example targets both capacitor connections. Adapt the pad names and limits to the design.

```json
{
  "movable": ["C9"],
  "pairs": [{"a":"C9.1","b":"U7.16"}, {"a":"C9.2","b":"U7.13"}],
  "radius_mm": 4, "step_mm": 0.1, "turns_deg": [0,90,180,270],
  "courtyard_gap_mm": 0.15, "edge_gap_mm": 0.3,
  "top": 3, "drc": true
}
```

- List the allowed references in `movable`. Each pair links uniquely named pads on different parts and involves at least one allowed part. If `pairs` is omitted, the tool uses the capacitor candidates in [placement checks](revision.en.md). For each eligible C-numbered part it picks the same-face U-numbered candidate with the smallest maximum distance over both shared nets. Confirm the inferred assignment in the schematic. Parts without assignments are skipped.
- Search a square grid centred on the original location inside a radius of 2 mm by default. The default step is 0.25 mm. The radius may span up to 100 steps. Relative turns default to all four quarter turns. Output coordinates and angles are absolute.
- Every XY pad-anchor distance must stay equal or decrease, and their sum must decrease. Prefer the shortest maximum distance, then shortest sum, then least travel. Return up to `top` candidates per reference (default 3, maximum 20). These distances do not establish routed length, loop area or noise.
- Both courtyard and edge gaps default to zero. Overlapping courtyards on the same face and off-board placements are excluded. The tool checks moved pads against other pads, different-net traces, vias and protected copper. It conservatively applies the highest net clearance and excludes keepouts on the mounting face.

## Preview limitations

Each `preview/001/` style directory contains a changed PCB and copies of available project rules. All tracks and vias stay at their original positions. Cached zone fills are cleared. Changes may leave open connections and dangling tracks. Reroute, refill and check DRC and schematic parity before adoption. `revise` requires a connected board.

Optional `drc: true` runs KiCad CLI 10.x on a refilled temporary copy of each preview. It requires the original `.kicad_pro` and checks parity if the matching schematic exists, including project-local dependencies. Findings are reported in `drc.json` and the summary. They do not change the geometric ranking. The default is false. `proposed` and `kept` return 0, indicating candidates or no candidates, respectively. A proposal may have DRC violations. Input and execution errors return 2.

All references must be unique and all mounting-side courtyards readable. Only single-face SMD footprints with `(at ...)` positions can move. Locked or grouped parts, pads touching locked traces, and unsupported footprints such as those with embedded zones or copper drawings are excluded. Check height and enclosure constraints separately.
