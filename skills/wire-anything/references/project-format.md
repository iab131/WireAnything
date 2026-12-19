# project.json: every key

All lengths are millimetres, in the model's own coordinates. Paths inside project.json are relative to project.json, and must stay inside its folder.

## A complete small example

An ESP32 and a BME280 breakout on a 2 mm plate, under a lid 25 mm up. It is `wire_anything/examples/esp32-bme280-box` in the package (with its `wiring.csv`), and routes and passes as written.

```json
{
 "mode": "enclosure",
 "base_normal": [0, 0, 1],
 "grid_mm": 0.5,
 "wire_diameter_mm": 1.4,
 "parts": [
  {"name": "plate", "box": [[0, 0, 0], [110, 70, 2]], "side": "base"},
  {"name": "lid", "box": [[0, 0, 25], [110, 70, 27]], "side": "lid"}
 ],
 "boards": [
  {"ref": "ESP", "part": "esp32-devkitc-v4", "at": [35, 35, 2]},
  {"ref": "BME", "part": "adafruit-bme280", "at": [90, 35, 2], "rotate": 90}
 ],
 "netlist": "wiring.csv"
}
```

## Top level

| Key | Default | Meaning |
|---|---|---|
| `mode` | `enclosure` | `enclosure`: wires in a printed box, 45° bends allowed, may climb over parts. `breadboard`: square bends only, flat, never over chips. |
| `base_normal` | `[0, 0, 1]` | The "up" direction for wires: out of the surface they lie on. A box lying flat is `[0, 0, 1]`. A board standing on a side wall may be `[1, 0, 0]`. |
| `grid_mm` | `0.5` | The router's grid. Use `1.27` for breadboards (holes are 2.54 mm apart). Pads snap to it. A gap narrower than about one wire plus one grid cell will not route. |
| `wire_diameter_mm` | `0.5` (new projects from the MCP tools: `1.4`, which is 24 AWG) | The default wire's outer diameter. |
| `clearance_mm` | `0.05` | Extra room kept round every wire. |
| `parts` | `[]` | The model: see below. |
| `boards` | | Library boards placed in the model: see below. |
| `pads` | `{}` | Custom pins, for parts not in the library: see below. |
| `library` | | Extra library folders, relative to project.json, for boards you made (`["library"]`). |
| `netlist` | | The wiring: a CSV wiring table or a KiCad `.net` file. |
| `wires` | `[]` | Wires written straight into the project (the MCP `set_wires` tool writes these). |
| `keepouts` | `[]` | Areas no wire may cross: `[{"box": [[x0, y0, z0], [x1, y1, z1]]}]`, seen from above. |
| `settings` | | Overrides of the router's costs: see the end. |
| `ground` | the most common floor height | The height of the main floor. Anything higher counts as "a part" for `over_part`. Set it only if the router picks the wrong floor. |

## parts

Each part is a model file or a plain block.

```json
{"file": "parts/base.stl", "side": "base"}
{"file": "parts/lid.stl", "side": "lid", "scale": 1000, "move": [0, 0, 30]}
{"name": "battery", "box": [[10, 10, 2], [60, 45, 22]], "side": "base", "print": false}
```

- `side`: `base` (default) or `lid`. **A spot is open to wires only if a base part is below it and, when the project has any lid part, a lid part is above it.** Wires lie on base parts and stay under lid parts.
- `file`: STL, OBJ, 3MF, GLB, or STEP (needs the `step` extra). **A file with several bodies loads as one part with one side.** Split it first with `wire-anything split`.
- `scale`: a number or `[sx, sy, sz]`, for files not in millimetres (`1000` for metres).
- `move`: `[dx, dy, dz]` in mm, applied after `scale`. Use it to bring a lid that was exported beside its base (a print layout) into its assembled place.
- `box`: `[[x0, y0, z0], [x1, y1, z1]]`, a solid block. Use blocks for anything the model leaves out: a battery, a module's body, a stand, a lid you don't have a file for.
- `name`: optional, shown in messages.
- `print`: `false` for parts that are not printed (a battery, a bought module). They are left out of `base_grooved.stl`.

**A body you don't add as a part does not exist for the router, and wires go straight through it.**

## boards

```json
{"ref": "ESP", "part": "esp32-devkitc-v4", "at": [35, 35, 2], "rotate": 90}
```

- `ref`: your name for it. Its pins become `ESP.1`, `ESP.2`… and `ESP.IO21` for labels that appear once.
- `part`: a library key from `wire-anything boards`.
- `at`: the centre of the board's **underside**. Its height is the top of whatever the board rests on: the floor, the post tops, a stand.
- `rotate`: degrees, a multiple of 90, **counter-clockwise seen from above** (looking down along base_normal). At `rotate: 0`, every library board with a USB port has it on the −x end. So `90` points USB to −y, `180` to +x, `270` to +y. Check with `wire-anything boards --show KEY`.
- `side`: `base` (default) or `lid`.

The tool works out each pin's height itself: board top, plus the wire's radius, plus clearance. Don't add anything. A wire leaves each pin straight toward the board's nearest edge.

A board with no `bodies` in its library entry gets one 3 mm block between its pin rows, so wires go around its chips.

## pads (custom pins)

```json
"pads": {
  "SONAR.VCC": {"at": [55, 8, 14], "exit": [0, 1]},
  "BTN.1": {"at": [100, 40, 2.75]}
}
```

- The name is `PART.PIN`: letters, digits and `_` before the dot; letters, digits, `_`, `+` and `-` after it (`JACK.+`).
- `at` is where the wire's centre ends. For a pin on a surface: **surface height + wire radius + 0.05**. On a 2 mm floor with 1.4 mm wire: 2 + 0.7 + 0.05 = 2.75. `wire-anything probe project.json X Y` prints this number.
- `exit` (optional): `[dx, dy]`, the direction the wire should leave in, seen from above. Use it for pins at a board's edge or pins that stick up.
- A pad must sit in open space, above a base part. `wire-anything check` reports a pad with no base part anywhere below it, or one inside a part. A pad high above the floor is fine when it has an `exit` (a pin sticking up).
- Pins in a row are 2.54 mm apart unless the datasheet says otherwise.
- A custom part's body is not an obstacle until you add it as a `box` part. Leave its pins just outside the box.

## Wiring: netlist and wires

`netlist: "wiring.csv"` reads a table with columns `from,to,colour,awg,diameter_mm,note` (see [wiring-rules.md](wiring-rules.md)). Its wires get ids W1, W2… in row order.

`netlist: "board.net"` reads a KiCad netlist. Its refs and pin numbers must match your placed boards and pads. The tool joins each net's pins with the shortest tree. Pins on parts you didn't place are listed in `skipped_pins` in result.json.

`wires` in project.json holds wires as objects:

```json
"wires": [
  {"id": "U1", "from": "ESP.IO21", "to": "BME.SDA", "colour": "blue", "note": "I2C data"},
  {"id": "U2", "from": "JACK.+", "to": "RELAY.COM", "colour": "red", "awg": 20,
   "via": [[100, 30, 2.95]]},
  {"id": "U3", "from": "ESP.GND", "to": "BME.GND", "colour": "black", "locked": true, "path": [[..], [..]]}
]
```

- `via`: points the wire must pass, in order.
- `locked: true` with `path`: keep exactly this path. It is dropped and routed again if an end moved or a keep-out area now covers it.
- Ids must be unique across the netlist and `wires`. **Use one or the other**: the MCP `set_wires` tool replaces `wires` and keeps the netlist, so using both lists every wire twice.

## settings

Override the router's costs for a mode. Most projects never need this.

| Key | enclosure | breadboard | Meaning |
|---|---|---|---|
| `turn45` | 5 | never | extra cost of a 45° bend, in mm of wire |
| `turn90` | 8 | 10 | extra cost of a 90° bend |
| `over_part` | 1.6 | never | cost factor for running over a part (`null`: never) |
| `cross` | 5 | 60 | cost of passing over or under another wire, on top of the climb |
| `zbend` | 4 | 12 | extra cost of turning to go up or down (heights are layers one wire thick) |
| `climb_cost` | 3 | 10 | cost per mm of going up or down |
| `high` | 0.02 | 0.05 | cost factor per mm a wire runs above the base, so it lies low |
| `hug` | 0.85 | 0.7 | cost factor right beside another wire (below 1 makes ribbons) |
| `bundle` | 0.5 | 0.5 | cost factor right beside a wire that starts and ends near this one (makes bundles) |
| `weight` | 3 | 3 | above 1 the search is faster and may take a path up to that many times the cheapest |
| `routing` | `"3d"` | `"3d"` | `"3d"`: each wire takes whatever height pays, climbing over parts and wires. `"2d"`: each wire lies as low as it can and rises only to pass a wire or part or reach a pin (about 20% more wire) |
| `together` | false | false | `true`: route every wire at once and let them settle who gets which room: neater bundles, much slower |
| `rounds` | 40 | 40 | with `together`: the most rounds before the wires still in another's way are routed around it |
| `passes` | 3 | 3 | rounds of ripping up and routing again |

Cut lengths include slack at each end: 10 mm per end in enclosure mode, none on a breadboard. They are rounded up to 5 mm (enclosure) or 2.54 mm (breadboard). Example: a 43.1 mm route plus 2 × 10 mm is 63.1 mm, which rounds up to 65 mm.
