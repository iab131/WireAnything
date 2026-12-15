"""Checked edits to a project.json: the MCP tools change projects only through Project.edit, which writes the whole
file or nothing and puts the old file back if the new one would not load. Agents without the MCP tools may also edit
project.json by hand; load_project checks it the same way when they route."""
import json
import math
import os
import re
import threading

import numpy as np
import trimesh

from . import AWG_MM, load_project, parts
from .model import load_mesh, part_mesh
from .route import MODES

WIRE_COLOURS = ("red", "black", "blue", "green", "yellow", "orange", "purple", "white")
NEW_PROJECT = {"mode": "enclosure", "base_normal": [0, 0, 1], "grid_mm": 0.5, "wire_diameter_mm": AWG_MM[24],
               "parts": [], "pads": {}, "wires": []}                   # 24 AWG hookup wire: what most makers have
GRID_FOR = {"enclosure": 0.5, "breadboard": 1.27}                     # breadboard holes sit 2.54 mm apart
PART_FILES = ("stl", "obj", "3mf", "glb", "step", "stp")
PITCH = 2.54
MADE_HERE = "made by add_header"


def number(v, what, lo=-1e6, hi=1e6):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{what} must be a number from {lo:g} to {hi:g}")
    return v


def point(v, what):
    if not isinstance(v, list) or len(v) != 3:
        raise ValueError(f"{what} must be a point [x, y, z]")
    return [round(number(x, what), 3) for x in v]


def wire_size(w, what):
    """A new or edited wire's size keys: {"awg": n}, {"diameter_mm": d}, or {} for the project's default size."""
    if "awg" in w and "diameter_mm" in w:
        raise ValueError(f"{what}: give awg or diameter_mm, not both")
    if "awg" in w:
        g = w["awg"]
        if isinstance(g, bool) or not isinstance(g, int) or g not in AWG_MM:
            raise ValueError(f"{what}: AWG {g!r} is not a size we know ({', '.join(map(str, sorted(AWG_MM)))}); "
                             "give the wire's outer diameter in mm instead")
        return {"awg": g}
    if "diameter_mm" in w:
        return {"diameter_mm": number(w["diameter_mm"], f"{what}: the diameter in mm", 0.1, 10)}
    return {}


def inside(here, rel):
    here = os.path.realpath(here)
    return os.path.commonpath([here, os.path.realpath(os.path.join(here, rel))]) == here


def labels(pads):
    """PICO.GP1 -> PICO.21, when the label is unique on its board (None when two pins share it)."""
    by_label = {}
    for pad, d in pads.items():
        key = f"{pad.split('.')[0]}.{d.get('label', '')}"
        by_label[key] = None if key in by_label else pad
    return by_label


def drop_wires(raw, gone):
    """Remove the file's own wires with an end where gone(end) is true."""
    raw["wires"] = [w for w in raw.get("wires", []) if not (gone(w.get("from", "")) or gone(w.get("to", "")))]


def distance(mesh, at):
    """How far a point is from a mesh's surface (no rtree needed)."""
    at = np.asarray(at, float)
    lo, hi = mesh.bounds
    if (at < lo - 5).any() or (at > hi + 5).any():
        return math.inf
    # shortcut: one point against every triangle; fine for parts up to a few hundred thousand triangles
    tri = mesh.triangles
    return float(np.linalg.norm(trimesh.triangles.closest_point(tri, np.tile(at, (len(tri), 1))) - at, axis=1).min())


class Project:
    """One project.json, loaded and checked, with the edits the MCP tools make to it."""

    def __init__(self, path):
        if os.path.isdir(path) or not path.lower().endswith(".json"):   # a folder, maybe not made yet
            path = os.path.join(path, "project.json")
        self.path = os.path.abspath(path)
        self.here = os.path.dirname(self.path)
        if not os.path.exists(self.path):
            os.makedirs(self.here, exist_ok=True)
            self.write(NEW_PROJECT)
        self.lock = threading.Lock()                   # one route at a time
        self.edit_lock = threading.Lock()              # one edit at a time: each one reads, changes, writes the file
        self.reload()

    def reload(self):
        """Load the project, and note which wire ids are in the file's own "wires" (the rest come from the netlist).
        A project with no parts or boards yet loads as an empty scene that keeps its pads and wires, checked the same
        way. Files the project names must be inside its folder: a project.json from someone else can't read others."""
        with open(self.path) as f:
            raw = json.load(f)
        named = [q.get("file") for q in raw.get("parts", []) if isinstance(q, dict)] + [raw.get("netlist")]
        for rel in named + list(raw.get("library", [])):
            if isinstance(rel, str) and not inside(self.here, rel):
                raise ValueError(f"a project only opens files inside its own folder, not {rel!r}")
        try:
            project = load_project(self.path)
        except ValueError as e:
            if not str(e).endswith(": no parts or boards"):
                raise
            check = self.path + ".check"               # load it with a stand-in part, so the wires are checked too
            with open(check, "w") as f:
                json.dump({**raw, "parts": [{"box": [[0, 0, 0], [1, 1, 1]]}]}, f)
            try:
                project = load_project(check)
            except ValueError as e:
                raise ValueError(str(e).replace(check, self.path)) from None
            finally:
                os.remove(check)
            project["parts"] = []
        library = parts.Library([os.path.join(self.here, d) for d in raw.get("library", [])])
        self.raw, self.project, self.library = raw, project, library
        self.own = [w.get("id") for w in raw.get("wires", [])]

    def write(self, raw):
        """Save the project (a dict, or the old file's text to put back)."""
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            f.write(raw if isinstance(raw, str) else json.dumps(raw, indent=1, ensure_ascii=False) + "\n")
        os.replace(tmp, self.path)                     # whole file or nothing

    def edit(self, change):
        """The one way to change the project file: change(raw) edits the file's JSON in place (or raises ValueError),
        then the file is written and loaded again; if it no longer loads, the old file goes back."""
        with self.edit_lock:
            with open(self.path) as f:
                text = f.read()
            raw = json.loads(text)
            change(raw)
            self.write(raw)
            try:
                self.reload()
            except Exception as e:                     # load_project disagrees: put the old file back
                self.write(text)
                self.reload()
                raise ValueError(f"the project would not load after this change: {str(e).replace(self.path + ': ', '')}")

    def edit_wires(self, add=(), remove=()):
        """Add wires ({from, to, colour, note, awg or diameter_mm}) and remove wires by id, in the file's own "wires"
        list. Raises ValueError, with nothing written, if any part of the request is wrong."""
        add, remove = list(add), list(remove)

        def change(raw):
            wires = raw.get("wires", [])
            p = self.project
            for i in remove:
                if i not in self.own:
                    raise ValueError(f"wire {i!r} comes from the wiring file, so change it in that file" if
                                     any(w["id"] == i for w in p["wires"]) else f"no wire {i!r} in the project file")
            pads = p["pads"]
            by_label = labels(pads)
            pairs = {frozenset((w["from"], w["to"])) for w in p["wires"] if w["id"] not in remove}
            used = {w["id"] for w in p["wires"]} | set(self.own)
            new, n = [], 0
            for k, w in enumerate(add, 1):
                if not isinstance(w, dict) or set(w) - {"from", "to", "colour", "note", "awg", "diameter_mm"}:
                    raise ValueError(f"new wire {k}: must be an object with only from, to, colour, note, awg and diameter_mm")
                ends = []
                for end in ("from", "to"):
                    v = w.get(end)
                    v = by_label.get(v) or v if isinstance(v, str) else None
                    if v not in pads:
                        raise ValueError(f"new wire {k}: {end} {w.get(end)!r} is not a pin in this project")
                    ends.append(v)
                if ends[0] == ends[1]:
                    raise ValueError(f"new wire {k}: both ends are {ends[0]}")
                if frozenset(ends) in pairs:
                    raise ValueError(f"new wire {k}: {ends[0]} and {ends[1]} are already wired")
                if w.get("colour") not in WIRE_COLOURS:
                    raise ValueError(f"new wire {k}: colour must be one of {', '.join(WIRE_COLOURS)}")
                note = w.get("note", "")
                if not isinstance(note, str) or len(note) >= 200:
                    raise ValueError(f"new wire {k}: note must be text under 200 characters")
                size = wire_size(w, f"new wire {k}")
                pairs.add(frozenset(ends))
                n += 1
                while f"U{n}" in used:
                    n += 1
                new.append({"id": f"U{n}", "from": ends[0], "to": ends[1], "colour": w["colour"], "note": note, **size})
            raw["wires"] = [w for w in wires if w.get("id") not in remove] + new

        self.edit(change)

    def setup(self, mode=None, wire_diameter_mm=None):
        """The project's own choices: breadboard or enclosure (with the grid that suits it), and the wire size."""
        def change(raw):
            if mode is not None:
                if mode not in MODES:
                    raise ValueError(f"mode must be one of {', '.join(MODES)}")
                raw["mode"], raw["grid_mm"] = mode, GRID_FOR.get(mode, raw.get("grid_mm", 0.5))
            if wire_diameter_mm is not None:
                raw["wire_diameter_mm"] = number(wire_diameter_mm, "the wire size", 0.1, 10)
        self.edit(change)

    def add_part(self, file, side="base"):
        """Copy a 3D model into parts/ beside the project and add it as a base or lid part."""
        ext = os.path.splitext(file)[1].lower().lstrip(".")
        if ext not in PART_FILES:
            raise ValueError(f"{file!r}: a part must be .{', .'.join(PART_FILES)}")
        if side not in ("base", "lid"):
            raise ValueError("side must be base or lid")
        with open(file, "rb") as f:
            data = f.read()
        if not data:
            raise ValueError(f"{file} is empty")
        folder = os.path.join(self.here, "parts")
        os.makedirs(folder, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(os.path.basename(file))[0]).strip("_-")[:40] or "part"
        for n in range(1000):
            name = f"{stem}{f'-{n}' if n else ''}.{ext}"
            try:
                with open(os.path.join(folder, name), "xb") as f:   # x: never overwrite an existing file
                    f.write(data)
                break
            except FileExistsError:
                continue
        else:
            raise ValueError("too many files with that name")
        path = os.path.join(folder, name)
        try:
            try:
                load_mesh(path)
            except Exception as e:
                raise ValueError(f"could not read {file} as a 3D model: {e}")
            self.edit(lambda raw: raw.setdefault("parts", []).append({"file": "parts/" + name, "side": side}))
        except Exception:
            os.remove(path)                            # not used: don't leave it behind
            raise

    def add_header(self, key, pins, rows=1, labels=(), length=None, width=None):
        """A board that isn't in the library, made from its pin header: 1 or 2 rows of pins 2.54 mm apart, numbered
        along the first row and back along the second (like a chip), named from labels. Saved as a library entry in
        the project's library/ folder; place it with add_board like any board."""
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", key):
            raise ValueError("the board's name must be 1 to 40 lowercase letters, digits or -, like bme280")
        folder = os.path.join(self.here, "library")
        file = os.path.join(folder, key + ".json")
        if os.path.islink(folder) or os.path.islink(file):
            raise ValueError("the project's library folder or file is a link: Wire Anything won't write through it")
        mine = False                                   # one add_header made before: make it again, over the old one
        if os.path.isfile(file):
            with open(file) as f:
                mine = json.load(f).get("sources") == [MADE_HERE]
            if not mine:
                raise ValueError(f"library/{key}.json is already in the project folder: pick another name")
        if key in self.library.entries and not mine:
            raise ValueError(f"there is already a board called {key} in the library")
        if rows not in (1, 2):
            raise ValueError("rows must be 1 or 2")
        if isinstance(pins, bool) or not isinstance(pins, int) or not 1 <= pins <= 40:
            raise ValueError("pins per row must be a whole number from 1 to 40")
        labels = list(labels or [])
        if len(labels) > rows * pins or \
                any(not isinstance(t, str) or not re.fullmatch(r"[A-Za-z0-9_+-]{0,20}", t) for t in labels):
            raise ValueError(f"give at most {rows * pins} pin names, each letters, digits, _, + or -")
        length = number(pins * PITCH + PITCH if length is None else length, "the length", pins * PITCH, 300)
        width = number((10.16 if rows == 1 else 17.78) if width is None else width, "the width",
                       PITCH if rows == 1 else 2 * PITCH, 300)
        y = [-width / 2 + PITCH / 2] if rows == 1 else [-width / 2 + PITCH / 2, width / 2 - PITCH / 2]
        out = []
        for r, yr in enumerate(y):
            for k in range(pins):
                x = (k - (pins - 1) / 2) * PITCH * (1 if r == 0 else -1)
                num = len(out) + 1
                out.append({"number": str(num), "name": labels[num - 1] if num <= len(labels) else "",
                            "x": round(x, 3), "y": round(yr, 3)})

        def change(raw):
            os.makedirs(folder, exist_ok=True)
            with open(file, "w") as f:
                json.dump({"key": key, "name": f"{key} ({rows} x {pins} pins, made by add_header)",
                           "size_mm": [length, width, 1.6], "pins": out, "sources": [MADE_HERE]}, f, indent=1)
            if "library" not in raw.get("library", []):
                raw["library"] = raw.get("library", []) + ["library"]
        self.edit(change)

    def add_keepout(self, box):
        """An area no wire may run over (seen from above), between two opposite corners."""
        if not isinstance(box, list) or len(box) != 2:
            raise ValueError("a keep-out area needs two corners")
        lo, hi = (point(q, "a corner") for q in box)

        def change(raw):
            n = np.asarray(raw.get("base_normal", (0, 0, 1)), float)
            d = np.subtract(hi, lo)
            if np.linalg.norm(d - d @ n / (n @ n) * n) < 0.5:   # seen from above (along the base's up), one spot
                raise ValueError("the two corners are the same spot seen from above: give two opposite corners")
            raw.setdefault("keepouts", []).append(
                {"box": [[min(x, y) for x, y in zip(lo, hi)], [max(x, y) for x, y in zip(lo, hi)]]})
        self.edit(change)

    def remove_part(self, index):
        def change(raw):
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(raw.get("parts", [])):
                raise ValueError("no such part")
            mesh = part_mesh(self.project["parts"][index])     # parts come first in load_project, boards after
            near = raw.get("wire_diameter_mm", 0.5) / 2 + raw.get("clearance_mm", 0.05) + 0.5
            on = [n for n, d in raw.get("pads", {}).items() if distance(mesh, d["at"]) <= near]
            if on:
                raise ValueError(f"pins {', '.join(on)} sit on this part: remove them first")
            raw["parts"].pop(index)                    # its file stays in parts/
        self.edit(change)

    def add_board(self, ref, part, at, rotate=0):
        def change(raw):
            if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,20}", ref):
                raise ValueError("a board's name (ref) must be 1 to 20 letters, digits or _, like U1")
            if any(b.get("ref") == ref for b in raw.get("boards", [])):
                raise ValueError(f"there is already a board named {ref}")
            if any(n.split(".")[0] == ref for n in self.project["pads"]):
                raise ValueError(f"pins named {ref}.something already exist; pick another name")
            if part not in self.library.entries:
                raise ValueError(f"no part {part!r} in the library")
            raw.setdefault("boards", []).append({"ref": ref, "part": part, **place(at, rotate)})
        self.edit(change)

    def move_board(self, ref, at=None, rotate=None):
        def change(raw):
            board(raw, ref).update(place(at, rotate))
        self.edit(change)

    def remove_board(self, ref):
        def change(raw):
            board(raw, ref)
            raw["boards"] = [b for b in raw["boards"] if b.get("ref") != ref]
            drop_wires(raw, lambda end: end.split(".")[0] == ref)   # its pins are gone: so are the wires to them
        self.edit(change)

    def add_pad(self, name, at):
        def change(raw):
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,20}\.[A-Za-z0-9_+-]{1,20}", name):
                raise ValueError("a pin name must be part.pin: the part 1 to 20 letters, digits or _; the pin 1 to 20 "
                                 "letters, digits, _, + or -, like sensor.SDA or batt.+")
            if name in self.project["pads"]:
                raise ValueError(f"there is already a pin named {name}")
            if any(b.get("ref") == name.split(".")[0] for b in raw.get("boards", [])):
                raise ValueError(f"{name.split('.')[0]} is a board: give the pin another part name")
            raw.setdefault("pads", {})[name] = {"at": point(at, "at")}
        self.edit(change)

    def remove_pad(self, name):
        def change(raw):
            if name not in raw.get("pads", {}):
                raise ValueError(f"{name!r} belongs to a board; move or remove the board instead"
                                 if name in self.project["pads"] else f"no pin {name!r}")
            del raw["pads"][name]
            drop_wires(raw, lambda end: end == name)
        self.edit(change)


def board(raw, ref):
    for b in raw.get("boards", []):
        if b.get("ref") == ref:
            return b
    raise ValueError(f"no board {ref!r}")


def place(at, rotate):
    """A board's checked at and rotate (whole quarter turns); a None leaves that key out."""
    out = {}
    if at is not None:
        out["at"] = point(at, "at")
    if rotate is not None:
        r = number(rotate, "rotate", -3600, 3600)
        if r % 90:
            raise ValueError("rotate must be a multiple of 90 degrees")
        out["rotate"] = int(r) % 360
    return out
