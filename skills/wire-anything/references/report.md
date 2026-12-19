# Reading the report

`wire-anything project.json out` writes `out/report.txt` and exits with 0 if it passed, 1 if it failed.

## What PASSED means

**PASSED** means every wire has a path, no wire goes into a part or the lid, no two wires go through each other, no pile of wires is taller than the room it lies in, and `check` found no ERROR. So the lid closes. Solder joints are allowed to touch: the wire ends at a pin don't count.

It says nothing about electrics: voltage, current and what each pin does are your job (see [wiring-rules.md](wiring-rules.md)).

## The layout of report.txt

1. `PASSED (enclosure, 3d routing, 12 wires routed, 0 not)` or `FAILED (...)`. Only this line decides.
2. One line per failed or troubled wire: `FAILED ...` and `PROBLEM ...` lines. Act on these. `PROBLEM check: ...` lines are the ERRORs `wire-anything check` finds (a pin in the wrong place, a model in metres); they fail the run even when every wire routed. `NOTE ...` lines name a wire that goes the long way round (over twice its straight distance and 50 mm more), usually to avoid crossing another wire. They don't fail the run: if the user wants it shorter, turn the board so its pins face where the wire goes (the usual cause), give the wire a `via` point, or move a part. A `check:` heading follows with the warnings, which don't fail it.
3. Every wire: id, status, its ends (`ESP.25 (IO21)`: pin number, then label), cut length and bends.
4. Neatness: crossings, bends per wire, height reversals, total length to cut.
5. In enclosure mode with a lid: `lid clearance: least room between a wire and the lid above it ... mm`. Give this number to the user.

Console lines like `rerouted W4 around a clash a check found (normal; ...)` are the router repairing its own work. They are not errors.

## FAILED lines: why a wire has no route

Each line names its own cause. Change the input, never the routed paths.

| The line ends with | `code` in result.json | What to do |
|---|---|---|
| `other wires already fill every way between its pins` | `crowded` | The channel is full. Move a part to open a wider way, use thinner wire, or lay this wire earlier (give it red or black, which go first). |
| `other pins block every way out` | `boxed_in` | Its pin is boxed in by other pins. Pick a pin with the same function nearer the board's edge, or leave more room round it. |
| `the only way runs over a part, which this mode does not allow` | `over_part` | Breadboard mode never crosses a part. Move the part, or route around it. On a breadboard, a library board placed beside the breadboard often causes this: see [breadboard.md](breadboard.md). |
| `a keep-out area closes off every way` | `keepout_area` | A `keepouts` box blocks it. Move or shrink the box, or give the wire `via` points round it. |
| `the only ways were where it got stuck under the lid before` | `lid_before` | The wire found room only where an earlier try hit the lid. Lower nearby wires, use thinner wire, or raise the lid. |
| `parts, walls or the lid close off every way` | `sealed` | The pin is outside the open space or sealed in. Check its pad height with `wire-anything probe`, that base_normal points the right way, and that the lid sits over the base (`wire-anything inspect project.json`). |

## PROBLEM lines: a wire has a path, but it doesn't fit

| Line | `code` in result.json | What to do |
|---|---|---|
| `PROBLEM W3 (...): into the lid` or `into the lid or a part above by X mm` | `into_lid` (`into_part` for `into a part by X mm` or `through a part at its joint`) | The lid is too low for that wire there. Use thinner wire, move the wire's ends so its path avoids the low spot, or raise the lid. |
| `PROBLEM pile at (x, y, z) at pad P: wires W1, W2 lie on each other, X mm thick together, where the gap is Y mm` | `stack_too_tall` | Too many wires stacked in one place. If it is at a pad where a chain of wires meets, wire that net as a star from the controller instead of a chain, or give the pin more headroom. Elsewhere: spread the wires (move a part, or give one wire `via` points). |

## result.json, for details

- `wires`: each wire's `path` (model coordinates), cut length, size and status. Copy a `path` here to lock a wire.
- `problems`: `unrouted` (with `why`), `piles_too_tall`, and each wire's issues. Each entry also has a `code` (the tables above; `through_wire` for two wires through each other).
- `failures`: every problem in one list, `{code, wire, wires, at, detail}` (a pile also has `pad`). `check_error` is a `PROBLEM check:` line. Programs should act on `code`, never on the words.
- `skipped_pins`: KiCad netlist pins on parts you didn't place.
- `"kept": false` on a wire you locked: its lock was dropped, because a pin moved or a keep-out area now covers it.
- `neatness` and `lid_clearance`.

## When it passes

Neatness is a bonus, not a requirement. If the user cares, compare `crossings` and `bends per wire` between runs, and try moving a part or swapping to an equivalent pin. Don't loop on it: two or three tries is enough.
