# KouRoute command reference

[日本語](commands.ja.md) · [README](../README.en.md) · [Built-in placement and routing](builtin.en.md) · [Settings](settings.md) · [How routing works](how-it-works.md)

Run `python -m kouroute COMMAND --help` from the repository root for a command's arguments. Use `python -m kouroute.reference --help` for the standalone plane check. These examples assume the [pipeline environment](pipeline.en.md) and the built-in tools compiled with `make`.

```sh
python -m kouroute --version
python -m kouroute doctor --profile audit --json
```

`doctor` checks dependencies without opening a board. Choose `--profile pipeline` (default), `audit` (inspection without KRT), `place`, `route`, `reference` or `verify` (full suite). Supply the PCM archive with `--krt` or `KRT_PCM` when KRT is needed. Use `--json` for per-check results. Exit 0 means the checks passed, 2 means a prerequisite is missing.

## Measuring and changing placement

| Command | Purpose and settings | Results and exit codes |
|---|---|---|
| [`placement`](revision.en.md) | Measure existing placement. Use optional `-c` for component gaps and pad distances. | No output board. `assessed` returns 0, `blocked` returns 1 for violations. Review unmeasured items too. |
| [`relocate`](relocate.en.md) | Move or rotate one allowed surface-mount part per proposal. Requires `-c`. | Both `proposed` and `kept` (no proposal) return 0. The copies in `preview/` retain the old tracks in place. Even proposals with DRC violations can appear. |
| [`place`](builtin.en.md) | Place small parts and ICs together and compare trial routing. Optional `-c` uses the same settings as `route`. | Writes a new PCB and `_result.json`. Returns 0 if no overlap remains, 1 for remaining overlaps. Route the board separately. |

```sh
D=examples/pipeline/revision
python -m kouroute placement "$D/signals.kicad_pcb" -c "$D/placement.json" --out-dir out/measure
python -m kouroute relocate "$D/signals.kicad_pcb" -c "$D/relocate.json" --out-dir out/moves
B=examples/demo_4layer
python -m kouroute place "$B.kicad_pcb" -c "$B.json" -o out/placed.kicad_pcb --seeds 2 --jobs 1
```

Prefer an unrouted board for `place`. Use `--drop-tracks` to omit tracks and vias from the new board. Locked or grouped copper and tuning patterns cannot be discarded. Set the number of alternatives with `--seeds` (default 6), initial seed with `--seed` (1), steps per alternative with `--moves` (0 for automatic) and parallel workers with `--jobs`.

## Built-in routing, DRC and rendering

```sh
python -m kouroute demo out/demo
A=examples/demo_2layer
python -m kouroute route "$A.kicad_pcb" -c "$A.json" -o out/routed.kicad_pcb
python -m kouroute drc out/routed.kicad_pcb -o out/check.json
python -m kouroute render out/routed.kicad_pcb out/layers.svg --title "Demo"
```

- `demo` copies and routes a sample in a new directory. Use `--layers 2` for the two-layer board.
- The built-in 0.7.0 router can narrow traces near fine pins. Check `necks` and `net_stats` in `_result.json`. To avoid narrowing, set `neck_mm` to zero and review any `retry_width` settings.
- `--reroute-net` limits routing to the selected nets. It skips wide copper zones, pad vias, stitching vias and thermal spoke repairs.
- With `--keep-tracks`, omit entries in `pours` that would duplicate existing zones. Overlaps can produce `zones_intersect` violations under `other_errors`.

- By default `route` removes all existing tracks and vias from its working copy. Use either `--keep-tracks` to retain them all or `--reroute-net NAME` to reroute only unlocked copper on exact, repeatable net names. Use `--work` for a new work directory and `-v` for progress details. Both `place` and `route` accept `--no-render` to omit the SVG.
- `route` returns 0 when both open connections and routing errors are zero, otherwise 1. Also review `other_errors`, `warnings` and per-net `net_stats` in `_result.json`.
- `drc` checks a copy, prints a summary and saves the detailed JSON. **Exit 0 means DRC completed, even with violations.** `render` writes copper layers side by side in an SVG and returns 0 on success.

## Routing with KRT and revising existing copper

```sh
S=examples/pipeline/drone_sensor
python -m kouroute init-plan "$S.kicad_pcb" -o out/template.json
python -m kouroute pipeline "$S.kicad_pcb" -c "$S.json" --prepare-only --out-dir out/prepared
P=examples/pipeline/partial
python -m kouroute revise "$P/gap.kicad_pcb" -c "$P/plan.json" --policy "$P/policy.json" --partial --out-dir out/repair
```

- [`init-plan`](pipeline.en.md) requires a new JSON path with `-o`. Initially every net permits additional routing. The example saves the template and uses the completed example plan for the next check.
- [`pipeline`](pipeline.en.md) requires a routing plan with `-c`. Its default operation routes with KRT. Alternatively choose one of `--prepare-only`, `--audit-only`, `--check-board FILE` (review edits against the original) or `--compare` (also evaluate PFR). Success returns 0. Rejection or no passing KRT result returns 1. Only `accepted` creates a project in `selected/`.
- [`pareto-route`](pareto.en.md) generates routes for an open switching-loop leg. Pass `BOARD -c PLAN --loops FILE --net NET --out-dir NEW`. Repeat `--net` for joint routing. Exit code 3 indicates an incomplete search due to a resource limit.
- [`pareto`](pareto.en.md) compares finished pipeline runs. Pass `--loops FILE --out-dir NEW LABEL=DIR ...`. Open `pareto.html` for a plot, or use the JSON and CSV files. A nonempty front returns 0, no eligible candidates returns 1 and an input or execution error returns 2.
- [`revise`](revision.en.md) limits changes on a routed board using `-c` and `--policy`. Choose at most one of `--plan-only`, `--check-board FILE` and `--compare`. [`--partial`](partial.en.md) searches within individual nets and needs KRT only for comparison. `planned`, `checked`, `kept` (retain original) and `selected` return 0. `blocked`, `rejected` and `no_solution` return 1.
- Both `pipeline` and `revise` accept `--with-schematic` for ERC and schematic parity, `--krt` for the ZIP and `--timeout` for seconds per KRT step (default 300).

### Check a saved reference plane

```sh
python -m kouroute.reference out/repair/selected/gap.kicad_pcb --layer F.Cu --plane B.Cu --reference GND --net OUT1 --margin-mm 0.1
```

Refill and save zones in KiCad first. Specify the signal layer, adjacent plane, reference net and one or more signal nets using repeated `--net` options. Signal vias fail this check. Required distance is the larger of half the trace width and `--margin-mm` (default 0). Read `violations` and `by_net` in the JSON printed to standard output. A pass returns 0, violations return 1 and inability to check returns 2.

## Output protection and errors

`placement`, `relocate`, `pipeline` and `revise` require a fresh `--out-dir`. Read `status` in `result.json` and open `report.html`. Invalid inputs or missing prerequisites for these commands and `init-plan` usually return 2.

Without `-o` (`--output`), the default filename suffixes are `_placed.kicad_pcb` for `place`, `_routed.kicad_pcb` for `route` and `_drc.json` for `drc`. Use new paths. For `place` and `route`, related output files and the work directory (default `OUTPUT_kouroute`) must also be new. When running `drc` after `route`, choose a separate report name as shown above. Argument errors usually return 2. Built-in command failures usually return 1. Read standard error as well as the exit code.


`parts BOARD.kicad_pcb --pads` lists component and pad positions and nets on stdout. New `place` options `large`, `at`, `apart`, `short` and `wide` are described in [built-in settings](settings.md).
