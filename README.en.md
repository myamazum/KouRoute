# KouRoute

[日本語](README.md)

A small tool that routes KiCad boards for you.

Making a board in KiCad goes in this order: draw the schematic, place the parts on the board, and join the parts with copper tracks (routing). KouRoute does the last step. Since 0.2.0 it can also [place the small parts](#let-it-place-the-small-parts-too) before that, since 0.4.0 [ICs and transistors as well](#let-it-place-ics-and-transistors-too), and since 0.5.0 [parts that are not placed yet](#everything-from-placing-the-parts-to-routing).

1. **Prepare the board in KiCad.** Place the parts, draw the outline of the board, and save. Thin lines (the ratsnest) show which pads still have to be joined. The board is in the file whose name ends in `.kicad_pcb`.
2. **Run KouRoute.** Run one command with that file. KouRoute draws the tracks and then runs KiCad's DRC, the check for tracks that are too close, pads that are not joined, and so on.
3. **Check the result in KiCad.** The routed board is a separate, new file. Open it in KiCad, look at it, and correct it by hand where needed. Your original file does not change.

To see it work first, go to [Try it on a demo board](#try-it-on-a-demo-board).

For your own board, there are two ways to use it. The recommended one is to [let an AI do it](#let-an-ai-do-it-recommended), from getting KouRoute to routing the board. [Typing the commands yourself](#install) is described below that.

![The four-layer demo after routing](docs/images/demo_4layer.svg)

The demo board (34×26 mm, 4 layers, 47 nets) goes from 116 open connections to 0, with 0 DRC errors, in about 4 seconds including DRC.

## Try it on a demo board

This routes one demo board. You need two things: KiCad (7 or later) and [uv](https://docs.astral.sh/uv/getting-started/installation/), a program that runs Python tools with one line. You do not need Git or a C compiler.

1. **Install uv**, if you do not have it. On macOS and Linux, run this in a terminal, then open a new terminal. With Homebrew, it is `brew install uv`. On Windows, run `winget install --id=astral-sh.uv -e` in PowerShell, then open a new window.

   ```
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. **Route the demo board.**

   ```
   uvx --from https://github.com/kouhei1970/KouRoute/archive/refs/tags/v0.7.0.zip kouroute demo
   ```

3. **Look at it in KiCad.** When the last lines start with `OK`, open `demo_4layer_routed.kicad_pcb` in the new folder `kouroute-demo`. The board before routing, `demo_4layer.kicad_pcb`, is in the same folder.

- **Time**: on computers that already had uv, the first run took less than 20 seconds (a Linux computer and a MacBook Air), later runs about 5 seconds.
- **Disk space**: on a computer without a C compiler, uv downloads one by itself ([ziglang](https://pypi.org/project/ziglang/), about 100 MB) and keeps it in its cache. The cache then takes about 500 MB. `uv cache clean` empties it, for other tools that you use with uv as well.
- **If it does not work**: please paste what the terminal says into a [bug report](https://github.com/kouhei1970/KouRoute/issues/new/choose).
- **If it works**: tell us with "I tried it" in the same place. It helps a lot.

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
- **Differential pairs and equal lengths**: the pairs you name are routed side by side, and shorter tracks get bends until the lengths match
- **Checks and repairs**: runs KiCad's DRC, removes only the tracks that break a rule, and routes those again
- **Places parts** (optional): moves capacitors and resistors to where the board is easier to route, and ICs and transistors too if you ask for it. Connectors and holes go to the coordinates you give; the side each part is on is up to you
- **Continues a partly routed board** with `--keep-tracks`
- **Reads the outline, layers, net classes and spacing from the `.kicad_pcb` and `.kicad_pro`**; a settings file only holds what you want to change

## Install

From here on, this is about typing the commands yourself.

### With uv (recommended)

With KiCad and [uv](https://docs.astral.sh/uv/getting-started/installation/), one line installs it:

```
uv tool install https://github.com/kouhei1970/KouRoute/archive/refs/tags/v0.7.0.zip
```

`kouroute` then works in every folder. Where the examples below say `python3 kouroute`, type `kouroute`.

```
kouroute route YOUR_BOARD.kicad_pcb
```

- **Newer version**: change the version number in the line above and run it again.
- **Remove it**: `uv tool uninstall kouroute`
- **KiCad somewhere else**: set `KICAD_CLI=/path/to/kicad-cli`.

### From a copy of the repository

This is for people who want to read or change the code. It also gives you the `examples/` that are used below.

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

As of 28 December 2026:

| KiCad | DRC and zone filling | Tested |
|---|---|---|
| 11.0.0 RC1 | `kicad-cli` | macOS 27.3: both demo boards, and the hard KouESC example as placed by `place`. The final release has not been tried |
| 11 development build (nightly of 25 December 2026, `11.0.0-rc1-489-ged28852a11`) | `kicad-cli` | macOS 27: both demo boards and the hard KouESC example |
| 10 (latest stable; [10.0.9 was released on 12 December 2026](https://www.kicad.org/blog/2026/12/KiCad-10.0.9-Release/)) | `kicad-cli` | 10.0.9 (macOS 27) and 10.0.8 (Ubuntu 27.04, in development): both demo boards and the hard KouESC example |
| 9 | `pcbnew` | 9.0.8 (Ubuntu 26.04): both demo boards and the hard KouESC example |
| 8 | `pcbnew` | 8.0.8 (Ubuntu 25.04): both demo boards and the hard KouESC example |
| 7 | `pcbnew` | 7.0.11 (Ubuntu 24.04): both demo boards and the hard KouESC example |

- With every version in the table, all three boards ran from start to end and finished with nothing open and no DRC errors. The table is about routing (`route`).
- Placement (`place`) was tried with KiCad 7.0.11, 8.0.8, 9.0.8 and 10.0.8 on Linux: the four-layer demo placed anew, the same demo starting with its parts in a heap, and the hard KouESC example as placed by `place` were all routed to nothing open and no DRC errors in every version. On macOS 27.3, KiCad 10.0.8 and 11.0.0 RC1 gave the same result for the four-layer demo placed anew and for the hard KouESC example as placed by `place`. Starting with the parts in a heap was tried on macOS with 11.0.0 RC1 only, again with the same result. The final release of KiCad 11 has not been tried yet.
- KiCad 11 was installed next to 10, in a different place. In that case, set `KICAD_CLI` to the `kicad-cli` of 11; otherwise the 10 in the usual place is used.
- The `pcbnew` Python module is [planned to be removed in KiCad 11](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/). KouRoute therefore reads and writes the board file itself, and does not use `pcbnew` from KiCad 10 on.
- On Windows, on a Mac with an Intel processor (macOS 15, KiCad 10.0.9), and with KiCad 11 (11.0.0 RC1) on Linux, only the demo boards have been tried: two layers, four layers, and four layers with the small parts placed anew. Installed with uv, all three were routed to nothing open and no DRC errors (29 December 2026, Windows Server 2025 with KiCad 10.0.9, [automatic check](.github/workflows/check.yml)). An everyday Windows 11 computer and larger boards have not been tried. Reports are welcome, whether it worked or not.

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

To reroute specific nets on a routed board, use their exact names including the sheet path.

```sh
python3 kouroute route board.kicad_pcb -c settings.json --reroute-net /RX --reroute-net /TX -o trial.kicad_pcb
```

Lock any sections you want to keep in KiCad. KouRoute removes all unlocked tracks and vias on the named nets and routes only those nets. After saving, it checks the IDs, geometry, net names and lock states of the retained tracks and vias.

- Each net needs at least two copper pads and an unlocked track or arc. Nets with grouped or length-tuned tracks, zones, copper drawings or entries in `planes`, `pours` or `skip_nets` cannot be selected. Likely differential-pair names (USB_D+/USB_D-, CSI_P0/CSI_N0, etc.) are rejected even when both members are selected. Pair and matching settings are not supported in this mode. The designer must exclude tuned nets that cannot be identified by name or group.
- Use a new output name and working directory. Omit `--keep-tracks`. KiCad refills existing zones. Selected-net routing skips new zones, pad vias, stitching vias and thermal spoke repairs. DRC still covers the entire board, including open connections on other nets.

In selected-net mode, the final board, project settings, DRC report, result and optional SVG are written in a temporary directory. They are published only after the saved board's retained track and via identities, geometry and locks have been checked. A new output or sidecar appearing during routing is not overwritten. Intermediate work remains available after failure. A board that preserves retained copper but fails DRC is still written for inspection, with exit status 1. In this mode any open, routing error or other DRC error (including length violations and pre-existing errors) fails the run. The original board's DRC summary is recorded as `original_drc`. Ordinary routing keeps the upstream exit-code behavior.

Local test on the six-layer KouESC example (KiCad 10.0.8): rerouting `/Cell_M1/SWCLK` at 0.15 mm retained 7,905 tracks and vias and took 35 s; final opens and DRC errors were zero (398 warnings remained). A previous full-board routing of the original example took 458 s on the same environment. These are different routing tasks, not a general speedup guarantee. Run `make -f tests/pr-reroute-net.mk test` for unit tests and `make -f tests/pr-reroute-net.mk integration` for actual routing and DRC tests.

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
- **Alignment marks** (the fiducials that assembly machines look for) go near the corners of the board, far from each other, before anything else is placed. Locked marks stay. If your marks belong on the frame around the boards, `"marks": "stay"` leaves them beside the board.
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
4. **Back to KiCad.** The paths become tracks and vias. KiCad's DRC decides; whatever breaks a rule is removed and routed again. From the third round, nets close to an open pad are ripped up as well. At the end, a pad with too few spokes to a zone gets a short track into it where there is room.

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
- KiCadRoutingTools has had differential pairs and length matching for longer. Those of KouRoute are new, and the two have not been compared.

### Compared with other placement tools

On 28 December 2026, eight open tools that can place parts automatically and KouRoute 0.5.1 were run on the same boards. Only the placements by KouRoute and PCBCraft could be routed with nothing open and no errors on all three boards. PCBCraft places far faster.

![Front side of the four-layer demo as placed by eight of the nine tools.](docs/images/placers.svg)

The picture shows the front of the four-layer demo. Place and Route Plugin could not fit the parts on a board of this size.

Each cell is "open connections / DRC errors / vias / total track length in mm", counted by the DRC of KiCad 10.0.8 with the same design rules.

| Placed by | Four-layer demo, routed by KouRoute | Four-layer demo, routed by Freerouting | Tigard, routed by KouRoute | Tigard, routed by Freerouting |
|---|---|---|---|---|
| Original placement (by the author of the board) | 0 / 0 / 111 / 582 | 0 / 0 / 67 / 861 | 0 / 0 / 215 / 1264 | 0 / 0 / 120 / 1709 |
| KouRoute 0.5.1 | 0 / 0 / 100 / 500 | 0 / 0 / 88 / 658 | 0 / 0 / 247 / 1439 | 0 / 0 / 171 / 1875 |
| [PCBCraft 0.1.12](https://github.com/hardcraft-ai/pcbcraft) | 0 / 0 / 123 / 592 | 0 / 0 / 106 / 767 | 0 / 0 / 283 / 1535 | 0 / 0 / 171 / 1968 |
| [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) `1dc0899` | 5 / 0 / 92 / 412 | 4 / 0 / 69 / 595 | 0 / 0 / 236 / 1388 | 0 / 0 / 161 / 1872 |
| [CadMust-Neo](https://github.com/remiblokker/CadMust-Neo) `bbed168` | 14 / 0 / 95 / 422 | 9 / 0 / 73 / 580 | 0 / 0 / 301 / 1794 | 0 / 0 / 174 / 2084 |
| [kicad-tools 0.39.0](https://github.com/rjwalters/kicad-tools) | 10 / 14 / 152 / 890 | 10 / 14 / 102 / 1034 | overlaps | overlaps |
| [Open Auto Router](https://github.com/semmelrinde/OpenAutoRouter) `a8b0501` | 18 / 0 / 73 / 268 | 17 / 0 / 58 / 420 | not done in 7 min | 6 / 4 / 161 / 1960 |
| [Place and Route Plugin 0.4.0](https://github.com/rschiefarch/place-route-kicad) | did not fit | did not fit | did not fit | did not fit |
| [atoplace](https://github.com/glovepost/atoplace) `722be5a` | 1 part off the board | 1 part off the board | 5 parts off the board | 5 parts off the board |
| [pyplacer](https://github.com/ajokela/pyplacer) `34baa02` | overlaps | overlaps | not done in 15 min | not done in 15 min |

The large demo was placed three times with different random numbers, and every placement was routed by Freerouting (for CadMust-Neo and Place and Route Plugin, one placement only).

| Placed by | Run 1 | Run 2 | Run 3 | Parts left outside the board |
|---|---|---|---|---|
| KouRoute 0.5.1 | 0 / 0 / 443 / 6521 | 0 / 0 / 422 / 6429 | 0 / 0 / 416 / 5235 | 0 |
| PCBCraft 0.1.12 | 0 / 0 / 478 / 6195 | 0 / 0 / 466 / 5483 | 0 / 0 / 429 / 5467 | 3 marks |
| KiCadRoutingTools | 0 / 0 / 407 / 6757 | 0 / 0 / 461 / 6438 | 1 / 0 / 450 / 6966 | 0 |
| CadMust-Neo | 1 / 1 / 488 / 5901 | - | - | 0 |
| Place and Route Plugin 0.4.0 | 1 / 8 / 452 / 6365 | - | - | 0 |
| Original placement (by the author of the board) | 0 / 0 / 450 / 6021 | - | - | 0 |

- **Four-layer demo**: `examples/demo_4layer` of KouRoute. 34×26 mm, 29 parts to place.
- **Tigard**: the open hardware board [Tigard](https://github.com/tigard-tools/tigard). 46×46 mm, four layers, 73 parts to place.
- **Large demo**: the demo that comes with Place and Route Plugin. 90×80 mm, 86 parts, two signal layers.

The placing times are approximate: measured in a four-core cloud machine while other jobs were running.

| Tool | License | Placing time (seconds, boards in the order above) | Remarks |
|---|---|---|---|
| KouRoute 0.5.1 | MIT | 8 / 38 / 185-295 | Makes six placements, routes each as a trial and keeps the best. On the large demo its own router (`route`) did not finish with the default settings |
| PCBCraft 0.1.12 | Apache-2.0 | 2 / 10 / 2 | Very fast. On Tigard the default settings left parts overlapping, so tighter ones were used (`--style compact --spacing 0.1 --effort 4`) |
| KiCadRoutingTools `1dc0899` | MIT | 56 / 182 / 374 | Meant to be used with groups of parts written first by an AI or a person. Tigard used the example its author ships; for the other two boards the groups were made mechanically from the netlist for this comparison |
| CadMust-Neo `bbed168` | MIT | 13 / 39 / 51 | A KiCad plugin. On Tigard, pads overlapped in two of three runs |
| kicad-tools 0.39.0 | MIT | 600 / 600 / 600 | A toolkit for KiCad; placement is one part of it. It was stopped at 600 seconds, so a full run may do better |
| Open Auto Router `a8b0501` | GPL-3.0 | 12 / 27 / 45 | A KiCad plugin. It expects a person to place the connectors, and it moved one part to the back on Tigard |
| Place and Route Plugin 0.4.0 | GPL-3.0 | - / - / 90 | Leaves lanes for tracks between the parts, so the two small boards were too small for it. It also routes, and its author's own example has nothing open (see below) |
| atoplace `722be5a` | MIT | 14 / 30 / 24 | Its author describes it as an early stage of development |
| pyplacer `34baa02` | BSD-3-Clause | 233 / >900 / >900 | Places on the front only and does not rotate parts. The two boards with more parts were not done in 15 minutes |

- **What favours KouRoute**: the four-layer demo was made for KouRoute. KouRoute tries six placements inside and picks one with its own router, so the columns routed by KouRoute favour it most. Its settings were also written by the people who make KouRoute.
- **What speaks against KouRoute**: on Tigard, the placement by KiCadRoutingTools needed slightly less track, and the one made by a person needed the least of all. On the large demo KouRoute's own router (`route`) does not finish with its default settings, so Freerouting was used (the placement of run 3 was routed completely by `route` too, once `retry_width` allowed thinner supply tracks), and its placements needed slightly more track on average than those by PCBCraft, which is also far faster.
- **Large demo**: all three placements by PCBCraft ended with nothing open and no errors. Three alignment marks, which need no tracks, stayed outside the board each time. KouRoute's three also ended with nothing open and no errors, with the marks inside the board. Of the placements by KiCadRoutingTools, two ended with nothing open and one with one open connection.
- **Around the marks**: on the large demo, tracks too close to the alignment marks gave 55 errors in all for the placements by KiCadRoutingTools, CadMust-Neo and Place and Route Plugin. The wide clearance around the marks does not reach Freerouting, so this is no fault of the placements, and these errors are left out of the table.
- **Place and Route Plugin**: it is meant to be used together with its own router, so comparing the placement alone puts it at a disadvantage. The routed example its author publishes (76.7×72 mm) has nothing open when counted with KiCad 10.0.8; 13 pads have too few spokes to a plane. "Original placement" in the table is the way the parts are placed in that example, routed again by Freerouting.
- **Same for all**: connectors and mounting holes were locked at their original places (even so, Place and Route Plugin moved two pin headers on the large demo, and atoplace one connector on Tigard), and all other parts started outside the board. Only the positions were copied to the same board, which was then routed.
- **Luck**: tools that use random numbers were run three times; the best run is shown, judged with KouRoute's router by open connections, then errors, then track length. KouRoute, kicad-tools and atoplace were run once. On the large demo all three runs are shown for KouRoute, PCBCraft and KiCadRoutingTools; for Place and Route Plugin it is the second, which had the fewest overlaps.
- **Errors that were there before**: Tigard has a few errors in its original design. They were subtracted. The four errors of Open Auto Router and the 14 of kicad-tools are copper that was placed too close to the board edge.
- **Freerouting**: the version of 26 December 2026 (`79d9e32`), without the final optimization, limited to 8 minutes for the two small boards and 15 minutes for the large demo. Runs that were not done in 15 minutes were repeated with 35 minutes (run 1 of KouRoute, runs 2 and 3 of KiCadRoutingTools, and CadMust-Neo). No signal track may run in the layers that hold the GND and supply planes.
- The other tools ran close to their default settings; someone who knows them well may get better results. These are only three boards, and others may give a different order.

Only read about, not run:

- [Smart Placer](https://github.com/bouraschihab1-star/kicad-smart-placer): not run, because it does not state terms that allow its use.
- [Quilter](https://quilter.ai/free-ai-pcb-design): a cloud service that places and routes. It reads KiCad files.
- [DeepPCB](https://deeppcb.com/ai-powered-pcb-placement-by-deeppcb/): a cloud service that places and routes.
- [Allegro X AI](https://resources.pcb.cadence.com/blog/2024-generative-ai-for-pcb-design-with-allegro-x-ai): automatic placement in Cadence's design software.
- [Flux](https://www.flux.ai/docs/tutorials/copilot-use-cases/auto-layout): automatic layout in a design tool that runs in the browser.

## Limits

- Differential pairs and equal lengths only for the nets you name under [`pairs` and `match`](docs/settings.md#differential-pairs-and-equal-lengths). Impedance is not calculated: you choose width and gap. **Not tested with real signals.**
- Current is not considered. Make high-current paths first, with zones or wide tracks.
- Unless asked, no vias for heat or high current are added to large pads, such as those under ICs. For nets with a plane, the setting [`pad_vias`](docs/settings.md#spacing) adds them. For other nets, place them in KiCad first and keep them with `--keep-tracks`, or add them afterwards.
- `route` does not move parts. When open connections stop falling, moving parts in the crowded area helps more than running longer.
- `place` does not move parts to the other side or use angles such as 45 degrees. Put connectors where you want them.
- `place` keeps room for wide copper only on the nets listed under `wide`, and does not calculate whether the width is enough. Copper that changes sides ([`"side": "both"`](docs/settings.md)) is drawn, but no room is kept for it.
- With large parts, the result depends a lot on the random numbers. Raise `--seeds`, look at the pictures and choose.
- Through vias only.
- Tracks sit on the 0.05 mm grid.
- Custom rules (`.kicad_dru`) are not read while routing. The DRC does apply them, so tracks that break one are removed and routed again.
- Not supported: file formats of KiCad 5 and older, scaled footprints, ellipses on copper layers.
- Large boards take time. Up to 0.6.0, the large demo in [Compared with other placement tools](#compared-with-other-placement-tools) (77×72 mm, 340 connections, two of its four layers for signals) did not finish with the default settings. Since then it does: its author's placement and the one by KouRoute were both routed to nothing open and no routing errors (31 December 2026, Linux with 4 cores, KiCad 10.0.9, both at the same time, about 15 and 9 minutes). Pads with too few thermal spokes are down to none as well, because the tracks in their way are routed again. Boards with many more parts have not been tried.
- Where a pin is too narrow for the track of its net, the track is made thinner close to the pad (up to 1 mm by default, [`neck_mm`](docs/settings.md#english)). This includes supply nets. The nets concerned are named at the end: check that the thin piece carries the current.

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
