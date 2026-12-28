# Rerouting between fixed points over continuous reference copper

`revise --partial` searches for a replacement inside an existing signal net. Regular `revise` keeps the KRT workflow at net level. The local search keeps the signal layer and track width and introduces no vias. [Moving footprints](relocate.en.md) is a separate operation.

## A cutout in the ground plane

Follow the [setup guide](pipeline.en.md) and run from the repository root. These four commands use KiCad CLI 10.x and the Python dependencies in `requirements-pipeline.txt`. They need no external router.

```sh
D=examples/pipeline/partial
B="$D/gap.kicad_pcb"
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --plan-only --out-dir out/window
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --out-dir out/repair
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --check-board out/repair/selected/gap.kicad_pcb --out-dir out/check
python -m kouroute pipeline out/repair/selected/gap.kicad_pcb -c "$D/plan.json" \
  --audit-only --out-dir out/audit
```

One millimetre of OUT1's 14 mm path runs over a ground-plane cutout. The copy in `out/window/edit/` retains all tracks. Exactly one segment is editable and four others, including stubs on the same signal, are fixed. Open `out/repair/report.html` to inspect the proposed and original paths. The accepted PCB appears in `selected/`. A 0.20 mm trace needs at least 0.10 mm from its centre line to the outer boundary and to the edges of internal holes.

Set `KRT_PCM` to the KRT PCM ZIP and run `make pfr` to compare the same intervals with the external routers.

```sh
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --compare --out-dir out/compare
```

The selection considers accepted local and KRT stages. Fewer opened nets take priority, followed by better objective value. PFR is for comparison only. Each candidate is refilled in KiCad under the source rules. Add `--with-schematic` to require ERC and schematic parity.

## Search limits and verification

1. [Choose the eligible signals and guards](revision.en.md). For continuous copper, configure one `audit.reference` entry per signal with the routing layer, an adjacent reference layer, `cover_width` set to true and `min_percent` to 100. The larger of `margin_mm` and half the track width applies. `guards.reference` is for before/after measurements. On its own it does not constrain search. Signals without an audit reference can still be shortened.
2. Start with refilled zones and subtract drill holes. Test entire proposed segments against the geometry, including the board edge, keepouts and clearance to other nets. Valid endpoints do not suffice to cross a void.
3. Extract chains of plain tracks. Stop at locked or grouped objects, branches, pad contacts, vias, arcs and width changes. Exclude ambiguous interior connections. From the first to the last invalid segment of each affected chain, try expanding by up to six neighbouring tracks in total. Shortening of compliant nets uses two to eight consecutive segments.
4. First try a small offset preserving the unaffected parts of a straight line. Then try direct or diagonal connections and bounded A* with position and heading as state. A bend adds half a grid pitch to the path cost. When `grid_mm` is at most 0.1 mm and the interval measures at least 8 mm, try four times that pitch first. Each A* call expands at most 30,000 states. The search does not guarantee a solution or a global optimum.
5. Verify retained geometry, identifiers, locks, endpoint pairing, width and layer. Refill again and check the full signal against one connected component of the reference plane, all width limits and the configured guards. `--check-board` recomputes the permitted intervals, so retain the original board and settings.

Counts refer to KiCad objects. A partially reused segment still counts as one replacement. Routes for different nets are proposed independently against the same original board. Combined candidates that fail checks are rejected. No automatic escalation to whole nets or layer changes occurs. Geometry alone cannot predict EMI, impedance or measured noise.
