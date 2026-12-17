"""Parts library: boards with their pin positions, so a project only says where each board sits.

A library entry (one JSON file, key.json) gives a board's size and every pin's number, name and position:
    {"key": "rpi-pico", "name": "...", "size_mm": [51, 21, 1], "pins": [{"number": "1", "name": "GP0", "x": ..,
     "y": ..}], "sources": [...]}
Positions are in mm, seen from the top, from the centre of the board's outline. Optional "bodies": [{"x0", "y0",
"x1", "y1", "h"}] are the chips, modules and connectors standing on the board (h: height above the board); without
them, a board with two pin rows gets one 3 mm block filling the space between its rows, so wires go around its
parts instead of through them. Built-in entries live in
wire_anything/library/; a project can add its own folders. `python -m wire_anything.parts kicad FILE.kicad_mod KEY` turns
any KiCad footprint into an entry (pin numbers only; add names by editing the file).

In a project, "boards": [{"ref": "U1", "part": "rpi-pico", "at": [x, y, z], "rotate": 90}] puts the board's bottom
centre at `at`, lying on the base (its top faces base_normal), turned `rotate` degrees. Each pin becomes a pad named
U1.<number>, also reachable as U1.<name> when that name is unique on the board. A wire leaves each pin straight
toward the nearest edge of the board.

On a breadboard a jumper never lies on a board's top: it plugs into a free hole in the pin's own 5-hole strip (a
board plugged in), or into the header socket from above and drops to the table (a board beside the breadboard). So
there each pin's pad is the first hole past the board's nearest edge, in line with the pin (whole 2.54 mm steps), at
the height the board rests on.
"""
import glob
import json
import math
import os
import sys

import numpy as np
import trimesh

from . import sexp
from .model import frame_for

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library")


class Library:
    def __init__(self, folders=()):
        self.entries = {}
        for folder in [HERE, *folders]:
            for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
                with open(path) as f:
                    e = json.load(f)
                for key in ("key", "size_mm", "pins"):
                    if key not in e:
                        raise ValueError(f"{path}: missing {key!r}")
                self.entries[e["key"]] = e                 # a project's own entry replaces a built-in one

    def get(self, key):
        if key not in self.entries:
            raise ValueError(f"no part {key!r} in the library (have: {', '.join(sorted(self.entries))})")
        return self.entries[key]


def place(entry, board, normal=(0, 0, 1), lift=0.3, breadboard=False, hole=2.54):
    """A placed board: its box mesh, its pads {name: {"at", "exit"}} and name aliases {alias: name}.
    lift: how far above the board's top a wire's centre sits on a pin (wire radius plus clearance).
    breadboard: each pad moves to the hole just past the board's nearest edge (see the module's notes)."""
    ref = board["ref"]
    L, W, T = entry["size_mm"]
    a = math.radians(board.get("rotate", 0))
    turn = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    to_model = frame_for(normal).T @ turn                  # board frame (z up) -> model frame (z = base_normal)
    at = np.asarray(board["at"], float)
    boxes = [trimesh.creation.box(bounds=[(-L / 2, -W / 2, 0), (L / 2, W / 2, T)])]
    for b in bodies(entry):
        boxes.append(trimesh.creation.box(bounds=[(b["x0"], b["y0"], T), (b["x1"], b["y1"], T + b["h"])]))
    mesh = trimesh.util.concatenate(boxes)
    mesh.apply_transform(np.vstack([np.hstack([to_model, at[:, None]]), [0, 0, 0, 1]]))
    pads, aliases, names = {}, {}, {}
    for pin in entry["pins"]:
        x, y = pin["x"], pin["y"]
        edges = {(1, 0): L / 2 - x, (-1, 0): x + L / 2, (0, 1): W / 2 - y, (0, -1): y + W / 2}
        out = min(edges, key=edges.get)                    # straight toward the nearest edge
        name = f"{ref}.{pin['number']}"
        spot = (x, y, T + lift)
        if breadboard:                                     # whole holes out, clear of the edge by the wire's width
            k = math.ceil((edges[out] + 2 * lift) / hole - 1e-9)
            spot = (x + out[0] * k * hole, y + out[1] * k * hole, lift)
        pads[name] = {"at": [round(float(v), 4) for v in at + to_model @ spot],
                      "exit": [round(float(v), 6) for v in to_model @ (out[0], out[1], 0)], "label": pin.get("name", "")}
        names.setdefault(pin.get("name"), []).append(name)
    for n, found in names.items():
        if n and len(found) == 1:
            aliases[f"{ref}.{n}"] = found[0]
    return mesh, pads, aliases


def bodies(entry, h=3.0, gap=1.5):
    """The entry's parts standing on the board, or one block between its two pin rows."""
    if "bodies" in entry:
        return entry["bodies"]
    L, W, _ = entry["size_mm"]
    ys = sorted({round(p["y"], 2) for p in entry["pins"]})
    xs = sorted({round(p["x"], 2) for p in entry["pins"]})
    if len(ys) == 2 and ys[1] - ys[0] > 2 * gap + 2:         # rows along x
        return [{"x0": -L / 2, "y0": ys[0] + gap, "x1": L / 2, "y1": ys[1] - gap, "h": h}]
    if len(xs) == 2 and xs[1] - xs[0] > 2 * gap + 2:         # rows along y
        return [{"x0": xs[0] + gap, "y0": -W / 2, "x1": xs[1] - gap, "y1": W / 2, "h": h}]
    return []


def describe(entry, notes=True):
    """A board as plain lines: name, size, USB end, pin 1, body blocks, how rotate turns it, then every pin as
    number,label,x,y at rotate 0 from the board centre (mm). notes=False gives one line counting the notes' lines
    instead of the notes (often long source lists)."""
    L, W, T = entry["size_mm"]
    out = [f"board: {entry['key']}", f"name: {entry.get('name', entry['key'])}",
           f"size_mm: {L} x {W} along x and y at rotate 0, {T} thick"]
    usb = entry.get("usb_end")
    if usb:
        turned = {r: end_after(usb, r) for r in (90, 180, 270)}
        out.append(f"usb_end: {usb} at rotate 0; " + ", ".join(f"{e} at rotate {r}" for r, e in turned.items()))
    else:
        out.append("usb_end: not given in this entry")
    one = next((p for p in entry["pins"] if p["number"] == "1"), None)
    if one:
        out.append(f"pin 1: {one.get('name', '')} at ({one['x']}, {one['y']}), {where_on(one['x'], one['y'], L, W)}")
    blocks = bodies(entry)
    note = "" if "bodies" in entry else " (none given: a block filling the space between its two pin rows)" if blocks \
        else " (none given, and the pins aren't in two rows: no block, so wires may lie on the board's top)"
    out.append(f"bodies: {len(blocks)}{note}")
    r = lambda v: round(v, 2) + 0.0                       # no float noise like -7.390000000000001
    out += [f"body: x {r(b['x0'])} to {r(b['x1'])}, y {r(b['y0'])} to {r(b['y1'])}, {r(b['h'])} mm above the board"
            for b in blocks]
    out.append("rotate: degrees, counter-clockwise looking down on the board from the base_normal side; rotate 90 "
               "turns the board's +x end to its +y")
    out.append("axes: x and y in these lines are the board's own, which are the model's x and y only when base_normal "
               "is +z; for another base_normal, place the board and read where its pins land with: "
               "python -m wire_anything pins project.json")
    if entry.get("notes") and notes:
        out.append(f"notes: {entry['notes']}")
    elif entry.get("notes"):
        n = len(entry["notes"].splitlines())
        out.append(f"notes: {n} line{'s' * (n != 1)}, {len(entry['notes'])} characters, see --notes")
    out.append("pins (number,label,x,y in mm from the board centre at rotate 0):")
    out += [f"{p['number']},{p.get('name', '')},{p['x']},{p['y']}" for p in entry["pins"]]
    return out


def where_on(x, y, L, W, near=3.0):
    """Where a point lies on an L x W board: a corner when it is within `near` mm of two edges, else its nearest edge."""
    ex, ey = L / 2 - abs(x), W / 2 - abs(y)
    sx, sy = ("+x" if x > 0 else "-x"), ("+y" if y > 0 else "-y")
    if ex <= near and ey <= near:
        return f"the {sx} {sy} corner of the board"
    return f"by the {sx} edge, {ex:.2f} mm in" if ex < ey else f"by the {sy} edge, {ey:.2f} mm in"


def end_after(end, rotate):
    """Which end (+x, -y, ...) a board end faces after turning it `rotate` degrees counter-clockwise."""
    v = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}[end]
    a = math.radians(rotate)
    x, y = round(v[0] * math.cos(a) - v[1] * math.sin(a)), round(v[0] * math.sin(a) + v[1] * math.cos(a))
    return {(1, 0): "+x", (-1, 0): "-x", (0, 1): "+y", (0, -1): "-y"}[(x, y)]


def from_kicad(path, key, thickness=1.6):
    """A library entry from a KiCad footprint (.kicad_mod): pads become pins, the fabrication outline (or the
    courtyard, or the pads plus 1 mm) becomes the board. KiCad's y points down; it is turned to point up."""
    with open(path) as f:
        fp = sexp.parse(f.read())
    pins = []
    for pad in sexp.find(fp, "pad"):
        at = sexp.first(pad, "at")
        if len(pad) < 2 or at is None or pad[1] == "":
            continue                                       # unnumbered pads are mechanical (mounting holes)
        pins.append({"number": pad[1], "name": pad[1], "x": float(at[1]), "y": -float(at[2])})
    if not pins:
        raise ValueError(f"{path}: no numbered pads")
    outline = []
    for layer in ("F.Fab", "F.CrtYd"):
        for kind in ("fp_line", "fp_rect"):
            for item in sexp.find(fp, kind):
                if sexp.value(item, "layer") == layer:
                    for end in ("start", "end"):
                        e = sexp.first(item, end)
                        if e:
                            outline.append((float(e[1]), -float(e[2])))
        if outline:
            break
    if not outline:
        outline = [(p["x"] + dx, p["y"] + dy) for p in pins for dx in (-1, 1) for dy in (-1, 1)]
    xs, ys = [q[0] for q in outline], [q[1] for q in outline]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    for p in pins:
        p["x"], p["y"] = round(p["x"] - cx, 4), round(p["y"] - cy, 4)
    return {"key": key, "name": fp[1] if len(fp) > 1 and isinstance(fp[1], str) else key,
            "size_mm": [round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3), thickness],
            "pins": pins, "sources": [os.path.basename(path)],
            "notes": "From a KiCad footprint: pin names are pin numbers; edit them to the real labels."}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 3 or argv[0] != "kicad":
        print("usage: python -m wire_anything.parts kicad FOOTPRINT.kicad_mod KEY [THICKNESS_MM] > KEY.json")
        return 2
    print(json.dumps(from_kicad(argv[1], argv[2], float(argv[3]) if len(argv) > 3 else 1.6), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
