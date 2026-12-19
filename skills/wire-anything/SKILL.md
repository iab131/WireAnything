---
name: wire-anything
description: Route the real wires of a hobby electronics build with Wire Anything (the `wire-anything` command and its MCP tools). Turns a schematic, KiCad netlist, Fritzing sketch, firmware pin numbers or a pinout into a checked pin-to-pin wiring table, then finds a path for every wire inside a 3D-printed enclosure (STL, STEP, 3MF, OBJ or GLB model) or on a breadboard, checks the wires fit and the lid closes, and writes cut lengths, a cut list in build order, 3D and CAD wire files and a grooved base to print. Use it whenever someone wants to wire up, lay out or plan the wiring of an Arduino, ESP32, Raspberry Pi Pico, Pro Micro, handwired keyboard or similar project in a box or on a breadboard, asks how long to cut wires or whether the wires fit or the lid closes, or hands you an enclosure model plus a pin list, even if they never say "route". Not for copper traces on a PCB, mains or house wiring, or network routing.
---

# Wire Anything

Wire Anything finds a path for every wire in a hardware build and checks that the wires fit. Four things go in: the model (base and lid parts), the boards, the pins, and the wiring table. Out come a pass or fail report, a cut list, and the wires in 3D.

**Your job:** give it correct input, run it, read the report, and fix the input until it passes. Never edit the routed paths by hand. The tool checks geometry only: voltage, current and what each pin does are yours to get right.

## Pick the guide for this job

- **Wires inside a printed box, plate, tube or keyboard case** → read [references/enclosure.md](references/enclosure.md).
- **Jumper wires on a solderless breadboard** → read [references/breadboard.md](references/breadboard.md).

Both jobs also use:
- [references/connections.md](references/connections.md): finding which pins connect (KiCad, Fritzing, firmware, README).
- [references/wiring-rules.md](references/wiring-rules.md): ground, buses, voltage, wire sizes, colours, firmware pin names.
- [references/boards-and-pads.md](references/boards-and-pads.md): library boards, their rotation, and parts that are not in the library.
- [references/project-format.md](references/project-format.md): every key of project.json, with an example that passes.
- [references/report.md](references/report.md): every FAILED and PROBLEM line, and what to change.

## Setup

```bash
wire-anything --help
```

If that fails, install it: `uv tool install "wire-anything[step,mcp] @ git+https://github.com/iab131/WireAnything"` (or the same with `pipx install`). The `step` extra reads STEP models. `python -m wire_anything` works the same as `wire-anything` wherever the package is installed.

Run it from any folder. Give full paths. Paths inside project.json are relative to project.json.

## The facts that cost agents the most time

1. **Millimetres, in assembled positions.** The tool never scales, moves or flips a model unless the project says so. STEP files load in mm. Many STL exports are in metres: `wire-anything inspect FILE` says so, and `"scale": 1000` on the part fixes it. A lid exported beside its base needs `"move"` into place.
2. **One file is one part.** A STEP assembly or a file with several bodies loads as one part with one side. `wire-anything split FILE OUT_DIR` writes one STL per body.
3. **Sides.** Wires lie on `base` parts and stay under `lid` parts. A spot is open only if a base part is below it and, when the project has a lid, a lid part is above it. **A body you don't add as a part does not exist: wires go through it.** Add missing bodies as `box` parts.
4. **base_normal is "up" for the wires**, out of the surface they lie on. `[0, 0, 1]` for a box lying flat.
5. **Board placement.** `at` is the centre of the board's underside, at the height of what it rests on. `rotate` is degrees counter-clockwise seen from above; at 0 the USB end faces −x. `wire-anything boards --show KEY` shows a board's pins and which way it faces. The tool sets pin heights itself.
6. **Several wires may share one pin.** They are soldered together there. Normal for power and ground.

## The steps

1. **Find the inputs.** The model files, which boards and parts there are, and which pins connect ([connections.md](references/connections.md)). Look before you ask.
2. **Check the model** (enclosures): `wire-anything inspect` on each model file. Fix units, split assemblies, note the floor and post heights.
3. **Write project.json** ([project-format.md](references/project-format.md)): parts with sides, boards from `wire-anything boards`, custom pads for parts not in the library. `wire-anything probe project.json X Y` gives the height for a pad.
4. **List the pins:** `wire-anything pins project.json` prints every pin as `pin,label,part,x,y,z`. Check one pin of each board lands where you expect.
5. **Write wiring.csv** with names from that list only ([wiring-rules.md](references/wiring-rules.md)).
6. **Check:** `wire-anything check project.json` finds unknown pins, metre-sized models, floating pads and misplaced lids, all at once, without routing. Fix every ERROR.
7. **Route:** `wire-anything project.json out`. Read `out/report.txt` ([report.md](references/report.md)). Fix the input and run again until the first line says PASSED. Stop after a few tries if it doesn't, and tell the user what blocks it.

A small project routes in seconds. A big one (50+ wires) can take a minute or more, and many minutes routed all
together.

## When to ask the user

Ask one clear question at a time, before you route, when the answer changes the result and your files can't settle it:
- which pin connects where: a firmware pin you can't map to a board label, which leg of a part is which, a matrix position, two sources that disagree;
- where a board or loose lead sits, when the model doesn't show it (a plain plate with no posts or cut-outs), and whether a board is mounted upside down;
- which wire the user will use: its thickness decides whether the wires fit, so a guessed size can pass a build that won't close;
- the current in power wires (motors, servos, LED strips, a battery);
- how to tie a mode, gain or channel-select pin that the firmware doesn't settle;
- which way to route (enclosures), if they haven't said: **one at a time** (the default: fast, and wires keep a little
  space between them) or **all together** (`"settings": {"together": true}`: the wires settle their room together and
  huddle into neater bundles, but it is much slower: many minutes for 50+ wires). Both pass the same checks.

**3D or 2D routing.** Route in 3D, the default, unless the user asks for flat wiring, wires kept on the floor, or 2D.
Then set `"settings": {"routing": "2d"}` (or pass `routing: "2d"` to the MCP `route` tool): each wire lies as low as it
can and rises only to pass over a wire or a part, or to reach a pin, then drops back. It is lower and flatter, with
about 20% more wire. In 3D a wire takes whatever height pays, so it climbs over parts and other wires to save length.
Both pass the same checks, and the report's first line names the one used. Don't ask about this unless the user brings
it up.

[connections.md](references/connections.md) has the details. Don't ask about what you can measure in the model. Make every other choice yourself and write it in the wiring table's `note` column.

## Hand back

Tell the user, in plain words:
- whether it passed, and the total length of wire to cut;
- the lid clearance line from the report (enclosures);
- every assumption you made, one line each, and any electrical risk you saw ([wiring-rules.md](references/wiring-rules.md));
- anything you did not route, and why;
- the files in the output folder:
  - `cutlist.csv`: every wire's colour, size, length to cut and ends, in build order;
  - `top.svg`: a picture from above;
  - `wires.glb` and `wires.stl`: the wires in 3D, in the model's coordinates;
  - with `--formats grooves`: `base_grooved.stl`, the base with a channel under each wire, ready to print;
  - with `--formats step,dxf`: CAD files of the wires (`step` needs the `cad` extra);
  - `wiring.wireviz.yml`: for a harness diagram with WireViz;
  - after `wire-anything animate project.json out`: `animate.html`, every wire growing in 3D (and, when routed all
    together, the rounds in which they settled), for a look or a video. It loads three.js from the web.

## With the MCP tools

If you have the `wire-anything` MCP tools (`list_boards`, `describe_board`, `list_pins`, `check_project`, `new_project`, `add_part`, `add_board`, `add_pad`, `set_wires`, `route`), the steps are the same, and each command becomes a tool call. Edit project.json directly for what the tools can't set: box parts, `scale` and `move`, keep-out areas, `via` points, locks, settings and output formats. Use either `set_wires` or a CSV netlist, not both, or every wire is listed twice.
