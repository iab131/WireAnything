"""Random test cases, so the router is judged on many layouts and not tuned to one model.

make(kind, seed, folder) writes folder/project.json and its STL parts. The same seed always gives the same case.
  breadboard: a board, 2-4 chips (DIP: pin rows along both long sides) and 1-2 modules (one header row), power rails
              along the top and bottom edges; wires between pins of different parts and to the rails.
  enclosure:  a base plate, 3-6 parts of different heights with pin rows on their edges (wires leave straight out),
              posts standing up, and a lid over everything; wires between pins of different parts.
  breadboard-xl, enclosure-xl: the size of real builds, 50-150 wires. One or two dev boards with two dense pin rows
              (like an ESP32 DevKit: 2 x 15-20 pins, 2.54 mm apart) are the hub; most wires run from a dev board pin
              to a module, chip or (on a breadboard) a power rail, the rest between modules.
"""
import json
import os
import random

import trimesh

PITCH = 2.54
COLOURS = ["blue", "green", "yellow", "orange", "purple", "white", "brown", "grey"]


def box(lo, hi):
    return trimesh.creation.box(bounds=[lo, hi])


def free(rects, r, gap):
    x0, y0, x1, y1 = r
    return all(x1 + gap <= a or b + gap <= x0 or y1 + gap <= c or d + gap <= y0 for a, c, b, d in rects)


def breadboard(rng):
    cols, rows = rng.randint(28, 40), rng.randint(16, 22)
    W, H, top = cols * PITCH, rows * PITCH, 8.0
    parts = [("board", box((0, 0, 0), (W, H, top)), "base")]
    pads, rects, groups = {}, [], []
    for n in range(rng.randint(2, 4)):                          # DIP chips: pins one pitch outside each long side
        k = rng.choice([4, 7, 8])
        for _ in range(60):
            c, r = rng.randint(3, cols - k - 3), rng.randint(5, rows - 9)
            rect = ((c - 0.5) * PITCH, (r + 0.5) * PITCH, (c + k - 0.5) * PITCH, (r + 3.5) * PITCH)
            if free(rects, rect, 2 * PITCH):
                break
        else:
            continue
        rects.append(rect)
        parts.append((f"chip{n}", box((rect[0], rect[1], top), (rect[2], rect[3], top + 4)), "base"))
        pins = []
        for i in range(k):
            for side, rr in (("a", r), ("b", r + 4)):
                name = f"chip{n}.{side}{i}"
                pads[name] = {"at": [(c + i) * PITCH, rr * PITCH, top]}
                pins.append(name)
        groups.append(pins)
    for n in range(rng.randint(1, 2)):                          # modules: one header row, the body on the other side
        k = rng.randint(4, 8)
        for _ in range(60):
            c, r = rng.randint(3, cols - k - 3), rng.randint(5, rows - 8)
            rect = ((c - 0.5) * PITCH, (r + 0.5) * PITCH, (c + k - 0.5) * PITCH, (r + 4.5) * PITCH)
            if free(rects, rect, 2 * PITCH):
                break
        else:
            continue
        rects.append(rect)
        parts.append((f"mod{n}", box((rect[0], rect[1], top), (rect[2], rect[3], top + 6)), "base"))
        pins = []
        for i in range(k):
            name = f"mod{n}.p{i}"
            pads[name] = {"at": [(c + i) * PITCH, r * PITCH, top]}
            pins.append(name)
        groups.append(pins)
    rails = {"rail.vcc": [], "rail.gnd": []}
    for i in range(2, cols - 2, 3):
        for name, rr in (("rail.vcc", rows - 2), ("rail.gnd", 1)):
            pads[f"{name}{i}"] = {"at": [i * PITCH, rr * PITCH, top]}
            rails[name].append(f"{name}{i}")
    wires = []
    used = set()
    for pins in groups:                                         # every part gets power and ground
        for rail, colour in (("rail.vcc", "red"), ("rail.gnd", "black")):
            pin = rng.choice([q for q in pins if q not in used])
            near = min(rails[rail], key=lambda q: abs(pads[q]["at"][0] - pads[pin]["at"][0]) + abs(pads[q]["at"][1] - pads[pin]["at"][1]))
            rails[rail].remove(near)
            used |= {pin, near}
            wires.append({"from": pin, "to": near, "colour": colour})
    for _ in range(rng.randint(6, 14)):                        # signals between different parts
        a, b = rng.sample(range(len(groups)), 2)
        pa = [q for q in groups[a] if q not in used]
        pb = [q for q in groups[b] if q not in used]
        if not pa or not pb:
            continue
        x, y = rng.choice(pa), rng.choice(pb)
        used |= {x, y}
        wires.append({"from": x, "to": y, "colour": rng.choice(COLOURS)})
    for k, w in enumerate(wires):
        w["id"] = f"W{k + 1}"
    return {"mode": "breadboard", "grid_mm": 1.27, "wire_diameter_mm": 1.0}, parts, pads, wires


def enclosure(rng):
    W, H = rng.uniform(60, 90), rng.uniform(45, 65)
    plate, lid_h = 2.0, rng.uniform(7, 10)
    parts = [("base", box((0, 0, 0), (W, H, plate)), "base")]
    pads, rects, groups = {}, [], []
    for n in range(rng.randint(3, 6)):
        w, h, t = rng.uniform(10, 24), rng.uniform(8, 18), rng.uniform(1.0, 4.0)
        for _ in range(80):
            x, y = rng.uniform(4, W - w - 4), rng.uniform(4, H - h - 4)
            if free(rects, (x, y, x + w, y + h), 4):
                break
        else:
            continue
        rects.append((x, y, x + w, y + h))
        parts.append((f"part{n}", box((x, y, plate), (x + w, y + h, plate + t)), "base"))
        side = rng.choice(["n", "s", "e", "w"])                # one edge carries the pins, wires leave straight out
        k = rng.randint(3, 8)
        pins = []
        for i in range(k):
            f = (i + 1) / (k + 1)
            if side in "ns":
                at, ex = [x + f * w, y + h - 0.8 if side == "n" else y + 0.8], [0, 1 if side == "n" else -1]
            else:
                at, ex = [x + w - 0.8 if side == "e" else x + 0.8, y + f * h], [1 if side == "e" else -1, 0]
            name = f"part{n}.{i}"
            pads[name] = {"at": at + [plate + t + 0.3], "exit": ex}
            pins.append(name)
        groups.append(pins)
    for n in range(rng.randint(2, 4)):                          # posts from the base to the lid: in the way
        for _ in range(80):
            x, y = rng.uniform(3, W - 6), rng.uniform(3, H - 6)
            if free(rects, (x, y, x + 3, y + 3), 3):
                break
        else:
            continue
        rects.append((x, y, x + 3, y + 3))
        parts.append((f"post{n}", box((x, y, plate), (x + 3, y + 3, lid_h)), "base"))
    lid = trimesh.boolean.difference([box((-2, -2, plate), (W + 2, H + 2, lid_h + 2)), box((0, 0, plate - 0.1), (W, H, lid_h))])
    parts.append(("lid", lid, "lid"))
    wires, used = [], set()
    for _ in range(rng.randint(8, 18)):
        if len(groups) < 2:
            break
        a, b = rng.sample(range(len(groups)), 2)
        pa = [q for q in groups[a] if q not in used]
        pb = [q for q in groups[b] if q not in used]
        if not pa or not pb:
            continue
        x, y = rng.choice(pa), rng.choice(pb)
        used |= {x, y}
        wires.append({"from": x, "to": y, "colour": rng.choice(["red", "black"] + COLOURS)})
    for k, w in enumerate(wires):
        w["id"] = f"W{k + 1}"
    return {"mode": "enclosure", "grid_mm": 0.5, "wire_diameter_mm": 0.5}, parts, pads, wires


def spot(rng, rects, w, h, W, H, margin, gap, tries=200):
    """A free rectangle of size w x h inside W x H, or None."""
    for _ in range(tries):
        x, y = rng.uniform(margin, W - w - margin), rng.uniform(margin, H - h - margin)
        if free(rects, (x, y, x + w, y + h), gap):
            rects.append((x, y, x + w, y + h))
            return x, y
    return None


def hub_wires(rng, hubs, others, target, rails=None, pos=None):
    """About `target` wires, each pin used once: 70% from a hub pin to another part (or a rail), the rest between two
    other parts. hubs/others: lists of pin-name lists; rails: {rail: [(pin, (x, y))]}, with pos: {pin: (x, y)}."""
    free_pins = [list(g) for g in hubs + others]
    for g in free_pins:
        rng.shuffle(g)
    nh = len(hubs)
    wires = []
    for _ in range(target * 3):
        if len(wires) >= target:
            break
        if rng.random() < 0.7:
            a = rng.randrange(nh)
            if rails and rng.random() < 0.25:                  # power or ground straight to a rail
                if not free_pins[a]:
                    continue
                rail = rng.choice(sorted(rails))
                x = free_pins[a].pop()
                y = min(rails[rail], key=lambda q: abs(q[1][0] - pos[x][0]))
                rails[rail].remove(y)
                wires.append({"from": x, "to": y[0], "colour": "red" if "vcc" in rail else "black"})
                continue
            b = rng.randrange(len(free_pins))
        else:
            if len(free_pins) - nh < 2:
                continue
            a, b = rng.sample(range(nh, len(free_pins)), 2)
        if a == b or not free_pins[a] or not free_pins[b]:
            continue
        wires.append({"from": free_pins[a].pop(), "to": free_pins[b].pop(), "colour": rng.choice(COLOURS)})
    for k, w in enumerate(wires):
        w["id"] = f"W{k + 1}"
    return wires


def devkit_pins(name, x, y, k, gap_rows, pitch=PITCH):
    """Two rows of k pins along x, gap_rows pitches apart, starting at (x, y)."""
    a = [(f"{name}.L{i}", (x + i * pitch, y)) for i in range(k)]
    b = [(f"{name}.R{i}", (x + i * pitch, y + gap_rows * pitch)) for i in range(k)]
    return a + b


def breadboard_xl(rng):
    target = rng.randint(50, 150)
    cols, rows = int(40 + target / 3), int(26 + target / 8)   # more wires, a bigger board
    W, H, top = cols * PITCH, rows * PITCH, 8.0
    parts = [("board", box((0, 0, 0), (W, H, top)), "base")]
    pads, rects, hubs, others, pos = {}, [(0, 0, W, 3 * PITCH), (0, H - 3 * PITCH, W, H)], [], [], {}

    def add(name, pins, body):
        for pin, (px, py) in pins:
            pads[pin] = {"at": [px, py, top]}
            pos[pin] = (px, py)
        parts.append((name, box((body[0], body[1], top), (body[2], body[3], top + body[4])), "base"))

    for n in range(1 if target < 90 else 2):                   # dev boards: pins on whole holes, body between rows
        k, g = rng.randint(15, 20), rng.choice([9, 10])
        at = spot(rng, rects, (k + 1) * PITCH, (g + 1) * PITCH, W, H, 3 * PITCH, 3 * PITCH)
        if at is None:
            continue
        c, r = round(at[0] / PITCH) + 1, round(at[1] / PITCH) + 1
        pins = devkit_pins(f"dev{n}", c * PITCH, r * PITCH, k, g)
        add(f"dev{n}", pins, ((c - 0.5) * PITCH, (r + 0.5) * PITCH, (c + k - 0.5) * PITCH, (r + g - 0.5) * PITCH, 6))
        hubs.append([p for p, _ in pins])
    need = 2 * target
    for n in range(40):                                        # modules and chips until there are enough pins
        if sum(map(len, hubs + others)) > need:
            break
        if rng.random() < 0.6:                                 # module: one header row, the body behind it
            k = rng.randint(4, 12)
            at = spot(rng, rects, (k + 1) * PITCH, 5 * PITCH, W, H, 3 * PITCH, 2 * PITCH)
            if at is None:
                continue
            c, r = round(at[0] / PITCH) + 1, round(at[1] / PITCH) + 1
            pins = [(f"mod{n}.p{i}", ((c + i) * PITCH, r * PITCH)) for i in range(k)]
            add(f"mod{n}", pins, ((c - 0.5) * PITCH, (r + 0.5) * PITCH, (c + k - 0.5) * PITCH, (r + 4.5) * PITCH, 6))
        else:                                                  # DIP chip
            k = rng.choice([4, 7, 8, 10, 14])
            at = spot(rng, rects, (k + 1) * PITCH, 6 * PITCH, W, H, 3 * PITCH, 2 * PITCH)
            if at is None:
                continue
            c, r = round(at[0] / PITCH) + 1, round(at[1] / PITCH) + 1
            pins = devkit_pins(f"chip{n}", c * PITCH, r * PITCH, k, 4)
            add(f"chip{n}", pins, ((c - 0.5) * PITCH, (r + 0.5) * PITCH, (c + k - 0.5) * PITCH, (r + 3.5) * PITCH, 4))
        others.append([p for p, _ in pins])
    rails = {}
    for name, rr in (("rail.vcc", rows - 1), ("rail.gnd", rows - 2), ("rail.vcc_", 1), ("rail.gnd_", 2)):
        rails[name] = []
        for i in range(2, cols - 2):
            pads[f"{name}{i}"] = {"at": [i * PITCH, rr * PITCH, top]}
            rails[name].append((f"{name}{i}", (i * PITCH, rr * PITCH)))
    wires = hub_wires(rng, hubs, others, target, rails, pos)
    return {"mode": "breadboard", "grid_mm": 1.27, "wire_diameter_mm": 1.0}, parts, pads, wires


def enclosure_xl(rng):
    target = rng.randint(50, 150)
    W, H = rng.uniform(100, 130) + target / 3, rng.uniform(70, 90) + target / 5
    plate, lid_h = 2.0, rng.uniform(9, 14)
    parts = [("base", box((0, 0, 0), (W, H, plate)), "base")]
    pads, rects, hubs, others = {}, [], [], []
    for n in range(1 if target < 90 else 2):                   # dev boards: two dense rows on the long edges
        k = rng.randint(15, 20)
        w, h, t = (k + 1) * PITCH, rng.choice([25.4, 28.0]), rng.uniform(1.6, 4.0)
        at = spot(rng, rects, w, h, W, H, 8, 8)
        if at is None:
            continue
        x, y = at
        pins = []
        for i in range(k):
            for side, py, ey in (("L", y + 0.8, -1), ("R", y + h - 0.8, 1)):
                name = f"dev{n}.{side}{i}"
                pads[name] = {"at": [x + (i + 1) * PITCH, py, plate + t + 0.3], "exit": [0, ey]}
                pins.append(name)
        parts.append((f"dev{n}", box((x, y, plate), (x + w, y + h, plate + t)), "base"))
        hubs.append(pins)
    need = 2 * target
    for n in range(40):
        if sum(map(len, hubs + others)) > need:
            break
        k = rng.randint(3, 12)
        side = rng.choice(["n", "s", "e", "w"])
        along, across, t = (k + 1) * PITCH, rng.uniform(8, 20), rng.uniform(1.0, 6.0)
        w, h = (along, across) if side in "ns" else (across, along)
        at = spot(rng, rects, w, h, W, H, 4, 5)
        if at is None:
            continue
        x, y = at
        pins = []
        for i in range(k):
            f = (i + 1) * PITCH
            if side in "ns":
                xy, ex = [x + f, y + h - 0.8 if side == "n" else y + 0.8], [0, 1 if side == "n" else -1]
            else:
                xy, ex = [x + w - 0.8 if side == "e" else x + 0.8, y + f], [1 if side == "e" else -1, 0]
            name = f"part{n}.{i}"
            pads[name] = {"at": xy + [plate + t + 0.3], "exit": ex}
            pins.append(name)
        parts.append((f"part{n}", box((x, y, plate), (x + w, y + h, plate + t)), "base"))
        others.append(pins)
    for n in range(rng.randint(3, 6)):                         # posts from the base to the lid
        at = spot(rng, rects, 3, 3, W, H, 3, 3)
        if at is not None:
            parts.append((f"post{n}", box((at[0], at[1], plate), (at[0] + 3, at[1] + 3, lid_h)), "base"))
    lid = trimesh.boolean.difference([box((-2, -2, plate), (W + 2, H + 2, lid_h + 2)), box((0, 0, plate - 0.1), (W, H, lid_h))])
    parts.append(("lid", lid, "lid"))
    wires = hub_wires(rng, hubs, others, target)
    return {"mode": "enclosure", "grid_mm": 0.5, "wire_diameter_mm": 0.5}, parts, pads, wires


# ---- 3D kinds: what a floor-and-ceiling router can't do (levels, holes, openings, mixed sizes) ----
def cup(W, H, z0, z1):
    """A lid: a box over W x H from z0 to z1 + 2, hollow from z0 to z1."""
    return trimesh.boolean.difference([box((-2, -2, z0), (W + 2, H + 2, z1 + 2)), box((0, 0, z0 - 0.1), (W, H, z1))])


def pin_row(pads, part, x0, y, z, k, exit, r=0.25):
    """k pins along x from x0, 2.54 mm apart, wires leaving toward `exit`; their centre sits on the surface at z."""
    names = []
    for i in range(k):
        name = f"{part}.{i + 1}"
        pads[name] = {"at": [round(x0 + i * PITCH, 3), y, round(z + r + 0.05, 3)], "exit": exit}
        names.append(name)
    return names


def pair_up(rng, a, b, n, colours=COLOURS):
    """n wires, each from a pin in a to a pin in b, every pin used once."""
    a, b = rng.sample(a, min(n, len(a))), rng.sample(b, min(n, len(b)))
    return [{"from": x, "to": y, "colour": rng.choice(colours)} for x, y in zip(a, b)]


def numbered(wires):
    for k, w in enumerate(wires):
        w["id"] = f"W{k + 1}"
    return wires


def stacked(rng):
    """A lower board on the base and an upper board on four standoffs above it, half over it: wires join the two,
    so they must run under the upper board and climb past its edge onto it."""
    W, H, plate, top = 90.0, 60.0, 2.0, rng.uniform(26, 30)
    lift = rng.uniform(9, 12)                                  # the upper board's underside
    lo = (12.0, 12.0, 52.0, 40.0)
    up = (lo[0] + rng.uniform(14, 22), 16.0, lo[0] + rng.uniform(14, 22) + 44, 46.0)
    parts = [("base", box((0, 0, 0), (W, H, plate)), "base"), ("lid", cup(W, H, plate, top), "lid"),
             ("lower", box((lo[0], lo[1], plate), (lo[2], lo[3], plate + 1.6)), "base"),
             ("upper", box((up[0], up[1], plate + lift), (up[2], up[3], plate + lift + 1.6)), "base")]
    for k, (x, y) in enumerate([(up[0] + 1, up[1] + 1), (up[2] - 4, up[1] + 1), (up[0] + 1, up[3] - 4), (up[2] - 4, up[3] - 4)]):
        parts.append((f"post{k}", box((x, y, plate), (x + 3, y + 3, plate + lift)), "base"))
    pads = {}
    a = pin_row(pads, "L", lo[0] + 3, lo[3] - 1.5, plate + 1.6, 14, [0, 1]) + pin_row(pads, "L", lo[0] + 3, lo[1] + 1.5, plate + 1.6, 1, [0, -1])
    a += pin_row(pads, "LB", lo[0] + 3, lo[1] + 1.5, plate + 1.6, 14, [0, -1])[1:]
    b = pin_row(pads, "U", up[0] + 6, up[3] - 1.5, plate + lift + 1.6, 14, [0, 1]) + pin_row(pads, "UB", up[0] + 6, up[1] + 1.5, plate + lift + 1.6, 14, [0, -1])
    return ({"mode": "enclosure", "grid_mm": 0.5, "wire_diameter_mm": 0.5}, parts, pads, numbered(pair_up(rng, a, b, rng.randint(10, 18))))


def divider(rng):
    """A shelf across the whole box with one hole: a board below it, a board on it, wires through the hole."""
    W, H, plate, top = 80.0, 60.0, 2.0, 30.0
    shelf, hole = rng.uniform(11, 14), rng.uniform(7, 10)
    hx, hy = rng.uniform(25, 45), rng.uniform(20, 32)
    shelf_mesh = trimesh.boolean.difference([box((0, 0, shelf), (W, H, shelf + 2)), box((hx, hy, shelf - 1), (hx + hole, hy + hole, shelf + 3))])
    parts = [("base", box((0, 0, 0), (W, H, plate)), "base"), ("lid", cup(W, H, plate, top), "lid"), ("shelf", shelf_mesh, "base"),
             ("below", box((10, 8, plate), (40, 20, plate + 1.6)), "base"), ("above", box((42, 38, shelf + 2), (72, 50, shelf + 3.6)), "base")]
    pads = {}
    a = pin_row(pads, "B", 12, 18.5, plate + 1.6, 10, [0, 1])
    b = pin_row(pads, "A", 44, 39.5, shelf + 3.6, 10, [0, -1])
    return ({"mode": "enclosure", "grid_mm": 0.5, "wire_diameter_mm": 0.5}, parts, pads, numbered(pair_up(rng, a, b, rng.randint(6, 10))))


def harness(rng):
    """A wall across the box with one small window: every wire between the two halves goes through it."""
    W, H, plate, top = 100.0, 60.0, 2.0, 24.0
    win_w, win_h = rng.uniform(7, 10), rng.uniform(4, 6)
    wy = rng.uniform(15, H - 15 - win_w)
    wall = trimesh.boolean.difference([box((48, 0, plate), (52, H, top)), box((47, wy, plate - 0.1), (53, wy + win_w, plate + win_h))])
    parts = [("base", box((0, 0, 0), (W, H, plate)), "base"), ("lid", cup(W, H, plate, top), "lid"), ("wall", wall, "base"),
             ("left", box((8, 10, plate), (30, 50, plate + 1.6)), "base"), ("right", box((70, 10, plate), (92, 50, plate + 1.6)), "base")]
    pads = {}
    a, b = [], []
    for k in range(14):
        y = 12 + k * 2.54
        pads[f"L.{k + 1}"] = {"at": [28.5, round(y, 3), plate + 1.6 + 0.3], "exit": [1, 0]}
        pads[f"R.{k + 1}"] = {"at": [71.5, round(y, 3), plate + 1.6 + 0.3], "exit": [-1, 0]}
        a.append(f"L.{k + 1}")
        b.append(f"R.{k + 1}")
    return ({"mode": "enclosure", "grid_mm": 0.5, "wire_diameter_mm": 0.5}, parts, pads, numbered(pair_up(rng, a, b, rng.randint(10, 14))))


def mixed(rng):
    """Thick power wires and thin signal wires under a low lid: room and piles must add real thicknesses."""
    W, H, plate = 80.0, 50.0, 2.0
    top = plate + rng.uniform(5.5, 7)
    parts = [("base", box((0, 0, 0), (W, H, plate)), "base"), ("lid", cup(W, H, plate, top), "lid"),
             ("mcu", box((8, 12, plate), (30, 38, plate + 1.6)), "base"), ("drv", box((52, 12, plate), (72, 38, plate + 1.6)), "base")]
    pads = {}
    a = pin_row(pads, "M", 10, 36.5, plate + 1.6, 8, [0, 1]) + pin_row(pads, "MB", 10, 13.5, plate + 1.6, 8, [0, -1])
    b = pin_row(pads, "D", 54, 36.5, plate + 1.6, 8, [0, 1]) + pin_row(pads, "DB", 54, 13.5, plate + 1.6, 8, [0, -1])
    wires = pair_up(rng, a, b, rng.randint(10, 14))
    for w in wires[:rng.randint(3, 5)]:                        # the power wires: thick
        w.update({"awg": rng.choice([18, 20]), "colour": rng.choice(["red", "black"])})
    return ({"mode": "enclosure", "grid_mm": 0.5, "wire_diameter_mm": 0.5}, parts, pads, numbered(wires))


KINDS = {"breadboard": breadboard, "enclosure": enclosure, "breadboard-xl": breadboard_xl, "enclosure-xl": enclosure_xl,
         "stacked": stacked, "divider": divider, "harness": harness, "mixed": mixed}


def make(kind, seed, folder):
    rng = random.Random(f"{kind}-{seed}")
    head, parts, pads, wires = KINDS[kind](rng)
    os.makedirs(folder, exist_ok=True)
    files = []
    for name, mesh, side in parts:
        mesh.export(os.path.join(folder, f"{name}.stl"))
        files.append({"file": f"{name}.stl", "side": side})
    project = {**head, "base_normal": [0, 0, 1], "parts": files, "pads": pads, "wires": wires}
    with open(os.path.join(folder, "project.json"), "w") as f:
        json.dump(project, f, indent=1)
    return os.path.join(folder, "project.json")
