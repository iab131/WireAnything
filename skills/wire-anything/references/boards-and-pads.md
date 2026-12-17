# Boards and pins

## The library

```bash
wire-anything boards              # every board: key, pin count, name
wire-anything boards --show KEY   # one board: size, every pin with its label and position, USB end, pin 1
wire-anything boards --show KEY --notes   # ...plus where its numbers come from and which version of the board it is
```

Always list the library with the command. Don't trust a list in any doc: the library grows.

**Match the exact board, not just the chip.** Library entries are specific breakouts. A generic 4-pin BME280 or a 4-pin SSD1306 OLED is **not** the Adafruit 7- or 8-pin breakout in the library: its pins, size and order differ. Use custom pads for it (below), or make it a board with a header (below). Each entry's notes, shown by `--show KEY --notes`, say which board it is and where its numbers come from.

## Placing a library board

```json
{"ref": "ESP", "part": "esp32-devkitc-v4", "at": [35, 35, 6], "rotate": 180}
```

- `at`: the centre of the board's underside. Its height is the top of what it rests on (the floor, the post tops).
- `rotate`: degrees, a multiple of 90, counter-clockwise seen from above. At 0, a board's USB end (if it has one) faces −x. So: 0 → USB at −x, 90 → −y, 180 → +x, 270 → +y. Point USB at the case's USB opening: `inspect` on the base shows the wall heights, and a hole in a wall shows up in `probe` as an open gap where the wall should be.
- After placing, run `wire-anything pins project.json` and check one pin you know, for example that pin 1 is where you expect. This catches a wrong rotation before routing.

**Placing a board so two of its pins land on known points** (common on breadboards, where you know which holes two pins sit in): place it at `[0, 0, 0]` with rotate 0, run `pins`, then solve for the offset: `at = known_point − pin_position`. Try the four rotations if the pins don't line up.

**A board mounted upside down** (a display facing out through the lid, a breakout glued face down) has its pins mirrored, and `rotate` can't mirror. `--show KEY --notes` says which side faces down at rotate 0. If the user mounts it the other way, give its pins as custom pads in mirrored order (flip the sign of each pin's board x, then turn as `rotate` would), add its body as a `box` part, and tell the user. Displays are the common case: an entry "seen from the back" sits glass down, but a screen you look at from above sits glass up, so ask.

The tool sets each pin's height itself (board top + wire radius + clearance) and sends each wire straight out toward the board's nearest edge.

## Parts that are not in the library

You have three ways, from quickest to most reusable:

1. **Custom pads.** One pad per pin, in project.json `pads`, plus a `box` part for the body. Best for a part with a few pins (a button, a buzzer, a barrel jack, a relay module's screw terminals).
2. **A header board** (MCP tool `add_header`, or by hand): a board made from 1 or 2 rows of pins 2.54 mm apart, with names. It goes in the project's `library/` folder and is placed like any board. Best for a breakout with a pin header (a 4-pin OLED, an HC-SR04).
3. **A KiCad footprint:** `python -m wire_anything.parts kicad FOOTPRINT.kicad_mod KEY > library/KEY.json`, then edit the pin names to the printed labels and add `"library": ["library"]` to project.json. Best when the part has a footprint and odd pin positions.

A library entry written by hand looks like this. Positions are mm from the board's centre, seen from the top:

```json
{"key": "hc-sr04", "name": "HC-SR04 ultrasonic sensor", "size_mm": [45, 20, 1.6], "usb_end": null,
 "pins": [{"number": "1", "name": "VCC", "x": -3.81, "y": -8.5}, {"number": "2", "name": "TRIG", "x": -1.27, "y": -8.5},
          {"number": "3", "name": "ECHO", "x": 1.27, "y": -8.5}, {"number": "4", "name": "GND", "x": 3.81, "y": -8.5}],
 "bodies": [{"x0": -22, "y0": -6, "x1": 22, "y1": 10, "h": 12}],
 "sources": ["typical module; measure yours"]}
```

`bodies` are the chips and connectors standing on the board (`h` is the height above the board). Without `bodies`, a board with two pin rows gets one 3 mm block between its rows.

## Custom pad height

A pad's `at` is where the wire's centre ends:
- **A pin on a surface:** surface height + wire radius + 0.05. `wire-anything probe project.json X Y` prints this.
- **A breakout glued flat to the floor:** floor + PCB thickness (1.6) + wire radius + 0.05, at the pin's spot, just outside the body box.
- **A pin sticking up into the air:** the pin's tip, with an `exit`.
- **A through-hole pin on a PCB from a STEP file:** the pin's spot is a hole in the PCB mesh, so `probe` sees no floor there. Probe 1 mm beside it, on the copper ring.
- The lift uses the project's default wire size. A thicker wire on that pad needs the pad raised by the difference in radius.

## Typical sizes of common modules

Typical only. Ask the user to measure theirs if it matters.

| Module | Size (mm) | Pins |
|---|---|---|
| HC-SR04 ultrasonic | 45 × 20, transducers 16 mm round, 12 mm tall | VCC, TRIG, ECHO, GND in a row, 2.54 mm apart, on one long edge |
| 1-channel 5 V relay module | 50 × 26 × 19 | DC+, DC−, IN header on one short end; COM, NO, NC screw terminals 5 mm apart on the other |
| 5.5 × 2.1 mm barrel jack | 14 × 9 × 11 | centre is + on most supplies; ask |
| 0.96" 4-pin SSD1306 OLED | 27 × 27 | GND, VCC, SCL, SDA (some clones swap GND and VCC: ask) |
| 4-pin BME280 / BMP280 | 13 × 10 (purple) or 15 × 12 | VIN, GND, SCL, SDA (6-pin versions add CSB, SDO) |
| 6 × 6 mm tactile button | 6 × 6 × 5 | 4 legs in two joined pairs; wiring two diagonally opposite legs always works |
| Cherry MX switch | 14 × 14 cut-out | pins at (+2.54, +5.08) and (−3.81, +2.54) from the centre, seen from above |
