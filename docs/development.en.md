# Development and release checks

[日本語](development.ja.md) · [README](../README.en.md) · [Commands](commands.en.md) · [Routing plans](pipeline.en.md) · [Sources](../THIRD_PARTY.md)

## Where to make a change

`dev/all` extends [upstream 0.7.0](https://github.com/kouhei1970/KouRoute/tree/fe06d8e1f7b2ee1f320a697cab5be3c50c1c5902) with routing plans and design review. The CLI's `--version` and the routing and placement JSON results identify the fork as `0.7.0+dev.all`. Record the commit ID when reporting an issue because several commits may carry that version.

```mermaid
flowchart TD
  A[Board, project and settings] --> B[Validate inputs and identify protected items]
  B --> C[KRT routing]
  B --> D[Reroute between fixed endpoints]
  B --> E[Built-in comparison]
  C --> F[KiCad refill and DRC]
  D --> F
  E --> F
  F --> G[Check retained copper, widths, gaps and reference coverage]
  G --> H[Record decisions and reasons]
```

| Task | Implementation and checks | First tests to run |
|---|---|---|
| Load project and rules | [project.py](../kouroute/project.py), [plan.py](../kouroute/plan.py). Reject missing or conflicting inputs before routing. | [test_project.py](../tests/test_project.py), [test_plan.py](../tests/test_plan.py) |
| Run KRT and select a route | [krt.py](../kouroute/krt.py), [pipeline.py](../kouroute/pipeline.py). Verify the output of the external process. | [test_pipeline.py](../tests/test_pipeline.py), [run_pipeline.py](../tests/run_pipeline.py) |
| Compare length and switching-loop area | [loopcheck.py](../kouroute/loopcheck.py) measures the closed path. [pareto.py](../kouroute/pareto.py) computes the fronts. | [test_pareto.py](../tests/test_pareto.py), [KiCad example](pareto.en.md) |
| Route one loop leg | [loop_search.py](../kouroute/loop_search.py) searches paths. [pareto_route.py](../kouroute/pareto_route.py) checks copies. | [Exhaustive comparison](../tests/test_loop_search.py), [KiCad integration](../tests/run_pareto_route.py) |
| Retain copper and measure reference coverage | [flight_audit.py](../kouroute/flight_audit.py), [return_path.py](../kouroute/return_path.py). Measure after refill. | [test_flight_audit.py](../tests/test_flight_audit.py), [test_return_path.py](../tests/test_return_path.py) |
| Revise whole nets | [scope.py](../kouroute/scope.py), [revision.py](../kouroute/revision.py), [regression.py](../kouroute/regression.py). Compare allowed and actual changes. | [run_revision.py](../tests/run_revision.py) |
| Revise one interval | [spans.py](../kouroute/spans.py), [corridor.py](../kouroute/corridor.py), [partial.py](../kouroute/partial.py). Check endpoints and retained tracks. | [run_partial.py](../tests/run_partial.py) |
| Change placement | [placement.py](../kouroute/placement.py) measures distances. [relocate.py](../kouroute/relocate.py) proposes one move at a time. [place.py](../kouroute/place.py) and [KPL](../src/kpl.c) place multiple parts. | [test_placement.py](../tests/test_placement.py), [test_relocate.py](../tests/test_relocate.py), [test_place_output.py](../tests/test_place_output.py) |
| Route with the built-in engine | [PFR](../src/pfr.c), [cli.py](../kouroute/cli.py), [reroute.py](../kouroute/reroute.py). Check input preservation and output paths. | [test_reroute.py](../tests/test_reroute.py), [test_output.py](../tests/test_output.py) |

The KRT subprocess lock, signals and time limits are handled in [krt_process.py](../kouroute/krt_process.py). See [concurrency measurements](krt-concurrency.en.md) and [test_krt_process.py](../tests/test_krt_process.py).

### Candidate selection

`pipeline` ranks passing KRT candidates by fewer DRC warnings, fewer vias, shorter total length outside pads and fewer segments, in that order. The first difference decides. PFR results from `--compare` serve only as measurements. A failed smoothing pass leaves the earlier passing route eligible.

`revise` first minimizes the number of nets opened for changes. It then prefers a larger improvement in the specified objective, fewer removed copper elements, fewer vias, shorter length outside pads and finally the lower candidate ID. Reference coverage is a geometric measurement against copper on an adjacent layer. Current distribution, radiation and return inductance require separate analysis or measurements.

## Reproduce locally

Follow the [setup guide](pipeline.en.md) and install Git, make, a C99 compiler, sh and bash. Activate the virtual environment and run from the repository root. All release checks run locally.

```sh
git rev-parse HEAD
python -m kouroute --version
make all
make test PYTHON=python
make test-pipeline PYTHON=python
```

The first suite covers PFR, KPL, board parsing, settings and file handling. The second covers routing plans, geometry, selection and invalid inputs. To run the integration suite with real KRT and KiCad CLI, set `KRT_PCM` and choose an unused directory. This suite includes both groups above.

```sh
python -m kouroute doctor --profile verify --json
make verify PYTHON=python OUT=out/verify-01
```

| Output | What to inspect |
|---|---|
| Temporary directory printed by [try.sh](../tests/try.sh) | Route the two- and four-layer demos and route the four-layer board after placement. |
| `boards/` | Compare KRT and PFR, recheck selected boards and reject insufficient width or spacing. |
| `project/` | Check hierarchical schematics, local libraries and custom rules. Detect missing inputs and schematic mismatches. |
| `revision/` | Stop for placement violations. Reroute allowed nets and verify protected copper. |
| `partial/` | Generate movement previews and verify a detour around a reference cutout while retaining the remaining tracks. |
| `pareto-route/` | Check buck and ESC fronts, obstacles, empty and incomplete searches in `search.json`. |

Invalid-input tests intentionally print `failed` or `rejected`. Check for both exit code 0 and the final `PASS verify`. If a test stops, inspect `error` and `stages` in the relevant `result.json`, plus `report.html` in the same directory. Correct the problem and use a fresh `OUT`.

## Review the distribution

1. Stage only the files intended for publication. Run the commands below. Set `BASE` to a local branch or commit ID, or omit it to skip checking history.
2. The [checker](../tests/check_release.py) scans the Git index and optionally each revision in `BASE..HEAD` for generated files, binaries, local absolute paths, private keys and some token formats. It checks local Markdown links, matching command examples in paired guides, and shell and JSON syntax in the index. Check external URLs and run the examples separately.
3. Read the diff and review commit history. When merging upstream updates, retain both the original and fork-contribution copyright notices and the MIT permission text in [LICENSE](../LICENSE), as well as the [credits for external software and board examples](../THIRD_PARTY.md). Customer designs, net names, coordinates, personal information, distribution terms and commit authors need human review. Reports and `selected/` contain design data. Inspect them before sharing.
4. Repeat the checks after committing, and run the full suite from a clean tree. When upgrading KRT, review [source and license](../THIRD_PARTY.md), archive size and SHA-256, command arguments, output schema and platform support. Update the checks and documentation together.

```sh
git status --short
git diff --cached --check
git diff --cached --stat
make check-release PYTHON=python BASE=main
```
