"""Wire Anything: automatic wire routing for enclosures and breadboards. See README.md for the project file."""
import csv
import json
import math
import os

from . import cad, check, netlist, parts, precheck
from .model import Space, part_mesh
from .route import MODES, NoRoute, Router

__all__ = ["run", "setup", "load_project", "Space", "Router", "NoRoute", "MODES"]

# Outer diameter (insulation included) of common UL1007 PVC hookup wire, from
# https://cdn.shopify.com/s/files/1/1381/0993/files/UL1007_Dual-Rated_Hookup_Wire.pdf. Other gauges and other wire
# kinds (silicone, wire-wrap) differ too much to guess: give those as diameter_mm.
OUTPUTS = ("result.json", "report.txt", "wiring.wireviz.yml", "cutlist.csv", "wires.stl", "wires.glb", "top.svg",
           "wires_paths.dxf", "wires.step", "wires_paths.step", "base_grooved.stl", "rounds.json",
           "animate.html")   # every file run() or animate can make
AWG_MM = {18: 2.0, 20: 1.8, 22: 1.6, 24: 1.4, 26: 1.3}

COLOURS = {"red": "#d22", "black": "#222", "orange": "#f80", "blue": "#26f", "yellow": "#db0", "green": "#1a3",
           "white": "#aaa", "purple": "#93c", "brown": "#842", "grey": "#888", "gray": "#888"}


def load_project(path, netlist_file=True):
    """Read a project file; file paths in it are relative to it. Boards from the parts library become parts and
    pads; a netlist (KiCad .net or a CSV wiring table) becomes wires; wire ends may name a pin by its label
    (U1.GP15) as well as its number (U1.21)."""
    with open(path) as f:
        p = json.load(f)
    here = os.path.dirname(os.path.abspath(path))
    p.setdefault("parts", [])
    p.setdefault("pads", {})
    p.setdefault("wires", [])
    for k, part in enumerate(p["parts"]):
        for key in ("scale", "move"):                       # part_mesh applies these to file parts
            if key not in part:
                continue
            v = [part[key]] if key == "scale" and isinstance(part[key], (int, float)) else part[key]
            if "file" not in part:
                raise ValueError(f"{path}: {key!r} works on file parts only; give a box's corners in mm instead: {part}")
            if not (isinstance(v, list) and len(v) in ((1, 3) if key == "scale" else (3,)) and all(
                    isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v)):
                want = "a number or [sx, sy, sz]" if key == "scale" else "[dx, dy, dz] in mm"
                raise ValueError(f"{path}: part {part['file']}: {key} must be {want}, not {part[key]!r}")
            if key == "scale" and min(v) <= 0:
                raise ValueError(f"{path}: part {part['file']}: scale must be above 0 (a mirrored part would turn "
                                 f"inside out), not {part[key]!r}")
        if "box" in part:
            part.setdefault("name", f"box{k + 1}")
            continue
        if "file" not in part:
            raise ValueError(f"{path}: a part needs a 'file' or a 'box': {part}")
        part["file"] = os.path.join(here, part["file"])
        part.setdefault("name", os.path.splitext(os.path.basename(part["file"]))[0])
    aliases = {}
    if p.get("boards"):
        lib = parts.Library([os.path.join(here, d) for d in p.get("library", [])])
        lift = p.get("wire_diameter_mm", 0.5) / 2 + p.get("clearance_mm", 0.05)
        for b in p["boards"]:
            for key in ("ref", "part", "at"):
                if key not in b:
                    raise ValueError(f"{path}: a board is missing {key!r}: {b}")
            mesh, pads, names = parts.place(lib.get(b["part"]), b, p.get("base_normal", (0, 0, 1)), lift,
                                            breadboard=p.get("mode") == "breadboard")
            p["parts"].append({"name": b["ref"], "mesh": mesh, "side": b.get("side", "base")})
            clash = set(pads) & set(p["pads"])
            if clash:
                raise ValueError(f"{path}: pads named twice: {sorted(clash)[:5]}")
            p["pads"].update(pads)
            aliases.update(names)
    if p.get("netlist") and netlist_file:                   # netlist_file=False: the pins alone, before wiring exists
        src = os.path.join(here, p["netlist"])
        if src.lower().endswith(".csv"):
            p["wires"] += [{**w, "id": w.get("id", f"W{k + 1}")} for k, w in enumerate(netlist.read_csv(src))]
        else:
            wires, skipped = netlist.nets_to_wires(netlist.read_kicad(src), {**p["pads"], **{a: p["pads"][n] for a, n in aliases.items()}})
            p["wires"] += wires
            p["skipped_pins"] = [f"{net}: {pad}" for net, pad in skipped]
    if not p["parts"]:
        raise ValueError(f"{path}: no parts or boards")
    seen = set()
    for w in p["wires"]:
        for key in ("id", "from", "to"):
            if key not in w:
                raise ValueError(f"{path}: a wire is missing {key!r}: {w}")
        if w["id"] in seen:
            raise ValueError(f"{path}: two wires named {w['id']!r}")
        seen.add(w["id"])
        size(w, path)
        for end in ("from", "to"):
            w[end] = aliases.get(w[end], w[end])
            if w[end] not in p["pads"]:
                raise ValueError(f"{path}: wire {w['id']}: no pad named {w[end]!r}")
    return p


def size(w, where=""):
    """Set a wire's outer diameter from diameter_mm, or from awg (common PVC hookup wire), if it gives either."""
    if "diameter_mm" in w:
        d = w["diameter_mm"]
    elif "awg" in w:
        g = int(w["awg"]) if str(w["awg"]).strip().isdigit() else None
        if g not in AWG_MM:
            raise ValueError(f"{where}: wire {w['id']}: no standard size for AWG {w['awg']!r} (known: "
                             f"{', '.join(map(str, sorted(AWG_MM)))}); give its outer diameter as diameter_mm")
        d = AWG_MM[g]
    else:
        return
    try:
        d = float(d)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: wire {w['id']}: diameter_mm must be a number, not {d!r}")
    if not 0.1 <= d <= 10:
        raise ValueError(f"{where}: wire {w['id']}: diameter_mm {d} is outside 0.1 to 10 mm")
    w["diameter_mm"] = d


def space(p, meshes=None):
    """The router's grid for a loaded project (setup, probe and check all use this one). meshes: the parts' meshes,
    if the caller has them already. Parts that share a name (two case.stl files) get unique names in the grid."""
    r = p.get("wire_diameter_mm", 0.5) / 2
    meshes = meshes or [part_mesh(q) for q in p["parts"]]
    names = [q["name"] for q in p["parts"]]
    grid = [n if names.count(n) == 1 else f"{n} (part {k + 1})" for k, n in enumerate(names)]
    return Space([(n, m, q.get("side", "base")) for n, m, q in zip(grid, meshes, p["parts"])],
                 normal=p.get("base_normal", (0, 0, 1)), step=p.get("grid_mm", 0.5), wire_r=r,
                 clearance=p.get("clearance_mm", 0.05),
                 anchor=next(iter(p["pads"].values()))["at"] if p.get("pads") else None,
                 level_r=min([r] + [w["diameter_mm"] / 2 for w in p.get("wires", ()) if "diameter_mm" in w]))


def setup(p, log=print, meshes=None):
    """The space and the router for a loaded project, before any wire is routed. meshes: as in space()."""
    mode = p.get("mode", "enclosure")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {sorted(MODES)}, not {mode!r}")
    sp = space(p, meshes)
    log(f"grid {sp.nx} x {sp.ny} at {sp.step} mm, {int(sp.inside.sum())} spots wires may use")
    return sp, Router(sp, p["pads"], p["wires"], mode=mode, ground=p.get("ground"), keepouts=p.get("keepouts", ()),
                      **p.get("settings", {}))


# What --formats may name: meshes (stl, glb), CAD files (step: wires.step and wires_paths.step; dxf: wires_paths.dxf),
# and grooves: base_grooved.stl, the printed base with a channel under each wire that lies on its floor.
FORMATS = ("stl", "glb", "step", "dxf", "grooves")


def run(project, out_dir=None, log=print, formats=("stl", "glb"), progress=None):
    """Route every wire in a project (a path or a dict from load_project). Returns the report; with out_dir, also
    writes result.json, report.txt, cutlist.csv, wiring.wireviz.yml and top.svg there, and the wires in each of
    formats (see FORMATS). progress: called as each wire is routed, see Router.route_all."""
    if isinstance(project, str):
        project = load_project(project)
    p = project
    mode = p.get("mode", "enclosure")
    meshes = [part_mesh(q) for q in p["parts"]]           # read once, for the checks and the grid
    sp, router = setup(p, log, meshes)
    checked = precheck.check_loaded(p, sp, router, meshes)         # what `check` finds; its ERRORs fail the run, after routing
    order = router.route_all(log=log, progress=progress)
    turned = router.settle(order, log=log)
    routed = [w for w in p["wires"] if w["id"] in turned]
    ends = {w["id"]: (router.pads[w["from"]][0], router.pads[w["to"]][0]) for w in routed}
    jumpers = {w["id"] for w in routed if w["from"].split(".")[0] == w["to"].split(".")[0]}
    views = {w["id"]: router.view(w["id"]) for w in routed}
    steps = build_order(order, turned, router.radius, ends, router.joint + 2.0)
    bad = check.clearance(sp, turned, ends, router.joint, jumpers, views)
    over = check.overlaps(sp, turned, ends, router.joint + 2.0, router.radius)
    cross = check.crossings(turned, ends)
    tall, crowded = check.piles(router, turned)
    o = router.o
    wires = []
    for w in routed:
        full = turned[w["id"]]
        s = check.shape(full)
        v = views[w["id"]]
        on_floor = sum(math.dist(full[k], full[k + 1]) for k in range(len(full) - 1)
                       if all(on_level_floor(v, q) for q in (full[k], full[k + 1])))
        s["on_floor"] = round(on_floor / max(s["length_mm"], 1e-9), 2)
        cut = s["length_mm"] + 2 * o["slack"]
        s["cut_mm"] = round(math.ceil(cut / o["round_to"] - 1e-9) * o["round_to"], 2)
        labels = {f"{k}_label": p["pads"][w[k]].get("label", "") for k in ("from", "to")}
        wires.append({**w, **s, **labels, "diameter_mm": round(2 * router.radius[w["id"]], 3), "left_pad_at_an_angle": w["id"] in router.angled,
                      "build_step": steps[w["id"]][0], "lies_over": steps[w["id"]][1],
                      **({"kept": router.kept(w) is not None} if w.get("locked") else {}),   # false: its pin moved, or a
                                                                                              # keep-out covers it
                      "path": [[round(v, 3) for v in sp.back(q)] for q in full]})
    issues = {}                                             # per wire, in plain words
    for a, what, c in bad:
        issues.setdefault(a, []).append(f"goes {what} at {fmt(sp.back(c))}")
    for (a, b), c in over.items():
        for x, y in ((a, b), (b, a)):
            issues.setdefault(x, []).append(f"passes through wire {y} at {fmt(sp.back(c))}")
    for w in wires:
        found = list(dict.fromkeys(issues.get(w["id"], [])))
        w["status"] = "problem" if found else "ok"
        w["issues"] = found[:5] + ([f"and {len(found) - 5} more"] if len(found) > 5 else [])
    n = max(len(wires), 1)
    report = {
        "mode": mode,
        "routing": router.routing,
        "passed": not bad and not over and not tall and not router.unrouted and not any(x.startswith("ERROR") for x in checked),
        "problems": {
            "check": [x[len("ERROR "):] for x in checked if x.startswith("ERROR")],
            "unrouted": [{"wire": w["id"], "from": w["from"], "to": w["to"], "why": router.why.get(w["id"], ""),
                          "code": router.why_code.get(w["id"], "sealed")}
                         for w in p["wires"] if w["id"] in router.unrouted],
            # check.clearance names the lid (or the part above, which is the ceiling too) in its words for the top
            "into_parts_or_lid": [{"wire": a, "what": b, "at": [round(v, 2) for v in sp.back(c)],
                                   "code": "into_lid" if "lid" in b else "into_part"} for a, b, c in bad[:50]],
            "into_parts_or_lid_count": len(bad),
            "wires_through_each_other": [{"wires": list(k), "at": [round(v, 2) for v in sp.back(c)], "code": "through_wire"}
                                         for k, c in over.items()],
            "piles_too_tall": [{"code": "stack_too_tall", "at": [round(v, 2) for v in sp.xy(*c)], "wires": len(k), "ids": k,
                                "pad": near_pad(router, sp.xy(*c)), "thickness_mm": t, "gap_mm": g}
                               for c, k, t, g in tall[:50]],
        },
        "check_warnings": [x for x in checked if not x.startswith("ERROR")],
        "lid_clearance": lid_clearance(sp, turned, router.radius, ends, router.joint),
        "crowded_joints": [{"at": [round(v, 2) for v in sp.xy(*c)], "wires": k} for c, k in crowded[:50]],
        "neatness": {
            "crossings": len(cross),
            "bends_per_wire": round(sum(w["bends"] for w in wires) / n, 2),
            "most_bends": max((w["bends"] for w in wires), default=0),
            "height_reversals_per_wire": round(sum(w["height_reversals"] for w in wires) / n, 2),
            "mean_detour": round(sum(w["detour"] for w in wires) / n, 2),
            "worst_detour": max(((w["detour"], w["id"]) for w in wires), default=None),
            "on_floor": round(sum(w["on_floor"] * w["length_mm"] for w in wires) / max(sum(w["length_mm"] for w in wires), 1e-9), 2),
            "total_cut_mm": round(sum(w["cut_mm"] for w in wires)),
        },
        "wires": wires,
    }
    report["failures"] = coded(report["problems"])
    log(json.dumps({"passed": report["passed"], **{k: (len(v) if isinstance(v, list) else v)
                                                   for k, v in report["problems"].items()}, **report["neatness"]}))
    for line in failures(report):
        log(line)
    if out_dir:
        write(report, router, turned, out_dir, formats, log)
        if "grooves" in formats:
            report["grooves"] = write_grooves(p, router, turned, out_dir, log)
    return report


def write_grooves(p, router, turned, out_dir, log=print):
    """base_grooved.stl: the project's printed base parts (not library boards, nor parts marked "print": false) with
    a channel under every stretch of wire that lies on the floor, half a wire deep, so each wire sits where the
    route put it while you build. Returns what happened, in plain words."""
    import trimesh
    sp = router.sp
    if p.get("mode", "enclosure") == "breadboard":
        return "no grooves on a breadboard"
    base = [part_mesh(q) for q in p["parts"] if q.get("side", "base") == "base" and "mesh" not in q and q.get("print", True)]
    tubes = []
    for wid, full in turned.items():
        v, r = router.view(wid), router.radius[wid]
        for a, b in zip(full, full[1:]):
            if math.dist(a[:2], b[:2]) < 1e-6 or not (on_level_floor(v, a) and on_level_floor(v, b)):
                continue
            a2, b2 = (sp.back((q[0], q[1], q[2] - r)) for q in (a, b))   # the wire's centre down to the floor
            tubes += [trimesh.creation.cylinder(r + 0.15, segment=[a2, b2], sections=12),
                      trimesh.creation.icosphere(1, r + 0.15).apply_translation(a2),
                      trimesh.creation.icosphere(1, r + 0.15).apply_translation(b2)]
    if not base or not tubes:
        return "no printed base part, or no wire lies on its floor"
    try:                                                    # parts that touch become one solid first
        cut = trimesh.boolean.difference([trimesh.boolean.union(base) if len(base) > 1 else base[0], trimesh.boolean.union(tubes)])
    except Exception as e:                                  # a base that isn't a closed solid can't be cut
        log(f"grooves skipped: {e}")
        return f"skipped: the base parts aren't closed solids, so they can't be cut ({e})"
    cut.export(os.path.join(out_dir, "base_grooved.stl"))
    return "made"


def near_pad(router, xy):
    """The pad nearest a spot (turned frame) within a joint's reach, where wires are soldered together; or ""."""
    d, name = min(((math.dist(at[:2], xy), n) for n, (at, _) in router.pads.items()), default=(math.inf, ""))
    return name if d <= router.joint else ""


def lid_clearance(sp, turned, radius, ends=None, joint=0.0):
    """The room between the wires and the lid, heights along base_normal (mm), away from each wire's own joints (as
    `passed` counts them); None without a lid over a wire."""
    room = check.lid_room(sp, turned, radius, ends, joint)
    if room is None or math.isinf(room[1]):
        return None
    top, lid, (least, wid, p) = room
    # no "highest top minus lowest lid": under a stepped lid those two sit at different spots and mean nothing together
    return {"highest_wire_top": round(top, 2), "lowest_lid_over_wires": round(lid, 2), "tightest_mm": round(least, 2), "tightest_wire": wid, "tightest_at": [round(v, 2) for v in sp.back(p)]}


def on_level_floor(sp, q):
    """Whether point q lies on the floor of its level (within 0.1 mm)."""
    i, j = sp.cell(q[0], q[1])
    k = sp.level_at(i, j, q[2])
    return k is not None and abs(q[2] - sp.floor[k, i, j]) < 0.1


def build_order(order, paths, radius, ends, joint):
    """An order a person can wire in, given the order the router laid the wires (first ones at the bottom): each
    wire comes after every wire it lies on, and of the wires free to go next, one joining the same boards as the
    last, then one sharing a board with it, then the one laid first. Returns, per wire id, its step (from 1) and
    the wires it lies on. Two wires twisted in at a pin they share don't count as one on the other."""
    cell = 2 * max(radius.values(), default=1.0) + 0.1
    seen, under = {}, {}                                   # seen: points of wires already laid, by cell
    for w in order:
        wid, r, pts = w["id"], radius[w["id"]], []
        path = paths[wid]
        for a, b in zip(path, path[1:]):                   # a point every 0.5 mm
            n = max(1, int(math.dist(a, b) / 0.5))
            pts += [tuple(a[q] + (b[q] - a[q]) * t / n for q in range(3)) for t in range(n + 1)]
        below = set()
        for p in pts:
            i, j = int(p[0] // cell), int(p[1] // cell)
            for c in ((i + di, j + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)):
                for q, oid in seen.get(c, ()):
                    ro = radius[oid]
                    if oid in below or math.dist(p[:2], q[:2]) >= r + ro or p[2] <= q[2] + 0.5 * min(r, ro):
                        continue
                    shared = [e for e in ends[wid] if any(math.dist(e, f) < 0.05 for f in ends[oid])]
                    if not any(math.dist(p[:2], e[:2]) <= joint for e in shared):
                        below.add(oid)
        for p in pts:
            seen.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append((p, wid))
        under[wid] = below
    rank = {w["id"]: k for k, w in enumerate(order)}
    boards = {w["id"]: {w["from"].split(".")[0], w["to"].split(".")[0]} for w in order}
    left, done, laid, last = list(rank), [], set(), None
    while left:
        ready = [x for x in left if under[x] <= laid]     # never empty: the first left lies only on done wires
        last = min(ready, key=lambda x: (last is not None and boards[x] != boards[last],
                                         last is not None and not boards[x] & boards[last], rank[x]))
        done.append(last)
        laid.add(last)
        left.remove(last)
    return {x: (k + 1, sorted(under[x], key=rank.get)) for k, x in enumerate(done)}


def fmt(p):
    return "(" + ", ".join(f"{v:.1f}" for v in p) + ")"


def pin(w, end):
    """A wire end as the report shows it: the pad name, with its printed label when it has one (ESP.25 (IO21))."""
    label = w.get(f"{end}_label", "")
    return f"{w[end]} ({label})" if label and label != w[end].split(".")[-1] else w[end]


def failures(report):
    """One plain line per wire that failed: why it has no route, or what is wrong with it."""
    out = [f"FAILED {u['wire']} ({u['from']} -> {u['to']}): no route. {u['why']}" for u in report["problems"]["unrouted"]]
    for w in report["wires"]:
        w = {**w, "from": pin(w, "from"), "to": pin(w, "to")}
        if w.get("status") == "problem":
            out.append(f"PROBLEM {w['id']} ({w['from']} -> {w['to']}): " + "; ".join(w["issues"]))
    for t in report["problems"]["piles_too_tall"][:10]:
        where = f"at pad {t['pad']}" if t.get("pad") else "away from any pad"
        out.append(f"PROBLEM pile at {fmt(t['at'])} {where}: wires {', '.join(t['ids'])} lie on each other, "
                   f"{t['thickness_mm']} mm thick together, where the gap is {t['gap_mm']} mm")
    return out + [f"PROBLEM check: {x}" for x in report["problems"].get("check", [])]


def coded(problems):
    """Every problem as {code, wire (or None), wires, at (or None), detail}, so a program can act on each without
    reading the words. The codes: an unrouted wire's (see Router.diagnose), into_lid, into_part, through_wire,
    stack_too_tall, check_error."""
    out = [{"code": u["code"], "wire": u["wire"], "wires": [u["wire"]], "at": None, "detail": u["why"]}
           for u in problems["unrouted"]]
    out += [{"code": b["code"], "wire": b["wire"], "wires": [b["wire"]], "at": b["at"], "detail": b["what"]}
            for b in problems["into_parts_or_lid"]]
    out += [{"code": "through_wire", "wire": o["wires"][0], "wires": o["wires"], "at": o["at"],
             "detail": f"wires {o['wires'][0]} and {o['wires'][1]} pass through each other"}
            for o in problems["wires_through_each_other"]]
    out += [{"code": "stack_too_tall", "wire": None, "wires": t["ids"], "at": t["at"], "pad": t["pad"],
             "detail": f"{t['wires']} wires lie on each other, {t['thickness_mm']} mm thick together, where the gap "
                       f"is {t['gap_mm']} mm"} for t in problems["piles_too_tall"]]
    return out + [{"code": "check_error", "wire": None, "wires": [], "at": None, "detail": x} for x in problems["check"]]


def long_way(report):
    """One NOTE line per wire that goes the long way round: over twice its straight distance and 50 mm more. The
    router may take such a detour to avoid a crossing; it passes, but a person may prefer the crossing."""
    out = []
    for w in report["wires"]:
        straight = w["length_mm"] / max(w["detour"], 1e-9)
        if w["detour"] > 2 and w["length_mm"] - straight > 50:
            out.append(f"NOTE {w['id']} ({pin(w, 'from')} -> {pin(w, 'to')}): {w['length_mm']:.0f} mm long for ends "
                       f"{straight:.0f} mm apart. It goes the long way round, likely to avoid crossing a wire; to "
                       f"shorten it, give it a point to pass or move a part.")
    return out


def text_report(report):
    """report.txt: every wire, ok or not, and why, for reading."""
    lines = [("PASSED" if report["passed"] else "FAILED") + f" ({report['mode']}, {report.get('routing', '3d')} routing, {len(report['wires'])} wires routed, "
             f"{len(report['problems']['unrouted'])} not)", ""]
    lines += failures(report) + long_way(report) + [""]
    if report.get("check_warnings"):                        # what `check` warns of: these don't fail the run
        lines += ["check:"] + [f"  {x}" for x in report["check_warnings"]] + [""]
    for w in report["wires"]:
        lines.append(f"{w['id']:10s} {w['status']:8s} {pin(w, 'from')} -> {pin(w, 'to')}  cut {w['cut_mm']} mm, "
                     f"{w['bends']} bends")
    n = report["neatness"]
    lines += ["", f"crossings {n['crossings']}, bends per wire {n['bends_per_wire']}, "
              f"height reversals per wire {n['height_reversals_per_wire']}, total cut {n['total_cut_mm']} mm"]
    c = report.get("lid_clearance")
    if c:
        lines.append(f"lid clearance: least room between a wire and the lid above it {c['tightest_mm']} mm, on "
                     f"{c['tightest_wire']} at {fmt(c['tightest_at'])}; wires reach up to {c['highest_wire_top']} mm "
                     f"and the lowest lid surface over any wire is {c['lowest_lid_over_wires']} mm (heights along "
                     "base_normal, maybe at different spots)")
    return "\n".join(lines) + "\n"


def write(report, router, turned, out_dir, formats=("stl", "glb"), log=print):
    from .wireviz import to_wireviz
    sp = router.sp
    os.makedirs(out_dir, exist_ok=True)
    if os.path.islink(os.path.normpath(out_dir)):
        raise ValueError(f"{out_dir} is a link to another folder: Wire Anything won't write through it")
    for f in OUTPUTS:                                      # each run's files only: none left from a run with other
        p = os.path.join(out_dir, f)                       # formats, and never through a link someone put there
        if os.path.lexists(p):
            os.remove(p)
    with open(os.path.join(out_dir, "result.json"), "w") as f:
        json.dump(report, f, indent=1)
    with open(os.path.join(out_dir, "report.txt"), "w") as f:
        f.write(text_report(report))
    if router.rounds:                                      # routed "together": each round's paths, for animate
        with open(os.path.join(out_dir, "rounds.json"), "w") as f:
            json.dump([{wid: [[round(float(v), 3) for v in sp.back((*sp.xy(*c), router.grid(wid)[2] + c[0] * router.dz))]
                              for c in cells] for wid, cells in rd.items()} for rd in router.rounds], f)
    with open(os.path.join(out_dir, "wiring.wireviz.yml"), "w") as f:
        f.write(to_wireviz(report))
    with open(os.path.join(out_dir, "cutlist.csv"), "w", newline="") as f:   # in the order to wire them up
        out = csv.writer(f)
        out.writerow(["step", "id", "colour", "diameter_mm", "awg", "cut_mm", "from", "to", "lies_over", "note"])
        for w in sorted(report["wires"], key=lambda w: w.get("build_step", 0)):
            out.writerow([w.get("build_step", ""), w["id"], w.get("colour", ""), w["diameter_mm"], w.get("awg", ""), w["cut_mm"],
                          pin(w, "from"), pin(w, "to"), " ".join(w.get("lies_over", [])), w.get("note", "")])
    if "stl" in formats or "glb" in formats:
        import trimesh
        meshes = []
        for w in report["wires"]:
            pts, r = w["path"], w["diameter_mm"] / 2
            parts = [trimesh.creation.icosphere(1, r).apply_translation(pts[0])]
            for a, b in zip(pts, pts[1:]):
                if math.dist(a, b) > 1e-3:
                    parts.append(trimesh.creation.cylinder(r, segment=[a, b], sections=10))
                    parts.append(trimesh.creation.icosphere(1, r).apply_translation(b))
            m = trimesh.util.concatenate(parts)
            rgb = [round(c * 255) for c in cad.rgb(COLOURS.get(w.get("colour", ""), "#888"))]
            m.visual.vertex_colors = rgb + [255]               # per vertex: glTF needs no scipy for it
            meshes.append((w["id"], m))
        if "stl" in formats and meshes:                    # no wire routed: no 3D files
            trimesh.util.concatenate([m for _, m in meshes]).export(os.path.join(out_dir, "wires.stl"))
        if "glb" in formats and meshes:
            scene = trimesh.Scene()
            for wid, m in meshes:
                scene.add_geometry(m, node_name=wid, geom_name=wid)
            scene.export(os.path.join(out_dir, "wires.glb"))
    if "dxf" in formats:
        cad.write_dxf(report, os.path.join(out_dir, "wires_paths.dxf"))
    if "step" in formats:
        if not cad.have_occ():
            log("STEP skipped: wires.step and wires_paths.step need OpenCascade. Install it with: pip install cadquery-ocp")
        else:
            bends = cad.write_step(report, COLOURS, os.path.join(out_dir, "wires.step"),
                                   os.path.join(out_dir, "wires_paths.step"), log)
            d = {w["id"]: w["diameter_mm"] for w in report["wires"]}
            tight = sorted((r, wid) for wid, r in bends.items() if r is not None and r < cad.MIN_BEND_DIAMETERS * d[wid])
            if tight:
                log(f"STEP: {len(tight)} wires have a bend tighter than {cad.MIN_BEND_DIAMETERS} wire diameter, where the "
                    f"routed corners sit too close together to round more (tightest: {tight[0][0]:.2f} mm on {tight[0][1]})")
    with open(os.path.join(out_dir, "top.svg"), "w") as f:
        f.write(svg(report, router, turned))


def svg(report, router, turned, k=6):
    """A picture from above: grey where wires may go (darker over parts), each wire in its colour."""
    sp = router.sp
    H = sp.ny * k
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{sp.nx * k}" height="{H}" style="background:#fff">']
    for i in range(sp.nx):
        for j in range(sp.ny):
            if sp.inside[:, i, j].any():
                g = 200 if router.over[:, i, j].any() else 232
                o.append(f'<rect x="{i * k}" y="{H - (j + 1) * k}" width="{k}" height="{k}" fill="rgb({g},{g},{g + 15})"/>')
    for w in report["wires"]:
        pts = " ".join(f"{(q[0] - sp.x0) / sp.step * k + k / 2:.1f},{H - (q[1] - sp.y0) / sp.step * k - k / 2:.1f}"
                       for q in turned[w["id"]])
        o.append(f'<polyline points="{pts}" fill="none" stroke="{COLOURS.get(w.get("colour", ""), "#888")}" '
                 f'stroke-width="{max(2, w["diameter_mm"] / sp.step * k):.1f}" stroke-linejoin="round" opacity="0.9"/>')
    for name, (at, _) in router.pads.items():
        o.append(f'<circle cx="{(at[0] - sp.x0) / sp.step * k + k / 2:.1f}" cy="{H - (at[1] - sp.y0) / sp.step * k - k / 2:.1f}" r="2" fill="#000"/>')
    o.append("</svg>")
    return "\n".join(o)
