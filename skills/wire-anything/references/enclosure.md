# Enclosure jobs: wires inside a 3D-printed box

Read this when the wires run inside a printed case, a plate, a tube or any 3D model. For a breadboard, read [breadboard.md](breadboard.md) instead.

## 1. Check the model before anything else

Most lost time in enclosure jobs comes from the model, not the routing. Run this on every model file first:

```bash
wire-anything inspect parts/base.stl parts/lid.stl
```

It tells you four things. Act on each:

1. **Units.** If the largest size is under about 2, the file is in metres. Add `"scale": 1000` to that part. STEP files are converted to mm for you; many STL and Blender exports come in metres.
2. **Bodies.** If the file has several bodies, it loads as **one** part with **one** side. Split it: `wire-anything split ASSEMBLY.step parts/` writes one STL per body, with a table of names, bounds and watertight yes/no. It converts STEP to mm, but keeps an STL's own units: for a file in metres, run `split` with `--scale 1000` and put no `scale` on the pieces. Then add only the bodies you need, each with its own side. Keep shells, PCBs, batteries, brackets and anything taller than a wire; drop screws and small parts on a PCB. A rib or post standing on the floor is part of the base.
3. **Flat levels.** The heights of the large upward faces: the floor, post tops, ledges, the rim. Use them for board heights (`at` z is the top of what the board rests on) and pad heights.
4. **Lid over base.** Run `inspect` on the project.json too. If it says a lid sits beside the base, the files are a print layout. Bring the lid into place with `"move": [dx, dy, dz]` (and flip it in CAD if it is upside down).

The tool never scales, moves or flips a mesh unless you say so. Every part must sit where it sits in the finished build, in one shared coordinate frame.

## 2. Choose the sides

- **Base parts** are what wires lie on: the case's floor and walls, a mounting plate, the boards.
- **Lid parts** are what wires must stay under: the cover, a top plate, a keyboard's switch plate.
- A spot is open to wires only if some base part is below it and, when the project has any lid, some lid part is above it.

Common cases:
- **One closed shell** (a tube, a box printed in one piece): make the whole shell a base part. Its own walls bound the wires. Then add a thin lid `box` just outside it, so the project has a ceiling.
- **A lid you have no file for:** add a `box` lid at the height where the lid's underside will be.
- **A hole in the lid** (a window, a switch cut-out) counts as "no lid above". Wires can't run under it. Fill the hole with a lid `box` the size of whatever sits in it.
- **A part that hangs off the edge of the base:** add a `box` base part under it, or wires near it have no floor.

## 3. Watertight or not

`inspect` and `check` say which meshes are not watertight. **The router treats a base mesh that is not watertight as solid from far below up to its top**, so no wire can run under it. A lid mesh that is not watertight counts as solid from its bottom up. That is often what you want for a battery or a module, and wrong for a bracket or a shelf. If a non-watertight part blocks a path it shouldn't, replace it with `box` parts of its real shape.

## 4. Point base_normal the right way

`base_normal` is "up" for the wires: it points out of the surface they lie on, into the open space.
- A box lying flat: `[0, 0, 1]`.
- A board standing against a side wall, or a tube lying on its side: the direction away from that wall, for example `[1, 0, 0]`.

With a base_normal other than +z, `probe` takes X and Y in the base's own frame and prints the matching world point.

## 5. Place boards and pins

- Library boards: see [boards-and-pads.md](boards-and-pads.md). `at` z is the top of the floor or posts the board rests on.
- Parts that are not in the library: give each pin as a custom pad, and add the part's body as a `box`.
- Find the height for a custom pad with `probe`:

```bash
wire-anything probe project.json 95 15
```

It lists every part the vertical line through that point crosses, the open gaps where a wire may run, and the pad height for a pin on the first floor there (floor + wire radius + clearance).

**Pins that stick up into the air** (a sensor standing against a wall, header pins on top of a module): put the pad at the pin's tip and give it an `exit` toward where the wire should leave. Make sure open space is around the tip.

**A part on a printed stand:** add the stand as a `box` base part. Wires can climb the side of a box, but not a wall of empty air.

## 6. Check, then route

```bash
wire-anything check project.json
wire-anything project.json out
```

`check` finds bad pin names, metre-sized models, pads that float or sit inside a part, and lids that miss the base, all without routing. Fix every ERROR before routing.

Then read [report.md](report.md).

## Special cases

**Keyboards and switch plates.** The plate is a lid with a hole for every switch. Fill each hole with a lid box for the switch body, for example `{"name": "SW_K00", "box": [[x-7, y-7, plate_top-5.0], [x+7, y+7, plate_top]], "side": "lid"}`. An MX switch's housing ends about 5 mm below the plate's top, and its pins reach about 3.3 mm further. Hot-swap sockets hang lower (about 7 mm below the plate's top for Kailh sockets): ask which the user has. A row or a column passes two wires through every switch pin, so leave at least two wire diameters plus 0.2 mm under each switch body. On a tilted plate, split each switch box into strips along the slope. Put the switch pins as pads on the case floor under the switch, or at the pin tips if the wires are soldered there. MX pins sit at (+2.54, +5.08) and (−3.81, +2.54) mm from the switch centre, seen from above, turned with the key.

**A part that hangs from the lid** (a button or LED mounted through the lid, its legs pointing down): add its body as a lid `box`, and put its pads at the leg tips with an `exit`. If the user didn't say where it sits, ask.

**Pockets and slots in a tray** are open space: wires may run into them. Fill them with a `box` to keep wires out.

**Two housings joined by a cable.** Route each housing as its own project. In both, put pads named `CABLE.<signal>` at the hole where the cable passes. Tell the user the cable's length between the housings is not included.

**Wires that must avoid an area** (over a battery, under a speaker): add a `keepouts` box over it.

**A wire that must go a certain way:** give it `via` points. To keep a path you like across later runs, lock it (`locked: true` with its `path` from result.json).
