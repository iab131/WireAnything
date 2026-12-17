# Breadboard jobs: jumper wires on a solderless breadboard

Read this when the build goes on a breadboard. For wires inside a 3D-printed box, read [enclosure.md](enclosure.md).

In breadboard mode wires lie flat, bend only at right angles, never cross over a part, and the grid is 1.27 mm (half a hole). Cut lengths have no slack and round up to 2.54 mm.

## From a Fritzing sketch (.fzz)

This is the quickest path. Convert, check, route:

```bash
wire-anything fritzing SKETCH.fzz proj
wire-anything check proj/project.json
wire-anything proj/project.json proj/out
```

`fritzing` reads the sketch's breadboard view and writes `proj/project.json`, `wiring.csv` (one row per jumper wire the author drew), the parts as blocks, `human.json` (the author's own wire paths, to compare with) and `convert_notes.txt`. **Read `convert_notes.txt`:** it lists every guess, such as part heights and parts it could not place.

Pads are named by breadboard hole (`13A`) or by a part's connector (`Arduino1.connector51`). Fritzing's core parts (Arduino, resistor, LED) carry no pin names in the .fzz, so their pins stay connector ids. **Never guess what a connector id means.** If it matters (you are writing firmware, or the user asks "which Arduino pin?"), say it is unknown and ask, or check Fritzing's part definition with the user.

## From a schematic, firmware or a pin list

1. Make the board: one flat `box` base part for the breadboard (a full-size board is about 165 × 55 × 8.5 mm), and `"mode": "breadboard"`, `"grid_mm": 1.27`.
2. Give each pin you wire to as a pad on top of the breadboard, at a hole: holes are 2.54 mm apart. Pad height is the breadboard top + wire radius + 0.05. (Pads written by `wire-anything fritzing` sit exactly on the breadboard top, at z 0. Leave those as they are: they route as written.)
3. Add each chip, module or part sitting on the board as a `box` over its legs, so wires go around it. Cover resistor legs too: a jumper must not lie over a leg's hole.
4. Write `wiring.csv` from the connections ([wiring-rules.md](wiring-rules.md)), check, route.

## Library boards on a breadboard (an Uno beside it, a Nano plugged in)

Place them as `boards`, as in an enclosure. In breadboard mode the router never lays a jumper on a board's top. Each pin's pad moves to the first hole past the board's nearest edge, in line with the pin, at the height the board rests on:

- **A board plugged into the breadboard** (a Nano, a Pico, a module): that hole is a free hole in the pin's own 5-hole strip, which is where the jumper really goes. Put the board's `at` on the breadboard's top, with its pins on holes.
- **A board beside the breadboard** (an Uno): the jumper plugs into the header socket from above and drops to the table there. Wires only run where some base part lies under them, so add a floor beside the breadboard, level with its top. The cut list measures from that spot, so leave a few cm more for the climb up to the socket.

`wire-anything pins project.json` shows where each pad landed. A pin whose strip runs under the board (a pin row across the board's middle) still goes to the nearest edge: give that one a custom pad at a free hole of its strip.

## Breadboard rules the router doesn't know

- Each 5-hole strip is one connection. Two pins of one part in the same strip are shorted, so a part with one row of pins (a sensor module, a buzzer) has its row run across strips, never along one.
- A board across the middle gap often leaves one free hole per strip. Plan which jumper takes it.
- When several parts need power or ground, use the power rails: one jumper from the controller to the rail, then one from the rail to each part. Some full-size boards break each rail in the middle; tell the user to bridge it.
- An extra part the user agreed to add (a resistor divider, a pull-up) sits in the strips too. Its legs need no jumpers. Give a strip a pad only if a jumper must reach it, and list where each leg goes.

## Things that differ from enclosure mode

- No lid, so no lid clearance line and no "into the lid" problems.
- Wires never go over parts, so a part in the way must be routed around. Leave a row of holes free round crowded parts.
- `cross` and `along` cost much more, so the router prefers longer, neater wires. That is on purpose: a breadboard is easier to check when wires don't cross.
