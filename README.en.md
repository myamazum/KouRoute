# KouRoute

[日本語](README.md)

A small tool that routes KiCad boards for you.

Making a board in KiCad goes in this order: draw the schematic, place the parts on the board, and join the parts with copper tracks (routing). KouRoute does the last step.

1. **Prepare the board in KiCad.** Place the parts, draw the outline of the board, and save. Thin lines (the ratsnest) show which pads still have to be joined. The board is in the file whose name ends in `.kicad_pcb`.
2. **Run KouRoute.** Run one command with that file. KouRoute draws the tracks and then runs KiCad's DRC, the check for tracks that are too close, pads that are not joined, and so on.
3. **Check the result in KiCad.** The routed board is a separate, new file. Open it in KiCad, look at it, and correct it by hand where needed. Your original file does not change.

There are two ways to use it. The recommended one is to [let an AI do it](#let-an-ai-do-it-recommended), from getting KouRoute to routing the board. [Typing the commands yourself](#install) is described below that.

![The four-layer demo after routing](docs/images/demo_4layer.svg)

The demo board (34×26 mm, 4 layers, 47 nets) goes from 116 open connections to 0, with 0 DRC errors, in about 4 seconds including DRC.

## Let an AI do it (recommended)

An AI that can read files and run commands on your computer, such as Claude Code, can do the routing work for you. You prepare the board before, and check the result after.

1. **You: place the parts in KiCad.** Do steps 1 to 5 of [For your own board](#for-your-own-board) and save.
2. **You: ask the AI.** Open the AI on the computer that has KiCad, and give it the text below with the parts in `[ ]` filled in.
3. **The AI: routes the board.** It gets KouRoute, tries it on the demo boards, writes the settings file, routes, and runs the DRC. It may ask you questions, or whether it may install something; read what it asks and answer.
4. **You: check the result in KiCad.** Open the new `_routed.kicad_pcb` and go through "What to check" below.

Text to give to the AI:

```
I have a KiCad board with its parts already placed. Please route it with KouRoute.

- Board: [path of the .kicad_pcb file]
- KouRoute: get https://github.com/kouhei1970/KouRoute and follow the steps in its AGENTS.md.
- Wishes: [for example: GND as a plane on the first inner layer, power tracks 0.5 mm wide; or "none"]
- Do not change the original board file. Put the result in a new file.
- Do not move parts or change the design rules.
- If anything is unclear, ask me before you start routing.
- When you are done, tell me how many connections are open, how many errors there are, and what I should check in KiCad.
```

What to check:

- **Connections and spacing**: run **Inspect → Design Rules Checker** in KiCad again, and see that nothing is unrouted and there are no errors.
- **Power tracks**: are they wide enough for the current? Neither KouRoute nor the AI guarantees that.
- **Large pads**: a pad for heat or ground, such as the one under an IC, may be joined by a single thin track, and the DRC does not object. Add vias where needed.
- **Fast signals**: do USB, camera and similar lines take a detour, and do the two lines of a pair match?
- **Everything else**: show one layer at a time and look for anything odd.

Your original `.kicad_pcb` does not change; KouRoute refuses to save under the name of the input board. An AI can make mistakes, so always check the board yourself before ordering it.

The steps written for the AI are in [AGENTS.md](AGENTS.md). This was tried with Claude Code and the four-layer demo board, from getting KouRoute to the final report (Ubuntu 24.04, KiCad 7.0.11). The commands in the steps also run with KiCad 8 to 11. Other AIs have not been tried yet.

## What it does

- **Routes** every net with negotiated congestion (PathFinder) and A* search
- **Drops plane nets** such as GND to an inner plane through a via next to each pad
- **Checks and repairs**: runs KiCad's DRC, removes only the tracks that break a rule, and routes those again
- **Continues a partly routed board** with `--keep-tracks`
- **Reads the outline, layers, net classes and spacing from the `.kicad_pcb` and `.kicad_pro`**; a settings file only holds what you want to change

## Install

From here on, this is about typing the commands yourself.

You need:

- KiCad 10 or later (KouRoute uses its `kicad-cli`). KiCad 7 to 9 should work too if Python can import `pcbnew`
- Python 3.8 or later with numpy
- a C compiler and make

In your copy of this repository, run the lines below. They build the router, run the self-tests, route both demo boards and end with `OK` or `NG`.

```
cd KouRoute
python3 -m venv venv
venv/bin/pip install numpy
PYTHON=venv/bin/python sh tests/try.sh
```

- **macOS**: if `cc` and `make` are missing, run `xcode-select --install` first. `kicad-cli` is found inside `/Applications/KiCad`.
- **KiCad somewhere else**: set `KICAD_CLI=/path/to/kicad-cli`. This also picks one of several installed versions.

In the examples below, `python3` means the Python that has numpy (`venv/bin/python` after the steps above).

### KiCad versions, and what was tested

As of 26 December 2026:

| KiCad | DRC and zone filling | Tested |
|---|---|---|
| 11 development build (nightly of 25 December 2026, `11.0.0-rc1-489-ged28852a11`) | `kicad-cli` | macOS 27: both demo boards and the hard KouESC example. RC1 itself and the final release have not been tried |
| 10 (latest stable; [10.0.9 was released on 12 December 2026](https://www.kicad.org/blog/2026/12/KiCad-10.0.9-Release/)) | `kicad-cli` | 10.0.9 (macOS 27) and 10.0.8 (Ubuntu 27.04, in development): both demo boards and the hard KouESC example |
| 9 | `pcbnew` | 9.0.8 (Ubuntu 26.04): both demo boards and the hard KouESC example |
| 8 | `pcbnew` | 8.0.8 (Ubuntu 25.04): both demo boards and the hard KouESC example |
| 7 | `pcbnew` | 7.0.11 (Ubuntu 24.04): both demo boards and the hard KouESC example |

- With every version in the table, all three boards ran from start to end and finished with nothing open and no DRC errors.
- KiCad 11 was installed next to 10, in a different place. In that case, set `KICAD_CLI` to the `kicad-cli` of 11; otherwise the 10 in the usual place is used.
- The `pcbnew` Python module is [planned to be removed in KiCad 11](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/). KouRoute therefore reads and writes the board file itself, and does not use `pcbnew` from KiCad 10 on.
- Windows, and KiCad 11 on Linux, have not been tried. Reports are welcome, whether it worked or not.

## Use

```
python3 kouroute route examples/demo_4layer.kicad_pcb -c examples/demo_4layer.json
```

The input board is never changed. The demo boards are made-up circuits drawn by `examples/make_demo.py`. These files appear next to it:

| File | Contents |
|---|---|
| `demo_4layer_routed.kicad_pcb` | the routed board |
| `demo_4layer_routed_drc.json` | KiCad's DRC report |
| `demo_4layer_routed.svg` | a picture of every layer |
| `demo_4layer_routed_result.json` | open connections, errors, track and via counts |
| `demo_4layer_routed_kouroute/` | intermediate files and logs; safe to delete |

The exit code is 0 when nothing is open and there is no routing error, otherwise 1.

### For your own board

First, do this in KiCad:

1. Draw the schematic, then use **Tools → Update PCB from Schematic** in the PCB editor to bring the parts and their connections onto the board.
2. Place the parts. You do not have to draw any tracks.
3. Draw the outline of the board on the `Edge.Cuts` layer, as a line without gaps.
4. Set the design rules (track width, spacing and so on) and the net classes in **File → Board Setup**.
5. Save. Keep the board file (`.kicad_pcb`) and the project file (`.kicad_pro`), which holds the design rules, in the same folder.

Then run KouRoute:

```
python3 kouroute route YOUR_BOARD.kicad_pcb -c YOUR_SETTINGS.json
```

- **Settings file**: with four or more layers and a plane such as GND, name that net and its layer (see Settings below). For a two-layer board you can leave out `-c` and what follows.
- **Tracks you have already drawn** are removed and routed again. Add `--keep-tracks` to keep them.

Open the resulting `YOUR_BOARD_routed.kicad_pcb` in KiCad and look at it.

Other commands:

```
python3 kouroute drc BOARD.kicad_pcb              # DRC only
python3 kouroute render BOARD.kicad_pcb OUT.svg   # picture only
```

## Settings

These three cover most boards; all keys are in [docs/settings.md](docs/settings.md#english).

```json
{
  "planes": {"GND": "In1.Cu"},
  "net_rules": [
    {"nets": ["VBAT", "+5V"], "width": 0.5, "clearance": 0.2},
    {"nets": "+3V3", "width": 0.25, "retry_width": 0.15}
  ],
  "pours": [{"net": "GND", "layers": ["F.Cu", "B.Cu"]}]
}
```

- `planes`: nets carried by a plane, and the layer of that plane
- `net_rules`: width and spacing per net; `retry_width` is used where the full width could not get through
- `pours`: zones added after routing

## Check an adjacent reference plane (optional)

Refill zones and save the board in KiCad. This read-only check uses saved fills to test whether the adjacent reference copper covers the full trace width. Only this command requires Shapely 2.x with GEOS 3.10 or later.

```sh
python3 -m pip install 'shapely>=2,<3'
python3 -m kouroute.reference BOARD.kicad_pcb --layer F.Cu --plane In1.Cu --reference GND --net CLK --margin-mm 0.1
```

Repeat `--net` for additional exact net names. Each signal must lie over one connected region of copper. The centreline distance to each edge or hole must be at least half the local width or `--margin-mm` (default 0), whichever is greater. Signal vias and traces on other layers fail this single-layer check.

In the JSON output, `percent` measures centreline coverage. Even 100% can leave a trace edge uncovered. Each net reports its minimum centreline distance as `plane.min_margin_mm` and the affected length on the chosen layer as `plane.margin_violation_mm`. Exit codes are 0 for a pass, 1 for violations and 2 for invalid input or missing data such as zone fills.

The calculation uses saved zone fills only, approximates arcs with polylines and treats all drills as through holes. It cannot determine whether fills are current, check electrical connectivity or predict return currents or impedance.

## How it works

![Overlaps disappear over the iterations](docs/images/negotiation.svg)

1. **Grid.** The board becomes a 0.05 mm grid per routing layer. Each cell records which net may put a track centre or a via there, with width and spacing already included.
2. **Negotiation.** All nets are first routed along their cheapest path, overlaps allowed. Contested cells (yellow) then get more expensive in every iteration, and they remember it. Nets that have another way move aside; nets that have none stay.

   `cost = distance × (layer cost + history) × (1 + congestion weight × nets using the cell)`

3. **Search.** One path is an A* search over 8 directions and layer changes. A net with many pads grows as a tree towards the nearest open pad. A plane net only looks for the nearest place for a via.
4. **Back to KiCad.** The paths become tracks and vias. KiCad's DRC decides; whatever breaks a rule is removed and routed again. From the third round, nets close to an open pad are ripped up as well.

The router itself, [`src/pfr.c`](src/pfr.c), is one C99 file that knows nothing about KiCad. Its input format is described in the file.

## Track record

All numbers are counted by KiCad's DRC.

| Board | Layers | Nets | Open connections (before→after) | DRC errors | Time |
|---|---|---|---|---|---|
| `demo_2layer` (30×22 mm) | 2 | 17 | 31→0 | 0 | about 1 s |
| `demo_4layer` (34×26 mm) | 4 | 47 | 116→0 | 0 | about 4 s |
| [Hard example `kouesc_hard`](examples/kouesc_hard/README.en.md) (45×61.5 mm, placement of a controller for four motors) | 6 | 191 | 499→0 | 0 | about 4.5 to 7 min |

> **`kouesc_hard` is untested and is not manufacturing data.** It is the placement of KouESC, a board the author is still designing, with its tracks and copper areas removed. The high-current copper is missing. Do not order it, and do not connect a motor or a battery to it.

- Times depend on the computer. Those of the demos are from KiCad 7.0.11, that of `kouesc_hard` is the range over KiCad 7 to 11. The KouESC placement had been improved while routing with an earlier version.
- An earlier version of KouRoute was used to design the author's flight controller KouFC (4 layers) and KouESC (6 layers). Both ended with nothing open and no DRC errors, but some parts were moved and some connections were fixed one by one on the way.
- An attempt to route KouESC on 4 layers stopped with 28 connections open, so it was changed to 6.
- **None of these boards has been built and powered yet.** They are checked up to DRC only.

### Compared with other tools

On 26 December 2026, `kouesc_hard` was routed with three tools. Every result was counted by the DRC of KiCad 10.0.8 with the same design rules.

All tracks 0.1 mm:

| Tool | Open connections | DRC errors | Vias | Total track length |
|---|---|---|---|---|
| KouRoute 0.1.0 | 0 | 0 | 740 | 3315 mm |
| [Freerouting](https://github.com/freerouting/freerouting) 2.6.0 | 0 | 0 | 499 | 4759 mm |
| [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) (`9704b2a`, 26 December) | 2 | 0 | 661 | 3862 mm |

Power and motor tracks 0.12 to 0.3 mm (the widths in `kouesc_hard.json`):

| Tool | Open connections | DRC errors | Vias | Total track length |
|---|---|---|---|---|
| KouRoute 0.1.0 | 0 | 0 | 756 | 3686 mm |
| Freerouting 2.6.0 | 1 | 0 | 541 | 4882 mm |
| KiCadRoutingTools `9704b2a` | 7 | 0 | 740 | 4309 mm |

- **This comparison favours KouRoute.** The placement had been improved while routing with an earlier version of KouRoute. Other boards may give a different order.
- It is one board only. The other two tools ran close to their default settings; someone who knows them well may get better results.
- **Same for all**: GND on a plane on inner layer 1, 0.45 mm vias (0.2 mm holes) that may sit in pads, no parts moved.
- **Vias in pads**: with 0.1 mm tracks, Freerouting used none. KouRoute put 410 of its 740 vias in pads, KiCadRoutingTools 237 of 661. Such vias have to be filled and capped, so in this respect the Freerouting result is easier to manufacture.
- With the wider tracks, Freerouting was stopped at a limit of 50 minutes.
- By default, KiCadRoutingTools added a VBAT plane on inner layer 4 and ran a few signals on inner layer 1.
- For boards that need differential pairs or length matching, KiCadRoutingTools is the better choice, because it can do both.

## Limits

- No differential pairs and no length matching. Route fast signals such as USB or camera lines by hand and keep them with `--keep-tracks`.
- Current is not considered. Make high-current paths first, with zones or wide tracks.
- No vias for heat or high current are added to large pads, such as those under ICs. Even with `via_in_pad`, such a pad may get no via at all. Place them in KiCad first and keep them with `--keep-tracks`, or add them afterwards.
- Parts are not moved. When open connections stop falling, moving parts in the crowded area helps more than running longer.
- Through vias only.
- Tracks sit on the 0.05 mm grid.
- Custom rules (`.kicad_dru`) are not read while routing. The DRC does apply them, so tracks that break one are removed and routed again.
- Not supported: file formats of KiCad 5 and older, scaled footprints, ellipses on copper layers.
- Large boards take time.

Always check an autorouted board yourself before ordering it.

## References

- L. McMurchie, C. Ebeling, "PathFinder: A Negotiation-Based Performance-Driven Router for FPGAs", FPGA '95, 1995. [doi:10.1145/201310.201328](https://doi.org/10.1145/201310.201328)
- P. E. Hart, N. J. Nilsson, B. Raphael, "A Formal Basis for the Heuristic Determination of Minimum Cost Paths", 1968. [doi:10.1109/TSSC.1968.300136](https://doi.org/10.1109/TSSC.1968.300136)
- C. Y. Lee, "An Algorithm for Path Connections and Its Applications", 1961. [doi:10.1109/TEC.1961.5219222](https://doi.org/10.1109/TEC.1961.5219222)

## License

[MIT](LICENSE). Author: こうへい (Kouhei)

The footprints from the official KiCad libraries inside the board of `examples/kouesc_hard` stay under the [KiCad library license](https://www.kicad.org/libraries/license/index.html) (CC-BY-SA 4.0 with an exception for use in designs).

KiCad is not included. It is separate software under the [GPL v3 or later](https://www.kicad.org/about/licenses/); KouRoute calls the `kicad-cli` (the Python module with KiCad 7 to 9) of the KiCad you have installed. KiCad asks Python plugins in its official repository to use an [open-source license compatible with the GPL](https://dev-docs.kicad.org/en/addons/).

KouRoute is not an official KiCad project.
