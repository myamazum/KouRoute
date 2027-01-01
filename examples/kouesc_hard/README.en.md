# Hard example: the KouESC placement

> **Untested. Not manufacturing data.**
> This board has never been built or powered, and its high-current copper is missing. Do not order it, and do not connect a motor or a battery to it.

[日本語](README.md)

This is KouESC, a motor controller for four motors that the author is still designing, with its tracks and copper areas removed. Parts are packed on both sides, which makes it a hard exercise for KouRoute.

![The routed result](result.svg)

[Joint Pareto search with twelve 2.0 mm motor trunks](pareto/README.en.md)

## Files

| File | Contents |
|---|---|
| `kouesc_hard.kicad_pcb`, `.kicad_pro` | the board before routing, and its design rules |
| `kouesc_hard.json` | settings for KouRoute |
| `kouesc_hard_all.json` | settings for placing the FETs and ICs anew with `place` |
| `result.svg` | a picture of the result of the command below |
| `result.json` | the numbers of that result |

- 45×61.5 mm including the tabs for the connectors, 6 layers, 331 footprints, 1099 pads.
- GND is a plane on the first inner layer; tracks use the other five.

## Run it

First set up KouRoute as described under [Install](../../docs/builtin.en.md#install) (build and numpy). Then, in the KouRoute folder:

```
venv/bin/python kouroute route examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard.json -o out/kouesc_hard_routed.kicad_pcb
```

The result appears in the folder `out`.

## Result

Run on 26 December 2026. With every version, 499 open connections became 0, with 0 DRC errors.

| KiCad | Computer | Tracks | Vias | Warnings | Time |
|---|---|---|---|---|---|
| 11.0.0 development build (nightly of 25 December) | Mac Studio (M3 Ultra) | 7493 | 754 | 398 | 268 s |
| 10.0.9 | Mac Studio (M3 Ultra) | 7493 | 754 | 398 | 269 s |
| 10.0.8 | Linux, 4 cores | 7428 | 756 | 398 | 399 s |
| 9.0.8 | Linux, 4 cores | 7428 | 756 | 223 | 401 s |
| 8.0.8 | Linux, 4 cores | 7428 | 756 | 223 | 404 s |
| 7.0.11 | Linux, 4 cores | 7309 | 750 | 223 | 406 s |

- The picture and `result.json` are from the run with 7.0.11.
- 199 of the warnings say that a footprint library is missing; the rest say that silkscreen overlaps copper. Both come from the placement, not from the routing.
- The search stops on a time limit, so the tracks, and even the number of open connections, can differ between runs and computers.
- The settings allow vias in pads (`via_in_pad`). To build such a board, those vias must be filled and capped.
- **Large pads without vias**: about half of the 48 pads of 1.5 mm square or more have no via in them. The DRC does not object, but this is not enough for heat or high current.

## With the small parts placed anew

You can also let `place` put the 211 capacitors and resistors of size 0402 somewhere else first.

```
venv/bin/python kouroute place examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard.json -o out/kouesc_placed.kicad_pcb
venv/bin/python kouroute route out/kouesc_placed.kicad_pcb -c examples/kouesc_hard/kouesc_hard.json -o out/kouesc_placed_routed.kicad_pcb
```

Run on 27 December 2026 on Linux with 4 cores and KiCad 7.0.11. With 10.0.8 it also ended with nothing open and no errors (645 vias, 388 s).

| | The author's placement | Small parts placed by `place` |
|---|---|---|
| Open connections / DRC errors | 0 / 0 | 0 / 0 |
| Total track length | 3635 mm | 2924 mm (20% shorter) |
| Vias | 765 | 645 (16% fewer) |
| Time for routing | 460 s | 400 s (and 76 s for the placement) |
| Supply pin of an IC to the nearest capacitor (median) | 6.4 mm | 3.2 mm |
| Gate resistor to its transistor (median, largest) | 2.4 mm, 9.4 mm | 2.0 mm, 3.9 mm |

- The picture of before and after is in the [README of KouRoute](../../docs/builtin.en.md#let-it-place-the-small-parts-too).
- The settings keep the four motor circuits mirrored, ask for gate resistors close to their transistors and bootstrap capacitors close to the drivers. A few parts still end up farther away than asked.
- `keepouts` leaves the space of the wide copper from the transistors to the motor pads free.
- Whether the placement is good electrically has not been checked.

## With the FETs and ICs placed anew too

Everything but the connector, the pads for wires, the mounting holes and the programming pads can be placed anew, 309 parts in all:

```
venv/bin/python kouroute place examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard_all.json -o out/kouesc_all.kicad_pcb --seeds 8
venv/bin/python kouroute route out/kouesc_all.kicad_pcb -c examples/kouesc_hard/kouesc_hard_all.json -o out/kouesc_all_routed.kicad_pcb
```

The numbers and the picture are in the [README of KouRoute](../../docs/builtin.en.md#with-ics-and-transistors-placed-anew). `near` and `short` in `kouesc_hard_all.json` hold the rules of the circuit:

- FETs close to their motor pad, their current-sense resistor and a supply capacitor
- the resistors that carry the battery current, and the protection diode, close to the battery pads
- the coil and the capacitor of the supply circuit close to its IC

`wide` asks for the copper from the FETs to the motor pads (goal: 2 mm). The battery current is spread by a VBAT plane on inner layer 4.

## What is missing

- **The high-current copper**: the wide areas from the battery to the FETs and on to the motors were removed. The 0.3 mm tracks in the result only show that the nets can be joined; they cannot carry motor current.
- Schematic, parts list, fabrication files and firmware
- Silkscreen text and logo

## Where the footprints come from

- Resistors, capacitors, ICs and connectors use footprints from the official KiCad libraries, which are [licensed under CC-BY-SA 4.0 with an exception for use in designs](https://www.kicad.org/libraries/license/index.html). If you extract them and pass them on as a library, CC-BY-SA 4.0 applies.
- The four kinds whose names start with `KouESC:` (FET, inductor, mounting hole, programming pads) were made by the author from datasheet dimensions. They have not been checked against real parts.
- No 3D models are included; the file only names the models that come with KiCad.
