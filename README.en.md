# KouRoute — routing and reviewing KiCad boards

This integration branch also includes pending upstream PR #5 (differential pairs and length matching).

[日本語](README.md) · [Command reference](docs/commands.en.md) · [Development and tests](docs/development.en.md) · [Credits and licenses](THIRD_PARTY.md)

Mitsuhiro Yamazumi develops the `dev/all` fork based on [KouRoute 0.7.0 by Kouhei](https://github.com/kouhei1970/KouRoute/tree/fe06d8e1f7b2ee1f320a697cab5be3c50c1c5902). Use **KiCadRoutingTools (KRT)** to route a placed board. KouRoute checks each candidate against the original project rules and the limits you specify. On an already routed board, you can retain existing copper and reroute selected sections.

For example, you can keep a motor trace fixed, set a minimum separation from a sensor signal, then check whether adjacent ground copper covers the full signal width. These geometry checks complement KiCad's design rule check (DRC). Noise, impedance and current capacity require separate evaluation.

## Try the examples

Work from the repository root. The KRT workflow was tested on Linux x86_64 with Python 3.12 and KiCad CLI 10.x. Install KiCad separately. Set up the Python environment with the following commands.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-pipeline.txt
python -m kouroute doctor --profile audit
```

### Route the four-layer sensor board with KRT

Download the Plugin and Content Manager (PCM) ZIP from the [KRT 0.25.1 release](https://github.com/drandyhaas/KiCadRoutingTools/releases/tag/v0.25.1) and substitute its path below. KouRoute verifies the SHA-256 digest before using the archive.

```sh
export KRT_PCM=/path/to/KiCadRoutingTools-0.25.1.zip
python -m kouroute doctor
B=examples/pipeline/drone_sensor
python -m kouroute pipeline "$B.kicad_pcb" -c "$B.json" --out-dir out/sensor
```

Open `out/sensor/report.html` for the decision and the reasons behind it. If a candidate passed, open `out/sensor/selected/drone_sensor.kicad_pcb` in KiCad. The [example plan](examples/pipeline/drone_sensor.json) protects MOTOR and checks separation and reference copper for SENS1 and SENS2. Its dimensions are test values. See [how to configure and interpret the checks](docs/pipeline.en.md).

### Reroute a section across a plane gap without KRT

```sh
D=examples/pipeline/partial
python -m kouroute revise "$D/gap.kicad_pcb" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --out-dir out/repair
```

In [this example](docs/partial.en.md) 1 mm of the 14 mm OUT1 trace crosses a gap in the ground fill. KouRoute retains four segments and replaces the one crossing the gap. Compare the paths in `out/repair/report.html`.

**Use a fresh output location for every run.** The original board and project stay in place. Give `--out-dir` a new directory name. An exit code of zero can mean a successful check, a decision to keep the original or a set of previews. Review any board you plan to use in KiCad before fabrication.

## Choose a workflow

| Task | Command | What to look for |
|---|---|---|
| [Create a plan](docs/pipeline.en.md) | `init-plan` | All nets initially allow new routing. Identify power nets and copper to protect. |
| [Route and compare boards](docs/pipeline.en.md) | `pipeline` | Route with KRT. Add `--compare` to test the built-in router or `--with-schematic` to check the schematic. |
| [Check a routed board](docs/pipeline.en.md) | `pipeline --audit-only` | Existing zones, widths, separation and reference coverage |
| [Compare trace length and switching-loop area](docs/pareto.en.md) | `pareto-route`, `pareto` | Generate Pareto routes for an open leg and compare checked layouts |
| [Measure placement](docs/revision.en.md) | `placement` | Courtyard, edge and pad distances |
| [Review one move or rotation at a time](docs/relocate.en.md) | `relocate` | Independent previews for eligible parts. Combinations are untested. |
| [Place small parts and ICs](docs/builtin.en.md#let-it-place-the-small-parts-too) | `place` | Compare trial routes before detailed routing |
| [Select nets for rerouting](docs/revision.en.md) | `revise` | Preview the scope with `--plan-only` or evaluate KRT trials |
| [Reroute between fixed endpoints](docs/partial.en.md) | `revise --partial` | Keep the layer and width and inspect the replacement path |
| [Use the built-in router](docs/builtin.en.md) | `route` | Preserve existing traces with `--keep-tracks` or select exact nets with `--reroute-net` |
| [Inspect a reference plane](docs/commands.en.md) | `python -m kouroute.reference` | Compare trace width with the adjacent fill saved by KiCad |

For the built-in router (PFR) and placer (KPL) alone, follow the [installation guide](docs/builtin.en.md#install). The [settings for place and route](docs/settings.md#english) use a different format from KRT routing plans.

## Development and distribution

[Development and tests](docs/development.en.md) describes the implementation, local tests and release checks. The source is distributed under the [MIT license](LICENSE). The copyright notices identify Kouhei for the original work and Mitsuhiro Yamazumi for the original contributions to this fork. See [copyright notices, credits for external software and board examples](THIRD_PARTY.md). The distribution excludes KiCad and KRT binaries.
