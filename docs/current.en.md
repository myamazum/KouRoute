# KouESC DC audit and three-objective search

[日本語](current.ja.md) · [Routed example](../examples/kouesc_hard/pareto/README.en.md)

Research example only. Do not fabricate or energize these boards. An exit code of zero and `MODEL_ONLY` report a completed calculation. They confer no current rating or manufacturing approval.

Use the dependencies of the routed example plus a Python interpreter with KiCad 10 pcbnew. Tested on Linux with KiCad 10.0.8. Use fresh output directories. Skip the first make command if its verified output already exists.

```sh
export KICAD_PYTHON=/usr/bin/python3 OPENBLAS_NUM_THREADS=1
make verify-kouesc OUT=out/esc PYTHON=venv/bin/python
venv/bin/python -m kouroute current-audit out/esc/kouesc/area.kicad_pcb --out-dir out/audit
make verify-kouesc-current OUT=out/esc PYTHON=venv/bin/python
```

The audit refills a copy with its project rules and runs DRC. This prototype assumes the bundled six-layer layout, part and pin names, SMD contacts, uniform through vias and a 0.20 mm finished bore. Custom rules, copper graphics, blind vias, unused land removal and conductive fills are outside scope. Use `-c` with a copy of [config.json](../kouroute/current/config.json) or pass `--config` to `python -m examples.kouesc_hard.pareto.three INPUT --out-dir OUTPUT`.

Each motor sources 10 A through one phase and sinks it through another. The sheet network uses 35/18 µm outer/inner foil, a 20 µm barrel wall, five equal layer intervals and 60 °C copper. Surface contacts are equipotential. The `--uniform` sensitivity run distributes current over terminal nodes except at R10–R13. Four 1 mΩ input resistors affect current division, with component losses excluded. Superpose currents before calculating power on shared planes. A steady 2-D plate with both faces cooled and insulated edges estimates board rise from copper loss. Extreme rises exceed the constant-property approximation. Neither PWM, device heat, junction temperatures nor cooling via external conductors is modeled.

For each of seven via layouts, recompute shared plane losses and representative loop paths on refilled copper. Keep the original loop ports and avoid new holes. The original vias stay. Generated options change locations and counts of additional vias and some bottom-side feeder tracks. Choose each phase bridge from three existing alternatives. Each phase conducts in each direction in one third of the 1,296 four-motor states. With independent corridors and imposed loads, trace length, projected area and mean copper loss are additive once the shared terms are fixed. The dynamic program retains one witness for each nondominated score in nm, µm² and nW. The frontier is conditional on the finite input choices. Trace length excludes barrel depth. Projected area does not predict inductance.

Read `front.csv` and `front.json` under the output directory. The highlighted design minimizes mean loss among frontier points satisfying the original area design's loop total on both the 0.025 and 0.05 mm grids. Each via layout and the final saved board undergo DRC. Individual combinations do not each run DRC. Check `result.json` and `candidate/audit/` for the independent re-evaluation. Use `states.csv` for loss and equivalent drop, `phase.csv` for phase resistances, `via_envelope.csv` for maxima across all states, and `thermal.csv` for the maximum-loss states and a fixed U-to-W case. The default 5 mV and 20 mW per via, 200 mV loop drop and 20 K rise are illustrative thresholds. The example still exceeds them.

## Constrained search

Run `make verify-kouesc-constrained OUT=out/esc PYTHON=venv/bin/python` on the same verified inputs, or use `python -m examples.kouesc_hard.pareto.constrained INPUT --out-dir OUTPUT --config CONFIG`. Use a fresh directory. For a single board add `--all-states` to `current-audit` and read `constraints.json`. Its exit status only indicates completion.

The experiment reroutes two In2.Cu voltage-sense segments at M2-V, adds escape copper and vias at five shunts, and preserves the twelve 2 mm trunks. KiCad checks the previous design and all nine combinations of three via layouts and three whole-board route patterns. The optimizer filters completed designs before Pareto reduction. The Python search exits 1 with `NO_FEASIBLE_CANDIDATE` and an empty front in `result.json` for the default 10 A per motor. Execution errors can also give nonzero status, so require the final JSON. No failing layout is promoted.

The illustrative 4 A cap rounds down the 4.16 A full-barrel estimate from the voltage and power limits. Change `via_limit_A` to set it. The 5 mV, 20 mW and 20 K per-via limits apply to modeled power, return, phase and shunt nets. The thermal value is board rise at the via centre. Overall limits are 200 mV equivalent drop and 20 K maximum board rise. The largest configured film coefficient (60 W/m²/K on each face by default) is used for all 1,320 states. Use a singleton list for other cooling scenarios. A quadratic expansion of Joule heating preserves shared-current cross terms. The solver checks power, heat balance and direct reference solves.

Inspect `comparison.csv` and each layout's `audit/via_constraints.csv`. `fixed_shunt_exclusions` records an overcurrent independent of the PH bridge choices under imposed currents. This also rules out the 3^12 labels per affected profile under these assumptions. `scaled_2A_front` and `model_ceiling_A` use current scaling at constant resistance and cooling. These are model results only. See [Japanese details](current.ja.md).
