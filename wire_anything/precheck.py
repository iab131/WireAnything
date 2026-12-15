"""python -m wire_anything check project.json: everything that can be found wrong without routing, all at once.

Prints one ERROR or WARN line per problem, each saying what it does to routing and what to do, then a count line.
Checks: every wire end names a pin (all unknown pins at once, with close matches; labels that fit several pins),
part files that are missing, unreadable or in metres, parts that aren't watertight, pads with no part below them,
inside a part or far above it, lid parts that don't sit over the base, and wires given twice or from a pin to itself.
Exit code: 0 no ERROR, 1 at least one ERROR, 2 bad usage."""
import difflib
import json
import os
import sys
import tempfile

import numpy as np

from . import netlist
from .model import part_mesh

FAR_ABOVE_MM = 3.0      # a pad this far over the surface below it hangs in the air: probably a wrong height
GROUP = 3               # more pads than this with one kind of WARN: one line for them all


def main(argv):
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0 if len(argv) == 2 else 2
    lines = check_project(argv[1])
    errors = sum(line.startswith("ERROR") for line in lines)
    for line in lines:
        print(line)
    print(f"check: {errors} ERROR, {sum(line.startswith('WARN') for line in lines)} WARN" + ("" if errors else "; ready to route"))
    return 1 if errors else 0


def check_project(path):
    """Every ERROR and WARN line for a project file, without routing it."""
    from . import load_project, setup, size, space
    try:
        with open(path) as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        return [f"ERROR project: can't read {path}: {e}"]
    here = os.path.dirname(os.path.abspath(path))
    try:
        p = load_without_wires(path, raw, load_project)
    except (OSError, ValueError) as e:
        return [f"ERROR project: {e}"]
    out = []
    wires, out_w = resolve_wires(raw, here, p["pads"])
    out += out_w
    out += check_parts(p)
    for w in wires:
        try:
            size(w)
        except ValueError as e:
            out.append(f"ERROR {str(e).lstrip(': ')}")
    if any(line.startswith("ERROR part") for line in out):
        return out + ["WARN geometry: pad and lid checks skipped until every part loads"]
    # the router's grid and its rules, without routing, which can't start when a misplaced lid leaves nowhere open
    try:
        sp, router = setup({**p, "wires": wires}, log=lambda *_: None)
        joint = router.joint
    except ValueError:                                      # nowhere open, so the router can't start: the grid alone
        try:
            sp, joint = space({**p, "wires": wires}), 0.0
        except ValueError as e:
            return out + [f"ERROR project: {e}"]
    out += check_pads(p, sp, wires, joint)
    out += check_lids(p, sp)
    return out


def load_without_wires(path, raw, load_project):
    """The project's parts and pads as the router loads them (boards placed), with its wires left out, so one bad
    pin name doesn't stop every other check. A copy goes beside project.json so its relative paths still work."""
    here = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(suffix=".json", prefix=".check-", dir=here)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({k: v for k, v in raw.items() if k != "wires"}, f)
        return load_project(tmp, netlist_file=False)
    finally:
        os.remove(tmp)


def resolve_wires(raw, here, pads):
    """The project's wires with ends turned into pad names (those that resolve), and an ERROR or WARN line for every
    end that names no pin or several, every pin pair wired twice and every wire from a pin to itself."""
    out, wires = [], [dict(w) for w in raw.get("wires", [])]
    labelled = by_label(raw, pads)
    names = {a: n[0] for a, n in labelled.items() if len(n) == 1}   # the same aliases load_project makes
    src = raw.get("netlist")
    if src:
        f = os.path.join(here, src)
        try:
            if f.lower().endswith(".csv"):
                wires += [{**w, "id": w.get("id", f"W{k + 1}")} for k, w in enumerate(netlist.read_csv(f))]
            else:
                found, skipped = netlist.nets_to_wires(netlist.read_kicad(f), {**pads, **{a: pads[n] for a, n in names.items()}})
                wires += found
                out += [f"WARN netlist: {net}: {pin} has no pad (that part isn't placed), so no wire goes to it"
                        for net, pin in skipped]
        except (OSError, ValueError) as e:
            return [], [f"ERROR netlist: can't read {f}: {e}"]
    known = sorted(set(pads) | set(names))
    good, seen, ids = [], {}, set()
    for k, w in enumerate(wires):
        wid = w.get("id", f"#{k + 1}")
        if "id" not in w:                                   # CSV rows got theirs above, as load_project gives them
            out.append(f"ERROR wire {wid} ({w.get('from')} -> {w.get('to')}): needs an \"id\" (like \"W{k + 1}\"); "
                       "the router won't load a wire without one")
        if wid in ids:
            out.append(f"ERROR wire {wid}: two wires have this id; give each its own")
        ids.add(wid)
        if "from" not in w or "to" not in w:
            out.append(f"ERROR wire {wid}: needs both 'from' and 'to'")
            continue
        ends = []
        for end in ("from", "to"):
            name = w[end]
            if name in pads or name in names:
                ends.append(names.get(name, name))
            elif len(labelled.get(name, [])) > 1:
                fits = labelled[name]
                out.append(f"ERROR wire {wid} {end} {name}: {len(fits)} pins have this label ("
                           f"{', '.join(sorted(fits, key=natural))}); name one by its number")
            else:
                close = close_pins(name, known)
                out.append(f"ERROR wire {wid} {end} {name}: no such pin" +
                           (f"; close: {', '.join(close)}" if close else "; list them with: python -m wire_anything pins project.json"))
        if len(ends) < 2:
            continue
        if ends[0] == ends[1]:
            out.append(f"ERROR wire {wid}: both ends are {ends[0]}; a wire needs two different pins")
            continue
        pair = frozenset(ends)
        if pair in seen:
            out.append(f"WARN wire {wid}: {ends[0]} -> {ends[1]} is wired already by {seen[pair]}; "
                       "the router lays both side by side: drop one unless you want two wires")
        seen.setdefault(pair, wid)
        good.append({**w, "id": wid, "from": ends[0], "to": ends[1]})
    return good, out


def close_pins(name, known):
    """Up to 3 pin names like `name`: the same name in another case first, then difflib's, which ignores case here."""
    lower = {}
    for n in known:
        lower.setdefault(n.lower(), []).append(n)
    found = [n for n in lower.get(name.lower(), [])]
    found += [n for low in difflib.get_close_matches(name.lower(), list(lower), n=3, cutoff=0.6) for n in lower[low]]
    return list(dict.fromkeys(found))[:3]


def by_label(raw, pads):
    """REF.label -> the pins of placed boards with that printed label (a project's own pads are only reachable by
    name, as in load_project)."""
    found = {}
    for name, pad in pads.items():
        if pad.get("label") and name not in raw.get("pads", {}):
            found.setdefault(f"{name.split('.')[0]}.{pad['label']}", []).append(name)
    return found


def natural(name):
    tail = name.rsplit(".", 1)[-1]
    return (0, int(tail), name) if tail.isdigit() else (1, 0, name)


def check_parts(p):
    """Each part file read: missing, unreadable, in metres, not watertight. Each mesh read is kept on its part, so the
    file is read once."""
    out = []
    for part in p["parts"]:
        if "file" not in part:
            continue                                        # a box or a placed board: made here, always fine
        name, f = part["name"], part["file"]
        if not os.path.exists(f):
            out.append(f"ERROR part {name}: no file at {f}")
            continue
        try:
            m = part_mesh(part)                             # as the router reads it (with any scale or move)
        except Exception as e:                              # trimesh raises many kinds on a bad file
            out.append(f"ERROR part {name}: can't read {f}: {e}")
            continue
        part["mesh"] = m
        out += check_mesh(part, m)
    return out


def check_mesh(part, m):
    """A read part file: in metres, not watertight."""
    out, name = [], part["name"]
    ext = float(max(m.extents))
    if ext < 2:
        out.append(f"ERROR part {name}: largest size is {ext:.3g} mm, so the file is probably in metres; "
                   f"every wire would be 1000 times too small: add \"scale\": 1000 to this part")
    if not m.is_watertight:
        out.append(f"WARN part {name}: not watertight (a closed solid), so the router counts it as solid from "
                   + ("far below up to its top surface" if part.get("side", "base") == "base" else "its lowest surface up")
                   + " at every spot it covers: no wire passes under, inside or past it there. If wires must, "
                     "repair the mesh, split it, or replace it with box parts of its real size")
    return out


def check_loaded(p, sp, router, meshes):
    """The checks that need no file reading, for a project the router has loaded (run() uses this): each file part's
    mesh, each used pad, each lid part. meshes: the parts' meshes, in order."""
    out = [line for part, m in zip(p["parts"], meshes) if "file" in part for line in check_mesh(part, m)]
    return out + check_pads(p, sp, p["wires"], router.joint) + check_lids(p, sp)


def check_pads(p, sp, wires, joint):
    """Each pad against the part below it, by the router's rule: a pad sits on the surface below it plus the wire's
    radius plus the clearance. joint: the router's reach round a pad (Router.joint), where a wire may squeeze in, so
    a pad just off a part's edge still routes. More than GROUP pads with the same WARN become one line, then the
    first pad's own."""
    out, alike = [], {"far": [], "inside": [], "lid": []}  # per kind: (pad, its line, mm above the surface)
    lift = p.get("wire_diameter_mm", 0.5) / 2 + p.get("clearance_mm", 0.05)
    used = {w[e] for w in wires for e in ("from", "to")}
    boards = {b["ref"] for b in p.get("boards", ())}       # a board's pins all have an exit: theirs doesn't excuse them
    at = lambda *q: "(" + ", ".join(f"{v:.1f}" for v in sp.back(q)) + ")"      # a turned point, in model coordinates
    for name, pad in p["pads"].items():
        if used and name not in used:
            continue                                        # a pin no wire uses can sit anywhere
        x, y, z = sp.turn(pad["at"])
        i, j = sp.cell(x, y)
        where = f"pad {name} at ({', '.join(f'{v:.1f}' for v in pad['at'])})"
        grid = 0 <= i < sp.nx and 0 <= j < sp.ny
        spans = sp.solid.get((i, j), []) if grid else []
        # each part on its own: merged spans join a base part touching the lid into one "lid" stretch
        own = [(float(h[i, j]), n, side) for n, (side, h) in sp.parts.items() if grid and not np.isnan(h[i, j])]
        lid = sorted((h, n) for h, n, side in own if side == "lid" and h < z - 1e-6)
        if lid:                                             # inside the lid or past it: under it is where wires are
            lo, part = lid[0]
            below = [h for h, _, side in own if side == "base" and h <= lo + 1e-6]
            fix = max(below) + lift if below else None
            line = (f"WARN {where}: in or above lid part '{part}' (solid from {fmt(lo)} mm along base_normal here), "
                    # a pin inside a part may be reached through it (check.clearance allows that), one past it not
                    + ("so a wire only reaches it squeezed at the pin. " if sp.solid_at(i, j, z) and
                       reachable(sp, i, j, joint) else
                       "so no wire reaches it. "))
            if fix is not None and fix <= lo - lift + 1e-6 and abs(fix - z) > 0.05:
                line += (f"Move it under the lid: onto the base below it, at {at(x, y, fix)}, or, if the pin is on "
                         f"that lid part, just under it, at {at(x, y, lo - lift)}")
            else:
                line += "No room here: move the pad sideways"
            alike["lid"].append((name, line, None))
            continue
        hit = [s for s in spans if s[0] + 1e-6 < z < s[1] - 1e-6]
        if hit:
            lo, hi, _ = hit[0]
            alike["inside"].append((name, f"WARN {where}: inside a part (solid from {fmt(lo)} to {fmt(hi)} mm along "
                                          f"base_normal); a wire only reaches it squeezed at the pin. If the pin sits "
                                          f"on that part, move it to {at(x, y, hi + lift)}", None))
            continue
        below = [hi for lo, hi, side in spans if hi <= z + 1e-6]
        if not below:                                       # off a part's edge: a wire still squeezes in from open
            if not reachable(sp, i, j, joint):              # space within the joint
                out.append(f"{'ERROR' if used else 'WARN'} {where}: no part below it and no open space within "
                           f"{joint:.1f} mm of it, so no wire can reach it; move it onto the base, or add a base part "
                           "(a box) under it")
            continue
        gap = z - max(below)
        if gap > FAR_ABOVE_MM and ("exit" not in pad or name.split(".")[0] in boards):   # with an exit, a standing pin is meant
            line = (f"WARN {where}: {gap:.1f} mm above the surface below it, so its wire hangs in the air; the router "
                    f"expects it at {at(x, y, max(below) + lift)} (surface plus wire radius plus clearance)")
            near = ledge(sp, i, j, z - lift)
            if near:
                part, d, c = near
                line += (f". But part {part}'s top is at the pad's level {d:.1f} mm away, at {at(*sp.xy(*c), z)}: "
                         "if the pin sits on that part, the pad is off its edge: move it there")
            alike["far"].append((name, line + ". If the pin really stands up (a header pin tip), give the pad an "
                                 "\"exit\" toward where the wire leaves", gap))
    say = {"far": "sit {lo:.1f} to {hi:.1f} mm above the surface below them. Fine if the pins stand up (header or "
                  "switch pin tips): they still route, and an \"exit\" on each says which way the wire leaves. If the "
                  "pins sit on that surface, lower each to the surface plus wire radius plus clearance",
           "inside": "sit inside a part; a wire only reaches each squeezed at the pin",
           "lid": "sit in or above a lid part"}
    for kind, found in alike.items():
        if len(found) <= GROUP:
            out += [line for _, line, _ in found]
            continue
        gaps = [g for _, _, g in found if g is not None]
        names = ", ".join(n for n, _, _ in found[:GROUP]) + ", ..."
        out.append(f"WARN {len(found)} pads ({names}) " + say[kind].format(lo=min(gaps or [0]), hi=max(gaps or [0])))
        out.append("  first: " + found[0][1][len("WARN "):])
    return out


def reachable(sp, i, j, joint):
    """Whether open space lies within `joint` mm of spot (i, j): the router squeezes a wire in that far to its pad."""
    m = int(np.ceil(joint / sp.step))
    return any(sp.step * np.hypot(di, dj) <= joint and 0 <= i + di < sp.nx and 0 <= j + dj < sp.ny and
               sp.inside[:, i + di, j + dj].any() for di in range(-m, m + 1) for dj in range(-m, m + 1))


def ledge(sp, i, j, top, reach=3.0, tol=0.3):
    """The nearest base part whose top is at height `top` (within tol) within `reach` mm of spot (i, j):
    (part name, distance mm, spot), or None. A pad at a part's height just past its edge is likely misplaced."""
    m = int(np.ceil(reach / sp.step))
    best = None
    for name, (side, h) in sp.parts.items():
        if side != "base":
            continue
        a, b = max(i - m, 0), max(j - m, 0)
        win = h[a:i + m + 1, b:j + m + 1]
        for di, dj in zip(*np.nonzero(np.abs(win - top) <= tol)):
            c = (a + int(di), b + int(dj))
            d = sp.step * float(np.hypot(c[0] - i, c[1] - j))
            if d <= reach and (best is None or d < best[1]):
                best = (name, d, c)
    return best


def fmt(v):
    return "-inf" if v == -np.inf else "inf" if v == np.inf else f"{v:.2f}"


def check_lids(p, sp):
    """Each lid part must cover some of the base, above it, seen along base_normal."""
    out = []
    base = ~np.isnan(sp.raw_floor)
    lid = base & ~np.isnan(sp.raw_ceil)
    room = (sp.raw_ceil[lid] > sp.raw_floor[lid]).any()    # some lid part leaves room over the base somewhere
    for part, (side, h) in zip(p["parts"], sp.parts.values()):   # space() keeps the parts' order, one entry each
        if side != "lid":
            continue
        over = base & ~np.isnan(h)
        if not over.any():
            out.append(f"ERROR part {part['name']}: this lid part sits over no base part (seen along base_normal), "
                       "so nowhere is both above the base and under the lid, and no wire can route. Move it into its "
                       "assembled place (a print layout puts it beside the base), or check base_normal")
        elif not (h[over] > sp.raw_floor[over]).any():
            # one lid part down on the base while others leave room is a post or wall resting on it: routes fine
            out.append(f"{'WARN' if room else 'ERROR'} part {part['name']}: this lid part is level with or under the "
                       "base everywhere it covers it, so there is no room between them" +
                       ("; fine for a post or wall that rests on the base, else move it up to its assembled place"
                        if room else ". Move it up to its assembled place, or check base_normal points out of the "
                                     "base toward the lid"))
    return out
