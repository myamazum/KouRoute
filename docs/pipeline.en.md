# Routing and checking KiCad boards with KiCadRoutingTools

[日本語](pipeline.ja.md) · [README](../README.en.md) · [Example plan](../examples/pipeline/drone_sensor.json)

On the `dev/all` branch, `pipeline` routes an already placed board with KiCadRoutingTools (KRT) and checks each candidate against the project rules and your routing plan. It locks every existing track and via on a working copy. To change existing copper, see [selecting nets for rerouting](revision.en.md) or [rerouting a section of a trace over a reference plane](partial.en.md). For layout changes, see [proposing component moves and rotations](relocate.en.md).

Use KiCad to manage the schematic, connections, placement, stackup, outline, net classes and design rules. The JSON plan specifies where new routing is allowed, which inner layers to reserve and how to check each candidate. The built-in router (PFR) from [upstream KouRoute](https://github.com/kouhei1970/KouRoute/tree/0f6d66d97a04c49f566d581065cfb7c800f243ad) uses separate [settings](settings.md) when invoked directly with `route`.

## 1. Try the four-layer sensor example

### Set up the environment

The example was tested on Linux x86_64 with Python 3.12, KiCad CLI 10.0.8, NumPy 2.3.5, SciPy 1.17.0 and Shapely 2.2.0. The pipeline uses KiCad CLI 10.x. Geometry checks require Shapely 2.x with GEOS 3.10 or newer. Comparing against PFR and running the complete test suite also require a C compiler and make.

For routing, get `KiCadRoutingTools-0.25.1.zip` from the [KRT 0.25.1 release](https://github.com/drandyhaas/KiCadRoutingTools/releases/tag/v0.25.1). Choose the Plugin and Content Manager (PCM) package. GitHub's automatically generated source archive will fail the check. KouRoute verifies the following SHA-256 digest before extracting the ZIP with its Linux x86_64 library to a temporary directory. It runs KRT in a separate process.

```text
53eece5dacd8d8613de4dcf5a5545d82ec09d3dc59d2790c8ff7a24fce601fbf
```

KouRoute does not bundle KiCad or KRT, install a plugin or download the router. Once the tools, Python dependencies and archive are available, runs can proceed offline. Supporting another KRT release requires checking its command arguments, return codes and report format.

Run commands from the repository root. Set `KRT_PCM` to the actual file path or use `--krt` to override it for a single command.

```bash
python3 -m venv venv
. venv/bin/activate
python -m pip install -r requirements-pipeline.txt
kicad-cli version
export KRT_PCM=/path/to/KiCadRoutingTools-0.25.1.zip
python -m kouroute doctor --profile pipeline
```

`doctor` checks dependencies, KiCad CLI and the KRT archive without opening a board. For inspection only, omit the KRT setup and run `python -m kouroute doctor --profile audit`. Add `--json` to get a machine-readable result for each check.

### Check inputs and route the board

Choose a new `--out-dir` for every run. The examples below use `B` in the same shell.

```bash
B=examples/pipeline/drone_sensor
python -m kouroute pipeline "$B.kicad_pcb" -c "$B.json" --prepare-only --out-dir out/prepare
python -m kouroute pipeline "$B.kicad_pcb" -c "$B.json" --out-dir out/run
```

1. The first command checks the input, creates requested planes where missing and refills zones. The board can still have open connections. A `prepared` result only confirms that preparation succeeded.
2. The second command starts again from the original board and routes a fresh copy. Open `out/run/report.html` in a browser to see which alternatives passed and why. The report is in Japanese and works without a server.
3. If `status` in `out/run/result.json` is `accepted`, open `out/run/selected/drone_sensor.kicad_pcb` in KiCad. The original board and project files are unchanged.

### Read the results

The [sample board](../examples/pipeline/drone_sensor.kicad_pcb) has an existing MOTOR trace. The plan specifies a 0.25 mm minimum on GND and VCC. A local run started with 16 open connections. All three candidates below had zero open connections, errors and warnings in KiCad.

| Candidate | Minimum GND and VCC widths | Outcome |
|---|---:|---|
| `krt` (first route) | 0.20 mm each | Below the requested width. KRT returned 3. |
| `krt_rails` (after supply width correction) | 0.25 mm each | Accepted and selected. |
| `krt_smooth` (after straightening) | 0.25 mm each | Accepted. A tie on all ranking criteria kept the earlier candidate. |

A board can satisfy KiCad's rules yet fail a requirement in the JSON plan. In this example, the first KRT process returned 3 and the subsequent correction passed, so `pipeline` returned 0. The example values are for testing only. Determine fabrication limits and current ratings separately.

## 2. Choose a check or comparison

Choose at most one of `--prepare-only`, `--audit-only`, `--check-board` and `--compare`. The first three operate without the KRT archive and do not create a `selected/` directory. All modes accept `--with-schematic`.

### Inspect a routed board in isolation

`--audit-only` refills existing zones on a copy without adding tracks or zones. Each plane listed in the plan must already exist and contain copper after refill. Use this when the board itself is the subject of the check and there is no earlier design to compare against.

```bash
python -m kouroute pipeline out/run/selected/drone_sensor.kicad_pcb \
  -c "$B.json" --audit-only --out-dir out/audit
```

### Compare an edited board with the original design

Copy the selected project into a new location. Ensure the destination does not already exist.

```bash
cp -R out/run/selected out/edit
```

Edit tracks in `out/edit/drone_sensor.kicad_pcb` in KiCad and save. Pass the original, pre-routing board as the first argument and the edited board to `--check-board`.

```bash
python -m kouroute pipeline "$B.kicad_pcb" -c "$B.json" \
  --check-board out/edit/drone_sensor.kicad_pcb --out-dir out/review
```

KouRoute checks the candidate against the original project rules even if rules in the edited copy changed. It compares the placement, outline, zones and existing copper with the prepared input. A standalone audit cannot establish whether those features changed.

### Compare with the built-in router

```bash
make pfr
python -m kouroute pipeline "$B.kicad_pcb" -c "$B.json" --compare --out-dir out/compare
```

`--compare` also routes the same starting board with PFR. If `smooth` is true, the pipeline tries KRT straightening on the PFR output as well. PFR results are for comparison only. Even a passing PFR result cannot replace a rejected KRT result automatically. The comparison stops on ambiguous rules where matching the last part of a hierarchical net name could apply another net's settings.

### Check the schematic and the board together

```bash
H=examples/pipeline/hierarchy/loop
python -m kouroute pipeline "$H.kicad_pcb" -c "$H.json" --with-schematic --out-dir out/project
```

`--with-schematic` requires a root `.kicad_sch` with the same base name beside the PCB. KouRoute follows child sheet references and runs KiCad's electrical rules check (ERC) on the working copy. It verifies sheet identifiers along each hierarchy path, including every instance of a reused sheet. Disabled critical checks such as unconnected pins, power drive or dangling labels stop the run, as do ERC errors or exclusions. Warnings are recorded.

During preparation and candidate evaluation, the design rule check (DRC) uses `--schematic-parity`. Even a warning-level discrepancy between schematic and PCB causes a failure. See `erc`, `before.parity` and `stages[].drc.parity` in `result.json`.

- Working and selected copies include referenced sheets, project library tables, registered local symbol libraries, local footprints used on the board, and referenced local WRL, STEP or STP models.
- Use project-relative references such as `${KIPRJMOD}/`. Standard versioned KiCad library variables remain external and appear in `external_references`. Absolute local paths, parent directory references, symbolic links and non-KiCad library formats are unsupported.
- Omitting `--with-schematic` skips copying the schematic and libraries, ERC and schematic parity checks. Before sharing a run directory, check redistribution terms for libraries and models, and review file paths in logs.

## 3. Define a plan for your board

Keep the matching `.kicad_pro` next to the PCB. It must contain project rules and net classes including `Default`. Include the matching `.kicad_dru` for custom rules. Use regular project files and avoid symbolic links. Finalise placement and the board outline in KiCad first. Route sensitive sections that should remain fixed.

### Design choices for small drone boards

| Circuit or constraint | Decide in the design | Check in KouRoute |
|---|---|---|
| Sensors and ADCs | Orientation, placement, feedback path, bypass capacitors, voltage reference | Existing copper, adjacent GND coverage, off-layer length and via count |
| I²C and low-speed control | Rise time, bus capacitance, pull-up and sensor placement | Same-layer copper gaps to sensitive nets, including pads |
| Power and ground | Layer assignment, voltage drop, allowable current, heating and widths | Minimum width and results after KRT width correction |
| ESCs, motors, DC-DC converters | High-current paths, switching loops, thermal design and parallel vias | Preserved manual routes and any additions to manual nets |
| Antennas, RF feeds and high-speed pairs | Impedance, length, return path, keepouts and manual routing | Changes to fixed tracks or keepouts |
| Mechanical fit | Mounting holes, moving parts, mass, centre of gravity and height | Changes to outlines and footprints. Mechanical interference needs separate review. |

### Generate a starting plan

```bash
python -m kouroute init-plan "$B.kicad_pcb" -o out/my-plan.json
```

This example lists all sensor board nets in `auto`. It starts with empty `manual`, `power`, `planes` and `audit` entries. Replace `"$B.kicad_pcb"` with your board's path. Choose a new `.json` file. The suffix `.design-brief.json` is reserved for KRT. KouRoute cannot infer power requirements or identify sensitive signals. Refer to the [completed example](../examples/pipeline/drone_sensor.json) and supply all eight fields.

| Required field | Meaning |
|---|---|
| `auto` | A nonempty array of nets that allow additional routing. Existing tracks stay locked. |
| `manual` | Nets that must receive no additional routing. Each must have an existing track or via. |
| `power` | A subset of `auto` for power routing. Specify a minimum width in `audit.widths_mm` for each entry. |
| `planes` | Map power net names to dedicated inner layers, e.g. `{"GND":"In1.Cu","VCC":"In2.Cu"}`. Use one layer per net and one net per layer. An existing same-net zone is left at its current extent. A conflicting zone stops the run. |
| `grid_mm` | Positive grid spacing. The template uses 0.05 mm. |
| `via_cost` | Positive integer KRT via cost. The template uses 35. PFR uses its own default. |
| `smooth` | Boolean controlling the straightened candidate. The template uses `true`. |
| `audit` | Additional checks. Use `{}` to omit them. DRC and checks for fixed copper still apply. |

List each net once in either `auto` or `manual`. Use exact names including sheet paths. Names with whitespace, control characters or any of `* ? [ ] , : !` are unsupported. A leading hyphen must be followed by a digit. The parser rejects duplicate keys, unknown settings, unknown nets and non-finite numbers.

### Specify additional checks

Each entry in `audit` is optional except for the widths required by `power`. All distances and lengths are in mm.

| Field | Check |
|---|---|
| `widths_mm` | Map each net to a positive minimum width. The check includes all existing and new segments and arcs. A listed net with no trace fails. KRT receives the requested power widths. Set routing widths for signal nets in the KiCad net classes. |
| `separation_mm` | An array of rules. Each has two disjoint net lists `a` and `b` and a nonnegative minimum gap `min`. The check measures the closest same-layer copper edges across tracks, vias, pads, copper graphics and filled zones. If the groups share no layer, `min_mm` is `null`. |
| `via_pad_gap_mm` | Minimum copper gap between any through via and surface-mount pad, even on the same net. If omitted, KouRoute skips this check and passes a 0.05 mm same-net pad clearance to KRT. |
| `reference` | An array of checks for per-signal coverage, a limit on total vias in each group and optional continuity and edge distances that can account for trace width. |

Except in `--audit-only`, KouRoute converts positive `separation_mm` limits into KRT `keep_away` rules and combines them with any existing `.design-brief.json` rules. For this conversion use gaps of at most 10 mm and avoid names containing a semicolon or starting with `class=`. Standalone audit skips the conversion.

### Distinguish centreline coverage from full-width coverage

The following object is one element of the `audit.reference` array.

```json
{
  "nets": ["SENS1", "SENS2"],
  "layer": "F.Cu",
  "plane": "In1.Cu",
  "net": "GND",
  "min_percent": 100,
  "max_vias": 0,
  "cover_width": true,
  "margin_mm": 0.30
}
```

- `layer` is the signal layer, `plane` is the adjacent reference layer and `net` names the reference net. Use an existing zone or one specified in `planes`.
- For each signal, divide the centreline length on the specified layer that lies over reference copper by its total trace length on all layers. Express this as a percentage. Length on other layers (`off_layer_mm`) and length over voids on the signal layer (`void_mm`) both reduce coverage. Each signal must meet `min_percent` (0 to 100). The nonnegative integer `max_vias` applies to the whole group.
- Enabling `cover_width: true` or specifying nonnegative `margin_mm` requires `min_percent` of 100. Each signal must then lie over a single continuous region. Omit both options to check centreline coverage and via count only.
- With `cover_width` enabled, the centreline must stay at least half the actual local trace width from a plane boundary. That means 0.10 mm for a 0.20 mm trace or 0.20 mm for a 0.40 mm trace. If `margin_mm` is also set, the larger distance applies. The example requires 0.30 mm for both widths. Endpoints and the edges of holes and slots count.

Look up the signal by name under `stages[].metrics.reference[].by_net`. When either distance test is enabled, the `plane` entry records the following results.

| Field | Interpretation |
|---|---|
| `components` | Number of continuous reference regions under the trace. Point contact alone does not count. |
| `min_margin_mm`, `closest_xy_mm` | The minimum centreline distance and the pair of board coordinates at closest approach. For a span over a void the distance is zero and the pair is `null`. |
| `margin_violation_mm` | Total length on the signal layer failing the distance check, including uncovered spans. Overlapping effects from nearby holes are counted once per span. |
| `limiting` | With `cover_width`, records trace width, required distance, available distance, difference (`slack_mm`) and coordinates at the smallest remaining clearance. A negative difference indicates a shortfall even if centreline coverage is 100%. |

## 4. How a candidate is selected

1. **Prepare the input.** `plan.py` and `pipeline.py` check the outline and pad centres and lock the original tracks and vias on a copy. KiCad refills the zones after any requested additions. Resolve existing DRC errors and exclusions before routing. The initial gap checks cover fixed copper and via-to-pad gaps. This early check omits zone fills.
2. **Run the router.** `krt.py` starts KRT as a separate process. For KRT exit code 3, a `--rails-only` correction is attempted only when all reductions involve requested supply widths and the report shows no relaxed manufacturing constraints or unsupported rules. The original narrowed route cannot be selected. Straightening produces a separate candidate.
3. **Compare the board.** KiCad uses the original project rules and refills zones for each candidate. Changes to components, pads, layers, outline, zone definitions and setup fail the check. Regenerated zone fills and UUIDs for zones and properties are ignored. KouRoute compares locked copper by net, geometry, layer, width and drill, and also checks identifiers for group and length-tuning members. It detects additions to unauthorised nets and new tracks on reserved plane layers.
4. **Run the checks.** Open connections, DRC errors, exclusions, schematic mismatches or violations found by `flight_audit.py` disqualify a candidate. Disabled critical DRC checks also stop processing. Review warnings separately.
5. **Choose a result.** Among passing KRT candidates, minimise DRC warnings, total vias, trace length outside same-net pads and number of trace elements, in that order. Round length to 0.000001 mm for this comparison. An exact tie keeps the earlier candidate. This order does not predict electrical performance.

To compare trace length and switching-loop area after inspection, run [`pareto`](pareto.en.md) on one or more output directories. This leaves the selected board unchanged.

For one open switching-loop leg, [`pareto-route`](pareto.en.md) generates paths that minimize length and area jointly.

A matching `.kicad_dru` is read even without a schematic. `project.py` checks the `(version 1)` declaration, rule structure and presence of constraints. KiCad interprets expressions, constraint names and values. Check custom rules separately using a known violation.

| File or directory | Contents |
|---|---|
| `plan.json`, `start/` | Plan, prepared working copy, `drc.json` and, when requested, `erc.json`. |
| `krt/`, `krt_rails/`, `krt_smooth/` | Board and `run.log` for each executed step. Check `drc.json` after evaluation and KRT's `router.json` for the initial route. |
| `pfr/`, `pfr_smooth/`, `review/` | Optional comparison candidates and edited board under review, depending on the mode. |
| `result.json` | Input hashes, tool versions, `before`, per-candidate `stages[].accepted`, `violations`, `drc`, `metrics` and the chosen stage name in `selected`. Some fields may be missing if processing stopped early. |
| `report.html`, `board.svg` | Results and a board drawing where available. Check `report_error` in `result.json` for rendering failures. |
| `selected/` | Accepted board, original project, custom rules if present, KRT settings and, if requested, schematic and related assets. |

## 5. Troubleshooting

| Exit code | Status or symptom | What to check |
|---|---|---|
| 0 | `prepared`, `checked`, `accepted` | Preparation completed, inspection passed or a KRT result was selected, respectively. |
| 1 | `rejected`, `no_accepted_krt` | Check `stages[].violations`, `drc.json` and `run.log` for each candidate. A process failure or timeout may also leave no accepted result. |
| 2 | `failed` or invocation error | Look at `error` and standard error output. Check the KiCad version, archive, project rules, net names and destination. Failure to create the output directory produces no new report. |

On Linux, `router exited -9` records termination by SIGKILL. The number alone cannot establish whether an out-of-memory (OOM) killer or another source terminated the process. Inspect `run.log` and the candidate's `resources.json`. The latter records lock wait, runtime, exit status, signal, available memory information and changes in accessible OOM counters. Missing counters are null (or an empty object). System-wide and cgroup counters may include events caused by other processes.

By default KouRoute serializes KRT subprocesses for the same Linux user and /tmp namespace. The lock wait and subprocess execution each have the `--timeout` limit. When enough memory is available for concurrent jobs, set `KOUROUTE_KRT_PARALLEL=1` to bypass the lock. This does not change KRT's internal thread count. See [the reproduction experiment](krt-concurrency.en.md).

`--timeout` applies to each KRT step individually. It defaults to 300 seconds. The complete run can take longer. Always choose a fresh output directory when retrying.

### Run local tests

```bash
make verify PYTHON=python OUT=out/verify
```

This runs the unit tests, both PFR demos, comparisons on three boards, a hierarchical schematic, rerouting and placement proposals. Negative tests intentionally print `failed` or `rejected`. Look for a final `PASS verify` and zero exit code. To run again choose a new directory such as `OUT=out/verify2`.

For individual checks use `make test-pipeline PYTHON=python`, `PYTHON=python sh tests/try.sh`, `python tests/run_pipeline.py out/integration` or `python tests/run_project.py out/hierarchy`.

### Checks that remain with the designer

- The supported vias are uniform through vias. Pads and arcs use polygonal or polyline approximations. The reference geometry uses circumscribed 256-sided polygons for round holes and the larger diameter for oval holes. Distances use nominal CAD values without manufacturing tolerances.
- The reference check uses filled zones on the requested layer. It cannot establish electrical continuity through same-net traces or other layers. Evaluate actual return currents, impedance, interlayer coupling, emissions, supply variation and heating separately.
- The sensor example is a synthetic board with a fixed trace. The 0.6 mm MOTOR width tests change detection. For hardware, confirm the stackup and fabrication rules, inspect preserved RF and power paths, check mechanical fit and measure noise under the same optical input, supply and communication conditions.
