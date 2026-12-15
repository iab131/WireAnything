"""Read a Fritzing sketch (.fzz).

  python -m wire_anything fritzing SKETCH.fzz OUT_DIR [--force]
      A breadboard-mode project from the sketch's breadboard view: OUT_DIR/project.json, wiring.csv (one row per
      jumper wire), parts/*.stl, human.json (the wires as the author drew them) and convert_notes.txt (every guess).
      Existing files in OUT_DIR are left alone unless --force.
  python -m wire_anything fritzing SKETCH.fzz --list
      What is electrically connected, to write your own wiring table (for an enclosure). stdout is a CSV, from,to,net,
      one row per connection as part.pin,part.pin (instance titles like LED1, R2, Arduino1); a net of 3+ pins is a
      chain of rows with the same net. Jumper wires, breadboard strips and rails are merged away. stderr lists the
      parts (title, module id, whether pin names were found) and notes. So `... --list > wiring.csv` keeps only the CSV.

The .fzz is read as data only (a zip with one .fz XML file, plus .fzp/.svg files for parts that are not in
Fritzing's core library). Pin names come from those .fzp files; a core part (Arduino Uno, resistor, LED...) has none
in the .fzz, so its pins stay Fritzing connector ids (connector51) and are reported as unknown, never guessed.
"""
import argparse
import csv
import io
import json
import math
import os
import re
import shlex
import sys
import xml.etree.ElementTree as ET
import zipfile

import trimesh

PX = 25.4 / 90                    # Fritzing breadboard view: 90 px per inch, holes every 9 px (2.54 mm)
SLAB = 8.5                        # breadboard height, mm (guess: a common solderless breadboard)
BOX_H = 3.0                       # height of every part box, mm (only needs to be taller than a wire)
LEG_MARGIN = 1.0                  # box reaches this far past a part's outer legs, mm (guess)
NAMED = {"red": "#cc1414", "black": "#404040", "blue": "#418dd9", "yellow": "#fff800", "green": "#25cc35",
         "white": "#ffffff", "orange": "#ef6100", "purple": "#ab58a2", "brown": "#8c3b00", "grey": "#999999"}
SKIP = ("GroundModuleID", "PowerLabelModuleID", "NoteModuleID", "LogoImageModuleID", "PCBModuleID", "NetLabel")  # not parts
# things that only carry current from one pin to another: merged into nets, never printed as a part (plus breadboards)
CONDUCTORS = ("WireModuleID", "ViaModuleID", "GroundPlaneModuleID", "Stripboard", "Perfboard")
HOLE = re.compile(r"pin(\d+)([A-Z])$")
BOARD_FZP = re.compile(r"(?i)^[a-z_]*breadboard[\w-]*\.fzp$")   # Half_breadboard.fzp, breadboard2.fzp; not "Breadboard Power Supply.fzp"
RAILS = set("WXYZ")


def colour_name(hexc):
    """The nearest wire colour name; red and black wires are routed first."""
    if not hexc:
        return "grey"
    rgb = [int(hexc.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return min(NAMED, key=lambda n: sum((a - int(NAMED[n][1 + 2 * i:3 + 2 * i], 16)) ** 2 for i, a in enumerate(rgb)))


def svg_size_px(text):
    """Width and height of an SVG in Fritzing px (90 per inch)."""
    root = ET.fromstring(text)
    out = []
    for key in ("width", "height"):
        m = re.match(r"([\d.]+)\s*([a-z]*)", root.get(key, ""))
        v, unit = float(m.group(1)), m.group(2)
        out.append(v * {"in": 90, "mm": 90 / 25.4, "cm": 900 / 25.4, "pt": 90 / 72, "px": 1, "": 1}[unit])
    return out


def place(geom, local):
    """A point in a part's own picture into the scene (Qt: position plus the item's transform)."""
    x, y = float(geom.get("x")), float(geom.get("y"))
    t = geom.find("transform")
    if t is None:
        return x + local[0], y + local[1]
    m = {k: float(v) for k, v in t.attrib.items()}
    return (x + m["m11"] * local[0] + m["m21"] * local[1] + m["m31"],
            y + m["m12"] * local[0] + m["m22"] * local[1] + m["m32"])


def drawn(seg, chain, start):
    """The path the author drew, from the end at `start` to the other: walk the chain segment by segment."""
    s, k = next((s, k) for s in sorted(chain) for k in (0, 1)
                if not any(o in seg for o, _ in seg[s]["to"][k]) and math.dist(seg[s]["ends"][k], start) < 1e-6)
    pts, used = [seg[s]["ends"][k]], set()
    while True:
        used.add(s)
        far = seg[s]["ends"][1 - k]
        pts.append(far)
        nxt = [o for o, _ in seg[s]["to"][1 - k] if o in seg and o not in used]
        if not nxt:
            break
        s = nxt[0]
        k = min((0, 1), key=lambda j: math.dist(seg[s]["ends"][j], far))
    return [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 1e-6]


def is_breadboard(i):
    """A solderless breadboard instance. Module ids can be bare hashes, and other parts have 'Breadboard' in theirs,
    so go by its holes (pin30J) or its .fzp file name, never by a substring of the module id."""
    return bool(BOARD_FZP.match(os.path.basename((i.get("path") or "").replace("\\", "/")))
                or any(HOLE.match(c.get("connectorId") or "") for c in i.iter("connector")))


def is_conductor(i):
    mref = i.get("moduleIdRef") or ""
    return is_breadboard(i) or any(s in mref for s in CONDUCTORS + SKIP) or is_symbol(mref)


def safe_title(t):
    """A part name that survives part.pin and CSV: no commas, dots, spaces or leading '#'."""
    return re.sub(r"[^A-Za-z0-9_+-]+", "_", t).strip("_") or "part"


def is_symbol(mref):
    """A schematic ground, power or net label symbol: joins nets by name, is not a part."""
    return mref in ("GroundModuleID", "PowerModuleID", "PowerLabelModuleID") or "NetLabel" in mref


def read(fzz):
    """(zip, .fz root, {modelIndex: (title, instance)}, notes). Titles are made safe for part.pin and unique (Fritzing
    allows two parts called J10). Raises ValueError when it is not a Fritzing sketch."""
    try:
        z = zipfile.ZipFile(fzz)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError(f"{fzz}: not a .fzz (a zip): {e}")
    fz = next((n for n in z.namelist() if n.endswith(".fz")), None)
    if fz is None:
        raise ValueError(f"{fzz}: no .fz sketch inside; save it from Fritzing as .fzz")
    try:
        root = ET.fromstring(z.read(fz))
    except ET.ParseError as e:
        raise ValueError(f"{fzz}: {fz} is not valid XML: {e}")
    inst, used, notes = {}, set(), []
    for i in root.iter("instance"):
        if i.find("views") is None or not len(i.find("views")):      # LEDs carry empty copies of themselves; skip those
            continue
        raw = i.findtext("title") or i.get("moduleIdRef") or "part"
        title = base = safe_title(raw)
        k = 1
        while title in used:
            k += 1
            title = f"{base}_{k}"
        used.add(title)
        if title != raw and not is_conductor(i):
            why = f"another part is also called {base}" if title != base else \
                "the title has characters that break part.pin or CSV"
            notes.append(f"part {raw!r} is called {title} here: {why}; use {title} in your wiring table")
        inst[i.get("modelIndex")] = (title, i)
    return z, root, inst, notes


def pin_names(z):
    """{moduleId: ({connectorId: name}, [[connectorId on one internal bus]], [repeated names])} from the .fzp files
    in the .fzz. A name several connectors share (8 relay pins all called NO) becomes name@connectorId, so each row
    still says which physical pin it means."""
    out = {}
    for n in z.namelist():
        if not n.endswith(".fzp"):
            continue
        try:
            m = ET.fromstring(z.read(n))
        except ET.ParseError:
            continue
        names = {c.get("id"): c.get("name") or c.get("id") for c in m.iterfind("connectors/connector")}
        seen = [n for n in names.values()]
        twice = sorted({n for n in seen if seen.count(n) > 1})
        names = {c: f"{n}@{c}" if n in twice else n for c, n in names.items()}
        buses = [[b.get("connectorId") for b in bus.iterfind("nodeMember")] for bus in m.iterfind("buses/bus")]
        out[m.get("moduleId")] = (names, buses, twice)
    return out


# ---------------------------------------------------------------- --list: the electrical connections

def nets(fzz):
    """([[(title, pin, named)]] per net, {title: (module, named)}, [notes]). Nets join every connect in every view,
    the breadboard's strips and rails, the internal buses a .fzp declares, and schematic labels of the same name."""
    z, _, inst, notes = read(fzz)
    fzps = pin_names(z)
    up = {}

    def find(a):
        up.setdefault(a, a)
        while up[a] != a:
            up[a] = up[up[a]]
            a = up[a]
        return a

    def join(a, b):
        up[find(a)] = find(b)

    for mi, (_, i) in inst.items():
        for view in i.find("views"):
            for c in view.iterfind("connectors/connector"):
                find((mi, c.get("connectorId")))
                for k in c.iterfind("connects/connect"):
                    if k.get("modelIndex") in inst:
                        join((mi, c.get("connectorId")), (k.get("modelIndex"), k.get("connectorId")))
    # breadboard: holes 1A-1E share a strip, 1F-1J another; each rail row W/X/Y/Z runs the board's length
    strips = {}
    for mi, cid in list(up):
        m = HOLE.match(cid)
        if m and is_breadboard(inst[mi][1]):
            col, row = m.groups()
            key = (mi, row) if row in RAILS else (mi, col, row in "ABCDE")
            if key in strips:
                join((mi, cid), strips[key])
            strips[key] = (mi, cid)
    if any(len(k) == 2 for k in strips):
        notes.append("breadboard power rails are taken as one strip along the whole board; some breadboards split "
                     "them in the middle: if a rail net looks too big, check the board in Fritzing")
    for mi, (title, i) in inst.items():
        mref = i.get("moduleIdRef") or ""
        if mref in ("WireModuleID", "ViaModuleID", "GroundPlaneModuleID"):     # one piece of metal: all its ends meet
            ends = sorted({n for n in up if n[0] == mi})
            for a, b in zip(ends, ends[1:]):
                join(a, b)
        for bus in fzps.get(mref, ({}, []))[1]:
            for a, b in zip(bus, bus[1:]):
                join((mi, a), (mi, b))
        if any(s in mref for s in ("Stripboard", "Perfboard")):
            notes.append(f"{title} ({mref}): its copper strips are not read, so pins joined only by a strip show as "
                         "unconnected; add those connections to your table by hand")
    # schematic symbols: every ground joins every ground, net labels join by their text
    labels = {}
    for mi, (title, i) in inst.items():
        mref = i.get("moduleIdRef") or ""
        if is_symbol(mref):
            props = {p.get("name"): p.get("value") for p in i.iterfind("property")}
            key = props.get("label") or props.get("voltage") or ("0" if "Ground" in mref else title)
            for node in [n for n in up if n[0] == mi]:
                if key in labels:
                    join(node, labels[key])
                labels[key] = node

    groups = {}
    for node in up:
        groups.setdefault(find(node), []).append(node)
    parts, out = {}, []
    for members in groups.values():
        pins = {}
        for mi, cid in members:
            title, i = inst[mi]
            mref = i.get("moduleIdRef") or ""
            if is_conductor(i):
                continue
            names = fzps.get(mref, (None,))[0]
            parts[title] = (mref, names is not None)
            pin = names.get(cid, cid) if names else cid
            pins.setdefault(f"{title}.{pin}", (title, pin, bool(names and cid in names)))
        if len(pins) >= 2:
            out.append(sorted(pins.values()))
    out.sort()
    for title, (mref, named) in sorted(parts.items()):
        twice = fzps[mref][2] if named else []
        if twice:
            notes.append(f"{title}: its .fzp gives several pins the same name ({', '.join(twice)}); those pins are "
                         "printed as name@connectorId so each row is one physical pin; check which is which in Fritzing")
    return out, dict(sorted(parts.items())), notes


def list_main(fzz):
    found, parts, notes = nets(fzz)
    w = csv.writer(sys.stdout, lineterminator="\n")              # quotes pin names that hold a comma
    w.writerow(["from", "to", "net"])
    for k, net in enumerate(found, 1):
        for (a, pa, _), (b, pb, _) in zip(net, net[1:]):
            w.writerow([f"{a}.{pa}", f"{b}.{pb}", f"net{k}"])
    err = sys.stderr
    print(f"# {len(found)} nets, {sum(len(n) - 1 for n in found)} connections, {len(parts)} parts", file=err)
    print("# part,module,pin_names", file=err)
    for title, (mref, named) in parts.items():
        print(f"# {title},{mref},{'found' if named else 'unknown'}", file=err)
    unknown = sorted(t for t, (_, named) in parts.items() if not named)
    if unknown:
        notes.append(f"pin names unknown for {', '.join(unknown)}: their .fzp is a Fritzing core part, not inside the "
                     ".fzz, so their pins are connector ids like connector0; look each one up in Fritzing (hover the "
                     "pin) or in fritzing-parts core/*.fzp. Rename only when writing your own wiring table; the "
                     "breadboard conversion (fritzing SKETCH.fzz OUT_DIR) routes fine with connector ids")
    for n in notes:
        print(f"# note: {n}", file=err)
    if not found:
        print("# note: no connections found; the sketch has no wires or parts plugged into each other", file=err)
        return 1
    return 0


# ---------------------------------------------------------------- OUT_DIR: a breadboard project

def convert(fzz):
    """The project's files as {relative path: text or mesh}, and the notes (every guess made)."""
    z, root, inst, renamed = read(fzz)
    notes = renamed + [f"guess: breadboard is {SLAB} mm tall; every part is a {BOX_H} mm tall box",
             f"guess: a part box reaches {LEG_MARGIN} mm past its outer legs when the part has no picture in the .fzz"]
    title = {k: v[0] for k, v in inst.items()}

    def links(view):
        """connectorId -> [(other title, other connectorId)]"""
        res = {}
        for c in view.findall("connectors/connector"):
            res[c.get("connectorId")] = [(title.get(k.get("modelIndex"), "?"), k.get("connectorId"))
                                         for k in c.findall("connects/connect")]
        return res

    # ---- breadboard wires, as segments with two ends ----
    seg = {}
    for name, i in inst.values():
        bb = i.find("views/breadboardView")
        if i.get("moduleIdRef") != "WireModuleID" or bb is None or bb.get("layer") != "breadboardWire":
            continue
        g = bb.find("geometry")
        if not int(g.get("wireFlags", "0")) & 64:
            continue
        x, y = float(g.get("x")), float(g.get("y"))
        ends = [(x + float(g.get("x1")), y + float(g.get("y1"))), (x + float(g.get("x2")), y + float(g.get("y2")))]
        ex = bb.find("wireExtras")
        lk = links(bb)
        seg[name] = {"ends": ends, "colour": ex.get("color") if ex is not None else None,
                     "to": [lk.get(f"connector{k}", []) for k in (0, 1)]}
    # merge bendpoint chains: a wire end joined to another breadboard wire is a bend, not an end
    wires, seen = [], set()
    for name in seg:
        if name in seen:
            continue
        chain, stack = set(), [name]
        while stack:
            s = stack.pop()
            if s in chain:
                continue
            chain.add(s)
            stack += [o for k in (0, 1) for o, _ in seg[s]["to"][k] if o in seg]
        seen |= chain
        ends = [(seg[s]["ends"][k], [t for t in seg[s]["to"][k] if t[0] not in seg]) for s in sorted(chain) for k in (0, 1)
                if not any(o in seg for o, _ in seg[s]["to"][k])]
        if len(ends) != 2:
            notes.append(f"skipped wire chain {sorted(chain)}: {len(ends)} free ends")
            continue
        if math.dist(ends[0][0], ends[1][0]) < 2:                   # a zero-length stub Fritzing leaves on a leg
            continue
        wires.append({"id": min(chain, key=lambda s: int(re.sub(r"\D", "", s) or 0)), "ends": ends,
                      "colour": seg[name]["colour"], "drawn": drawn(seg, chain, ends[0][0])})
    if not wires:
        raise ValueError(f"{fzz}: no wires in the breadboard view; use --list to read its connections instead")

    # ---- breadboard holes: fit hole name -> position from the wire ends that sit in holes ----
    boards = {n for n, i in inst.values() if is_breadboard(i)}
    seen_holes = {}
    for w in wires:
        for at, to in w["ends"]:
            for o, c in to:
                if o in boards and HOLE.match(c):
                    seen_holes[(o, c)] = at

    def fit(board):
        xs = {"main": [], "rail": []}
        ys = {}
        for (o, c), (x, y) in seen_holes.items():
            if o != board:
                continue
            col, row = int(HOLE.match(c).group(1)), c[-1]
            xs["rail" if row in RAILS else "main"].append(x - 9 * col)
            ys.setdefault(row, []).append(y)
        off = {k: sum(v) / len(v) for k, v in xs.items() if v}
        for k, v in xs.items():
            if v and max(v) - min(v) > 0.5:
                notes.append(f"{board}: {k} hole columns don't sit on one 9 px grid (spread {max(v) - min(v):.2f} px)")
        ry = {r: sum(v) / len(v) for r, v in ys.items()}
        for grp in ("ABCDE", "FGHIJ"):
            known = [r for r in grp if r in ry]
            if known:
                for r in grp:
                    ry.setdefault(r, ry[known[0]] - 9 * (grp.index(r) - grp.index(known[0])))   # A..E climbs up
        for a, b in (("Z", "Y"), ("X", "W")):                                                   # Y is below Z, W below X
            if a in ry:
                ry.setdefault(b, ry[a] + 9)
            if b in ry:
                ry.setdefault(a, ry[b] - 9)
        return off, ry

    fits = {b: fit(b) for b in boards}

    def hole(board, c):
        off, ry = fits[board]
        m = HOLE.match(c)
        if not m:
            return None
        col, row = int(m.group(1)), m.group(2)
        kind = "rail" if row in RAILS else "main"
        if kind not in off or row not in ry:
            return None
        return off[kind] + 9 * col, ry[row]

    for (o, c), at in seen_holes.items():                          # self-check: the fit puts every seen hole back
        if math.dist(hole(o, c), at) > 1:
            notes.append(f"{o}.{c}: fitted hole is {math.dist(hole(o, c), at) * PX:.2f} mm from where a wire ends")

    # ---- parts: boxes ----
    svgs = {n: z.read(n) for n in z.namelist() if n.startswith("svg.breadboard.")}
    fzps = {n: z.read(n).decode("utf8", "replace") for n in z.namelist() if n.endswith(".fzp")}
    boxes = []
    for name, i in inst.values():
        bb = i.find("views/breadboardView")
        if bb is None or i.get("moduleIdRef") == "WireModuleID" or name in boards or any(s in (i.get("moduleIdRef") or "") for s in SKIP) \
                or bb.get("layer") in ("schematic", "pcb", None):
            continue
        g = bb.find("geometry")
        legs = [hole(o, c) for cs in links(bb).values() for o, c in cs if o in boards]
        if None in legs:
            notes.append(f"{name}: a leg sits in a hole row I could not place; leg ignored")
            legs = [p for p in legs if p is not None]
        mod = next((t for t in fzps.values() if f'moduleId="{i.get("moduleIdRef")}"' in t), None)
        svgname = None
        if mod:
            m = re.search(r'<breadboardView>\s*<layers image="breadboard/([^"]+)"', mod)
            svgname = next((s for s in svgs if m and s.endswith(m.group(1).replace("/", "_"))), None) if m else None
        if svgname:
            w, h = svg_size_px(svgs[svgname])
            pts = [place(g, p) for p in ((0, 0), (w, 0), (0, h), (w, h))]
            boxes.append((name, pts, 0.0, "outline from its own breadboard picture"))
        elif legs:
            boxes.append((name, legs, LEG_MARGIN / PX, "box over its legs (body size guessed)"))
        else:
            notes.append(f"{name} ({i.get('moduleIdRef')}): off the breadboard and no picture in the .fzz; not modelled, "
                         "so wires may be routed under it")

    # ---- pads ----
    pads, wl = {}, []
    unnamed = set()
    for w in wires:
        names = []
        for k, (at, to) in enumerate(w["ends"]):
            if not to:
                nm = f"free.{w['id']}_{k}"
                notes.append(f"{w['id']}: end {k} is not plugged into anything; pad '{nm}' put at the wire's end")
            else:
                o, c = to[0]
                nm = re.sub(r"^pin", "", c) if o in boards else f"{o}.{c}"      # holes: 'pin30J' -> '30J' (no part)
                if o in boards and len({b for b, _ in seen_holes}) > 1:
                    nm = f"{o}_{nm}"
                if o not in boards and re.fullmatch(r"connector\d+", c):
                    unnamed.add(o)
            if nm in pads and math.dist(pads[nm][0], at) > 1:
                notes.append(f"pad {nm}: two wire ends {math.dist(pads[nm][0], at) * PX:.1f} mm apart; kept the first")
            pads.setdefault(nm, (at, o if to else None))
            names.append(nm)
        wl.append({"from": names[0], "to": names[1], "colour": colour_name(w["colour"]),
                   "note": f"Fritzing {w['id']} colour {w['colour']}"})
    for o in sorted(unnamed):
        notes.append(f"{o}: pads are named by Fritzing connector id ({o}.connectorN), not the printed pin label; "
                     "--list shows the printed names when the .fzz carries the part's .fzp, otherwise they are unknown")

    def mm(p):
        return [round(p[0] * PX, 3), round(-p[1] * PX, 3)]                # Fritzing y points down

    # a box that would cover a wire's own pad would make the pad unreachable: drop it and say so
    keep = []
    for name, pts, grow, how in boxes:
        x0, x1 = min(p[0] for p in pts) - grow, max(p[0] for p in pts) + grow
        y0, y1 = min(p[1] for p in pts) - grow, max(p[1] for p in pts) + grow
        inside = [n for n, (at, _) in pads.items() if x0 < at[0] < x1 and y0 < at[1] < y1]
        if inside:
            notes.append(f"{name}: not modelled, its box would cover pads {inside}")
            continue
        keep.append((name, (x0, y0, x1, y1), how))

    # ---- files ----
    files = {}
    allx = [at[0] for at, _ in pads.values()] + [v for _, b, _ in keep for v in (b[0], b[2])]
    ally = [at[1] for at, _ in pads.values()] + [v for _, b, _ in keep for v in (b[1], b[3])]
    for b in boards:
        hs = [hole(b, c) for c in [f"pin{n}{r}" for n in (1, 30) for r in "AJWXYZ"]]
        allx += [h[0] for h in hs if h]
        ally += [h[1] for h in hs if h]
    m = 5 / PX
    lo, hi = mm((min(allx) - m, max(ally) + m)), mm((max(allx) + m, min(ally) - m))
    parts = [{"file": "parts/base.stl", "side": "base"}]
    files["parts/base.stl"] = trimesh.creation.box(bounds=[[lo[0], lo[1], -SLAB], [hi[0], hi[1], 0]])
    for name, (x0, y0, x1, y1), how in keep:
        a, b = mm((x0, y1)), mm((x1, y0))
        fn = f"parts/{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.stl"
        files[fn] = trimesh.creation.box(bounds=[[a[0], a[1], 0], [b[0], b[1], BOX_H]])
        parts.append({"file": fn, "side": "base"})
        notes.append(f"{name}: {how}")
    # the first pad anchors the grid: pick a main-row breadboard hole so every hole lands on the 1.27 mm grid
    order = sorted(pads, key=lambda n: not (pads[n][1] in boards and n[-1] not in "WXYZ"))
    pj = {n: {"at": mm(pads[n][0]) + [0.0]} for n in order}
    files["project.json"] = json.dumps({"mode": "breadboard", "grid_mm": 1.27, "wire_diameter_mm": 0.8, "parts": parts,
                                        "pads": pj, "netlist": "wiring.csv"}, indent=1)
    buf = io.StringIO()
    cw = csv.writer(buf, lineterminator="\n")
    cw.writerow(["from", "to", "colour", "note"])
    cw.writerows([w["from"], w["to"], w["colour"], w["note"]] for w in wl)
    files["wiring.csv"] = buf.getvalue()
    # the author's own layout, the human baseline in the benchmark; ids match the W1.. the CSV rows get
    human = [{"id": f"W{k + 1}", "from": l["from"], "to": l["to"], "path": [mm(q) + [0.0] for q in w["drawn"]]}
             for k, (w, l) in enumerate(zip(wires, wl))]
    files["human.json"] = json.dumps({"note": "Wire paths as the author drew them in Fritzing's breadboard view.",
                                      "wires": human}, indent=1)
    files["convert_notes.txt"] = "\n".join(notes) + "\n"
    summary = f"{len(parts)} parts, {len(pj)} pads, {len(wl)} wires"
    return files, notes, summary


def write(files, out):
    for rel, data in files.items():
        path = os.path.join(out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, str):
            with open(path, "w") as f:
                f.write(data)
        else:
            data.export(path)


def main(argv):
    ap = argparse.ArgumentParser(prog="python -m wire_anything fritzing", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sketch", help="the Fritzing sketch, .fzz")
    ap.add_argument("out", nargs="?", help="folder for the breadboard project")
    ap.add_argument("--list", action="store_true", help="print the electrical connections instead")
    ap.add_argument("--force", action="store_true", help="overwrite files already in OUT_DIR")
    try:
        a = ap.parse_args(argv[1:])
    except SystemExit as e:
        return e.code
    if a.list == bool(a.out):
        print("error: give either OUT_DIR or --list (see --help)", file=sys.stderr)
        return 2
    try:
        if a.list:
            return list_main(a.sketch)
        files, notes, summary = convert(a.sketch)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    clash = [r for r in files if os.path.exists(os.path.join(a.out, r))]
    if clash and not a.force:
        print(f"error: {a.out} already has {', '.join(clash[:5])}{' ...' if len(clash) > 5 else ''}; "
              "nothing written. Pick an empty folder or add --force to overwrite", file=sys.stderr)
        return 2
    write(files, a.out)
    print(f"{summary} -> {os.path.join(a.out, 'project.json')}, wiring.csv, parts/")
    print(f"notes: {len(notes)} (guesses and skipped items), one per line in {os.path.join(a.out, 'convert_notes.txt')}")
    project = shlex.quote(os.path.join(a.out, "project.json"))      # a folder with a space still pastes as one path
    print(f"next: wire-anything check {project}, then wire-anything {project} {shlex.quote(os.path.join(a.out, 'out'))}")
    return 0
