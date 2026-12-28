# KouRoute

[日本語](README.md)

A small tool that routes KiCad boards for you.

Making a board in KiCad goes in this order: draw the schematic, place the parts on the board, and join the parts with copper tracks (routing). KouRoute does the last step. Since 0.2.0 it can also [place the small parts](#let-it-place-the-small-parts-too) before that, since 0.4.0 [ICs and transistors as well](#let-it-place-ics-and-transistors-too), and since 0.5.0 [parts that are not placed yet](#everything-from-placing-the-parts-to-routing).

1. **Prepare the board in KiCad.** Place the parts, draw the outline of the board, and save. Thin lines (the ratsnest) show which pads still have to be joined. The board is in the file whose name ends in `.kicad_pcb`.
2. **Run KouRoute.** Run one command with that file. KouRoute draws the tracks and then runs KiCad's DRC, the check for tracks that are too close, pads that are not joined, and so on.
3. **Check the result in KiCad.** The routed board is a separate, new file. Open it in KiCad, look at it, and correct it by hand where needed. Your original file does not change.

There are two ways to use it. The recommended one is to [let an AI do it](#let-an-ai-do-it-recommended), from getting KouRoute to routing the board. [Typing the commands yourself](#install) is described below that.

![The four-layer demo after routing](docs/images/demo_4layer.svg)

The demo board (34×26 mm, 4 layers, 47 nets) goes from 116 open connections to 0, with 0 DRC errors, in about 4 seconds including DRC.

## Let an AI do it (recommended)

An AI that can read files and run commands on your computer, such as Claude Code, can do the work for you. Choose how much it does:

- [Everything, from placing the parts to routing](#everything-from-placing-the-parts-to-routing): you draw the outline and say where you want the connectors.
- [Routing only](#routing-only): you place the parts.

### Everything, from placing the parts to routing

The AI decides where every part goes, connectors and mounting holes included.

1. **You: load the schematic into the board.** In KiCad's PCB editor, run **Tools → Update PCB from Schematic**. The parts can stay in the heap in which KiCad drops them.
2. **You: draw the outline** as a closed line on `Edge.Cuts`. Under **File → Board Setup**, set the number of layers and the design rules of your board house (smallest width and spacing), and save.
3. **You: flip the parts that go on the back.** Select them and press F. Neither the AI nor KouRoute changes the side of a part.
4. **You: ask the AI.** Give it the text below with the parts in `[ ]` filled in.
5. **The AI: places and routes.** It reads the circuit, chooses places for the connectors and which parts belong together, looks at the picture of the placement and improves it, then routes.
6. **You: check the result in KiCad** with "What to check" below.

![The parts of the demo as the AI placed them; front above, back below](docs/images/placement_all.svg)

The parts of the demo, which had been in a heap beside the outline, as the AI placed them. The only wishes were J1 at the bottom and J2 at the top.

Text to give to the AI:

```
I have a KiCad board with an outline, but its parts are not placed yet.
Please do everything with KouRoute, from placing the parts to routing.

- Board: [path of the .kicad_pcb file] (the schematic is in the same folder)
- KouRoute: get https://github.com/kouhei1970/KouRoute and follow the steps in its AGENTS.md for "Place everything, then route".
- Connectors and holes: [for example: USB on the left edge, motor pads on the right, holes in the corners; or "you decide"]
- High current: [for example: the motor lines carry 3 A, copper 2 mm wide; or "none"]
- Other wishes: [for example: GND as a plane on the first inner layer, the sensor in the middle; or "none"]
- Do not change the original board file. Put the results in new files. Do not change the design rules or the side of any part.
- Ask me everything you need to know at once, before you start. After that, decide yourself and go on to the end.
- When you are done, show me the pictures of the placement and of the tracks, and tell me what you decided yourself, how many connections are open, how many errors there are, and what I should check in KiCad.
```

### Routing only

You prepare the board before, and check the result after.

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

### What to check

- **Places of the parts** (if the AI placed them): do the connectors face the right way, and is there room for plugs and screwdrivers? Look closely at parts that get hot, switching regulators, antennas and sensors. KouRoute knows nothing about noise or heat.
- **Connections and spacing**: run **Inspect → Design Rules Checker** in KiCad again, and see that nothing is unrouted and there are no errors.
- **Power tracks**: are they wide enough for the current? Neither KouRoute nor the AI guarantees that.
- **Large pads**: a pad for heat or ground, such as the one under an IC, may be joined by a single thin track, and the DRC does not object. Add vias where needed.
- **Fast signals**: do USB, camera and similar lines take a detour, and do the two lines of a pair match?
- **Everything else**: show one layer at a time and look for anything odd.

Your original `.kicad_pcb` does not change; KouRoute refuses to save under the name of the input board. An AI can make mistakes, so always check the board yourself before ordering it.

The steps written for the AI are in [AGENTS.md](AGENTS.md). "Routing only" was tried with Claude Code and the four-layer demo board, from getting KouRoute to the final report (Ubuntu 24.04, KiCad 7.0.11). "Everything" was tried with the same demo, its parts in a heap beside the outline, by giving it to a Claude agent with KouRoute already downloaded. It chose the places of the connectors and holes too, and ended with nothing open and no DRC errors. That is one board of 34 × 26 mm with 37 parts, and a person still had to check things such as the direction of the connectors. The commands in the steps also run with KiCad 8 to 11. Other AIs have not been tried yet.

## What it does

- **Routes** every net with negotiated congestion (PathFinder) and A* search
- **Drops plane nets** such as GND to an inner plane through a via next to each pad
- **Checks and repairs**: runs KiCad's DRC, removes only the tracks that break a rule, and routes those again
- **Places parts** (optional): moves capacitors and resistors to where the board is easier to route, and ICs and transistors too if you ask for it. Connectors and holes go to the coordinates you give; the side each part is on is up to you
- **Continues a partly routed board** with `--keep-tracks`
- **Reads the outline, layers, net classes and spacing from the `.kicad_pcb` and `.kicad_pro`**; a settings file only holds what you want to change

## Install

From here on, this is about typing the commands yourself.

You need:

- KiCad 10 or later (KouRoute uses its `kicad-cli`). KiCad 7 to 9 should work too if Python can import `pcbnew`
- Python 3.8 or later with numpy
- a C compiler and make

In your copy of this repository, run the lines below. They build the programs, run the self-tests, route both demo boards, place the small parts of one of them anew and route it again, and end with `OK` or `NG`.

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

- With every version in the table, all three boards ran from start to end and finished with nothing open and no DRC errors. The table is about routing (`route`).
- Placement (`place`) was tried with KiCad 7.0.11, 8.0.8, 9.0.8 and 10.0.8 on Linux: the four-layer demo placed anew, the same demo starting with its parts in a heap, and the hard KouESC example as placed by `place` were all routed to nothing open and no DRC errors in every version. Placement has not been tried on macOS or with KiCad 11 yet. The way KiCad 11 writes places is covered by a small test file.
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

### Let it place the small parts too

You place the large parts, such as ICs and connectors; KouRoute places the small ones, such as capacitors and resistors. `place` makes a new board, and `route` then routes that one.

```
python3 kouroute place examples/demo_4layer.kicad_pcb -c examples/demo_4layer.json
python3 kouroute route examples/demo_4layer_placed.kicad_pcb -c examples/demo_4layer.json
```

![The small parts of KouESC before and after](docs/images/placement.svg)

This is the [hard example](examples/kouesc_hard/README.en.md), now and new. Blue parts have moved, grey ones have not. The back is drawn as seen through the board from the front.

For your own board:

1. Put the large parts where they belong. Lock parts in KiCad that must not move.
2. Put the small parts anywhere inside the outline, on the side you want them on. **They stay on that side.**
3. Do not draw tracks yet. A board with tracks is refused, unless you add `--drop-tracks` to leave them out.
4. Say in the settings which parts belong close together. This example keeps gate resistors within 2.5 mm of their transistors:

```json
{
  "place": {
    "parts": ["*_0402*"],
    "near": [{"part": "R*", "to": "Q*", "nets": "GATE*", "mm": 2.5}]
  }
}
```

- `parts`: the parts to place, by footprint name or reference. Default: 0402 and 0201 resistors, capacitors and inductors
- `near`: which part belongs close to which. It is a goal; in a crowded place the part may end up farther away. Parts that miss it by more than 1 mm are listed at the end
- `mirror`: `"x"` keeps left and right mirrored, `"y"` top and bottom, `"xy"` both

The other keys are in [docs/settings.md](docs/settings.md#placement).

You get the board (`_placed.kicad_pcb`), a picture of before and after (`_placed.svg`) and the numbers (`_placed_result.json`). The input board is not changed.

**Always look at the placement before you route it.** KouRoute only looks at overlaps, wire length, crowding, the distance from the supply pins of ICs to capacitors, and what you wrote under `near`. It does not know what a part is for, and knows nothing about noise, heat or the size of current loops.

### Let it place ICs and transistors too

Parts listed under `large` in the settings move as well, whatever they are. The large parts are placed first, the small ones after them.

```
python3 kouroute place examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard_all.json -o out/kouesc_all.kicad_pcb --seeds 8
```

![KouESC before and after, with FETs and ICs placed too](docs/images/placement_large.svg)

- **Yours to decide**: where connectors, mounting holes and pads for wires are, and the side of every part. Set the places in KiCad, or give coordinates with `at` in the settings.
- **Parts that are not placed yet** may stay in the heap beside the outline. If a part there is in none of `parts`, `large` and `at`, KouRoute stops and names it.
- **Write the rules of your circuit into the settings.** KouRoute does not understand the circuit; without rules it only sees what is connected to what.

```json
{
  "place": {
    "large": ["U*", "Q*", "L*", "C*", "R*"],
    "near": [
      {"part": "Q*", "to": "J*", "nets": "MOTOR_*", "mm": 10, "weight": 3},
      {"part": "L*", "to": "U*", "nets": "SW", "mm": 3.5}
    ],
    "apart": [{"part": "L*", "from": "Y*", "mm": 5}],
    "short": [{"nets": "MOTOR_*", "weight": 2}],
    "wide": [{"nets": "MOTOR_*", "parts": ["Q*", "J*"], "width": 2.0}]
  }
}
```

- `large`: large parts that may move
- `at`: parts with a set place, e.g. `[{"part": "J1", "x": 17, "y": 24.4, "angle": 90}]`; the coordinates are the middle of the part
- `near`: parts that belong together; a larger `weight` makes a goal win over others
- `apart`: parts to keep away from each other
- `short`: nets that should be especially short
- `wide`: nets with a high current. Room is kept for a wide strip of copper, which is drawn as a zone; `route` goes around it

All of these are goals. Only overlaps and the smallest gap are hard rules. The [settings for KouESC](examples/kouesc_hard/kouesc_hard_all.json) are a full example.

Other commands:

```
python3 kouroute parts BOARD.kicad_pcb            # list the parts: value, size, place, nets
python3 kouroute drc BOARD.kicad_pcb              # DRC only
python3 kouroute render BOARD.kicad_pcb OUT.svg   # picture only
```

## Placement review and movement proposals (optional)

These commands evaluate a board without changing the existing `place` or `route` commands. They require Shapely 2.x with GEOS 3.10 or later.

```sh
python3 -m pip install 'shapely>=2,<3'
python3 -m kouroute.placement examples/placement_review/signals.kicad_pcb -c examples/placement_review/placement.json
python3 -m kouroute.relocate examples/placement_review/signals.kicad_pcb -c examples/placement_review/relocate.json --out-dir trial
```

- `placement` measures pad-to-pad distance, net span and half-perimeter wirelength (HPWL), courtyard gaps and board-edge gaps. It reports violations of specified limits as JSON. Exit status is 0 for pass, 1 for a violation, and 2 for an invalid or unsupported input.
- `relocate` moves one explicitly selected component at a time. Candidates shorten the sum of specified pad distances without increasing any of them. It checks board edges, courtyards, pads, existing copper, drills and keepouts geometrically. Locked or grouped parts and parts attached to locked copper are excluded.
- The previews preserve existing tracks and vias and are independent, not cumulative. See `trial/result.json` and `trial/preview/`. Rerouting, zone refill and KiCad DRC are required before use. No candidate is applied to the source or selected automatically. Exit 2 means failure; partial previews must not be adopted.

The included example tested 48 positions for TP2, found 20 feasible improvements, and wrote three previews: pad distance from 14.0 mm to 12.0, 12.5 and 12.51 mm. These are not routed lengths or electromagnetic measurements. No side changes are proposed; missing courtyards prevent relocation.

See [docs/placement-review.md](docs/placement-review.md) for settings and reproduction. Run `make -f tests/pr-placement-review.mk test`.

## Settings

For routing, these three cover most boards; all keys are in [docs/settings.md](docs/settings.md#english).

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

## How it works

![Overlaps disappear over the iterations](docs/images/negotiation.svg)

1. **Grid.** The board becomes a 0.05 mm grid per routing layer. Each cell records which net may put a track centre or a via there, with width and spacing already included.
2. **Negotiation.** All nets are first routed along their cheapest path, overlaps allowed. Contested cells (yellow) then get more expensive in every iteration, and they remember it. Nets that have another way move aside; nets that have none stay.

   `cost = distance × (layer cost + history) × (1 + congestion weight × nets using the cell)`

3. **Search.** One path is an A* search over 8 directions and layer changes. A net with many pads grows as a tree towards the nearest open pad. A plane net only looks for the nearest place for a via.
4. **Back to KiCad.** The paths become tracks and vias. KiCad's DRC decides; whatever breaks a rule is removed and routed again. From the third round, nets close to an open pad are ripped up as well.

The router itself, [`src/pfr.c`](src/pfr.c), is one C99 file that knows nothing about KiCad. Its input format is described in the file.

**Placement** (`place`) is separate. [`src/kpl.c`](src/kpl.c) moves parts by simulated annealing; if ICs and other large parts may move, they are placed first, without the small ones. The cost counts wire length, crossings, crowding (including room for vias), the distance from supply pins to capacitors, the `near` goals, the gaps between parts and the room in front of IC pins. Mirrored parts move as one group. This is done six times with different random numbers; each result is routed for eight rounds on a coarse grid, and the one with the fewest contested cells is kept; missed `near` goals and long `short` nets count as extra cells.

## Track record

All numbers are counted by KiCad's DRC.

| Board | Layers | Nets | Open connections (before→after) | DRC errors | Time |
|---|---|---|---|---|---|
| `demo_2layer` (30×22 mm) | 2 | 17 | 31→0 | 0 | about 1 s |
| `demo_4layer` (34×26 mm) | 4 | 47 | 116→0 | 0 | about 4 s |
| `demo_4layer`, 24 small parts placed anew with `place` | 4 | 47 | 116→0 | 0 | about 10 s |
| [Hard example `kouesc_hard`](examples/kouesc_hard/README.en.md) (45×61.5 mm, placement of a controller for four motors) | 6 | 191 | 499→0 | 0 | about 4.5 to 7 min |

> **`kouesc_hard` is untested and is not manufacturing data.** It is the placement of KouESC, a board the author is still designing, with its tracks and copper areas removed. The high-current copper is missing. Do not order it, and do not connect a motor or a battery to it.

- Times depend on the computer. Those of the demos are from KiCad 7.0.11, that of `kouesc_hard` is the range over KiCad 7 to 11. The KouESC placement had been improved while routing with an earlier version.
- An earlier version of KouRoute was used to design the author's flight controller KouFC (4 layers) and KouESC (6 layers). Both ended with nothing open and no DRC errors, but some parts were moved and some connections were fixed one by one on the way.
- An attempt to route KouESC on 4 layers stopped with 28 connections open, so it was changed to 6.
- **None of these boards has been built and powered yet.** They are checked up to DRC only.

### With the small parts placed anew

On `kouesc_hard`, the placement the author had improved by hand is compared with one where `place` put its 211 small parts. Same computer (Linux, 4 cores, KiCad 7.0.11), same settings.

| | The author's placement | Small parts placed by `place` |
|---|---|---|
| Open connections / DRC errors | 0 / 0 | 0 / 0 |
| Total track length | 3635 mm | 2924 mm (20% shorter) |
| Vias | 765 | 645 (16% fewer) |
| Time for routing | 460 s | 400 s (and 76 s for the placement) |
| Supply pin of an IC to the nearest capacitor (median) | 6.4 mm | 3.2 mm |
| Gate resistor to its transistor (median, largest) | 2.4 mm, 9.4 mm | 2.0 mm, 3.9 mm |

- With KiCad 10.0.8 on the same computer: nothing open, no errors, 645 vias, 388 s.
- A second placement by this version, from other random numbers, also ended with nothing open and no errors (2988 mm, 674 vias).
- The table shows 0.2.0. With 0.4.0, one placement of only the small parts ended with nothing open and others with two connections open. If that happens, place again with another `--seed`, or let the FETs and ICs move too, as below.
- Only this example and the four-layer demo were tried. Other boards may not get better.
- Shorter wires and fewer crossings alone made routing harder. The cost therefore also counts room for vias, room around ICs and gaps between parts, and the trial routing has the last word.
- Neither placement has been built.

### With ICs and transistors placed anew

On the same board, everything but the connector, the pads for wires and the mounting holes was placed anew: 309 parts, 98 of them large, with the settings in [`kouesc_hard_all.json`](examples/kouesc_hard/kouesc_hard_all.json). They also ask for 12 strips of copper from the FETs to the motor pads (goal: 2 mm wide) and a VBAT plane on inner layer 4. Same computer and KiCad as above; `place` chose this one out of eight.

| | The author's placement | Placed by `place` |
|---|---|---|
| Open / DRC errors | 2 / 0 | 0 / 0 |
| 12 strips of motor copper | 8 at 2 mm, 2 narrow to 1.7 mm and 2 to 1.1 mm | 10 at 2 mm, 2 narrow to 1.4 mm |
| Track length, without the strips | 4255 mm | 2515 mm |
| Vias | 747 | 665 |
| FET to motor pad (median, largest) | 10.7 mm, 20.0 mm | 8.2 mm, 10.8 mm |
| Supply pin of an IC to the nearest capacitor (median, largest) | 6.4 mm, 10.4 mm | 2.9 mm, 13.8 mm |
| Low-side FET to its current-sense resistor (median, largest) | 0.1 mm, 0.2 mm | 1.0 mm, 3.3 mm |

- With KiCad 10.0.8, the same placement also ended with nothing open and no errors (658 vias). Routing took about 2 minutes, the eight placements about 9, both while other jobs were running.
- In five of the eight placements all 12 strips fit, and all five were routed to nothing open and no errors (2496 to 2686 mm). `place` does not choose the other three: two had overlapping parts, and one had no way through for two strips and also got stuck in routing.
- The author's placement was left with two connections open after six rounds.
- **This comparison is unfair to the author's placement.** It was made for copper of another shape and for tracks improved by hand. Here `place` drew the copper for it as well.
- The author's placement is better for the current-sense resistors, which sit closer to the FETs.
- **The tracks to the current-sense resistors, and from the battery pad to the resistors at the input, are still 0.3 mm wide.** That is not enough for motor current.
- Whether 2 mm is wide enough for the current has not been calculated. Neither placement has been built.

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
- `route` does not move parts. When open connections stop falling, moving parts in the crowded area helps more than running longer.
- `place` does not move parts to the other side or use angles such as 45 degrees. Put connectors where you want them.
- `place` keeps room for wide copper only on the nets listed under `wide`, on one side of the board, and does not calculate whether the width is enough. Short copper to current-sense resistors, or copper that changes sides, is up to you.
- With large parts, the result depends a lot on the random numbers. Raise `--seeds`, look at the pictures and choose.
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
- S. Kirkpatrick, C. D. Gelatt, M. P. Vecchi, "Optimization by Simulated Annealing", Science, 1983. [doi:10.1126/science.220.4598.671](https://doi.org/10.1126/science.220.4598.671)

## License

[MIT](LICENSE). Author: こうへい (Kouhei)

The footprints from the official KiCad libraries inside the board of `examples/kouesc_hard` stay under the [KiCad library license](https://www.kicad.org/libraries/license/index.html) (CC-BY-SA 4.0 with an exception for use in designs).

KiCad is not included. It is separate software under the [GPL v3 or later](https://www.kicad.org/about/licenses/); KouRoute calls the `kicad-cli` (the Python module with KiCad 7 to 9) of the KiCad you have installed. KiCad asks Python plugins in its official repository to use an [open-source license compatible with the GPL](https://dev-docs.kicad.org/en/addons/).

KouRoute is not an official KiCad project.
