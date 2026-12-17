"""Looking at models before routing: inspect, split and probe. Run one with --help.

inspect FILE...: a 3D file's size, a units guess, its separate bodies and its flat levels; or a project's parts, as
routing will see them. split FILE OUT_DIR: one STL per body. probe project.json X Y: what a line along the base
normal crosses at one spot, the gaps where a wire may run there, and the height a pad on the floor there needs.
Output is plain text, one fact per line, lengths in mm."""
import csv
import os
import re
import sys
import types

import numpy as np
import trimesh

from .model import Space, frame_for, hits, is_step, merge, part_mesh, quiet_step, spans

UPS = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1), "-x": (-1, 0, 0), "-y": (0, -1, 0), "-z": (0, 0, -1)}
MAX_BODIES = 20       # lines of bodies inspect prints (the largest); split writes them all
MAX_LEVELS = 12


def fmt(v):
    return " ".join(f"{0.0 if abs(x) < 1e-6 else x:.5g}" for x in v)


def mm(v, nd=2):
    """Lengths rounded to 0.01 mm (nd=5 for a model in metres), without float noise like 1.49e-06 or trailing
    zeros."""
    return " ".join(f"{round(float(x), nd) + 0.0:.{nd}f}".rstrip("0").rstrip(".") for x in v)


def box(b, nd=2):
    return f"[{mm(b[0], nd)}] to [{mm(b[1], nd)}]"


def bodies(path, scale=1.0):
    """The separate bodies of a file in mm, as [(name, mesh)]: each placed geometry of an assembly (STEP, GLB, 3MF
    scenes), or the connected pieces of a lone mesh. The second value says which of the two it was."""
    with quiet_step(path):
        scene = trimesh.load(path, force="scene")
    if is_step(path):
        scale *= 1000.0                                    # cascadio hands STEP over in metres
    out = []
    for node in scene.graph.nodes_geometry:
        tf, gname = scene.graph[node]
        g = scene.geometry.get(gname)
        if isinstance(g, trimesh.Trimesh) and len(g.faces):
            m = g.copy()
            m.apply_transform(tf)
            m.merge_vertices(merge_tex=True, merge_norm=True)   # as load_mesh does, so watertight means the same
            out.append((str(node), m))
    if not out:
        raise ValueError(f"{path}: no triangles")
    for _, m in out:
        m.apply_scale(scale)
    if len(out) > 1:
        return out, "assembly"
    name, m = out[0]
    pieces = components(m)
    if len(pieces) == 1:
        return [(name, m)], "mesh"
    stem = os.path.splitext(os.path.basename(path))[0]
    return [(f"{stem}_piece{k + 1}", p) for k, p in enumerate(pieces)], "pieces"


def components(mesh):
    """The mesh's connected pieces (sharing a vertex), biggest first. Labels spread along edges, with pointer
    jumping so it takes few passes; plain numpy, since trimesh's own split needs scipy or networkx."""
    m = mesh.copy()
    m.merge_vertices()
    f = m.faces
    lab = np.arange(len(m.vertices))
    a, b = np.r_[f[:, 0], f[:, 1], f[:, 2]], np.r_[f[:, 1], f[:, 2], f[:, 0]]
    while True:
        low = np.minimum(lab[a], lab[b])
        new = lab.copy()
        np.minimum.at(new, a, low)
        np.minimum.at(new, b, low)
        np.minimum.at(new, lab, new)                        # a label's root takes the lowest it reached too
        new = new[new]
        if np.array_equal(new, lab):
            break
        lab = new
    face_lab = lab[f[:, 0]]
    order = np.argsort(face_lab, kind="stable")
    groups = np.split(order, np.flatnonzero(np.diff(face_lab[order])) + 1)
    out = [m.submesh([g], append=True) for g in groups]
    return sorted(out, key=lambda p: -np.prod(np.maximum(p.extents, 1e-9)))


def metres(extents):
    """The units guess: a model under 2 mm across at its largest is almost surely in metres."""
    return float(max(extents)) < 2


def units_lines(extents, what="this model"):
    big = float(max(extents))
    if metres(extents):
        return [f"WARNING units: {what} is only {big:.4g} mm across at its largest, so it is almost surely in metres. "
                f"Routing would be 1000 times too small: use \"scale\": 1000 on this part."]
    if big > 2000:
        return [f"WARNING units: {what} is {big:.0f} mm across, over 2 m. Check its units (micrometres? a scene with "
                f"a far-off object?) and set \"scale\" on this part, or split it and keep the bodies you need."]
    return ["units: looks like mm"]


def up_faces(mesh, up=(0, 0, 1), tol=0.05, top=MAX_LEVELS):
    """Faces that face `up`, in two lists. Flat levels (within 1 degree of up: floors, post tops, ledges, rims):
    [(height, area, lo, hi)], heights within tol joined, the biggest `top` kept, sorted by height. Slopes (1 to 30
    degrees, e.g. a tilted floor): [(degrees, area, lo, hi)], faces on one plane joined, the biggest 6 of at least 1%
    of the up-facing area kept. height is
    along `up` (the turned frame's z); lo, hi are the group's world (model) bounds, so callers can name real axes."""
    rot = frame_for(up)
    world = mesh.vertices[mesh.faces]
    tris = world @ rot.T
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    area = np.linalg.norm(n, axis=1) / 2
    ok = area > 1e-12
    cos = np.where(ok, n[:, 2] / np.maximum(2 * area, 1e-12), -1)
    flat, slope = ok & (cos > np.cos(np.radians(1))), ok & (cos > np.cos(np.radians(30)))
    slope &= ~flat
    levels = []
    if flat.any():
        z = tris[flat][:, :, 2].mean(1)
        order = np.argsort(z)
        z, w, a = z[order], world[flat][order], area[flat][order]
        cut = np.flatnonzero(np.r_[True, np.diff(z) > tol, True])
        for s_, e in zip(cut[:-1], cut[1:]):
            pts = w[s_:e].reshape(-1, 3)
            levels.append((float(np.average(z[s_:e], weights=a[s_:e])), float(a[s_:e].sum()), pts.min(0), pts.max(0)))
        levels = sorted(sorted(levels, key=lambda q: -q[1])[:top], key=lambda q: q[0])
    slopes = []
    if slope.any():
        nh = n[slope] / (2 * area[slope])[:, None]
        off = (nh * tris[slope].mean(1)).sum(1)
        key = np.c_[np.round(nh * 60), np.round(off / 0.5)]         # one plane: normal within about 1 degree, offset 0.5 mm
        _, grp = np.unique(key, axis=0, return_inverse=True)
        grp = grp.ravel()
        a = np.bincount(grp, weights=area[slope])
        small = 0.01 * area[flat | slope].sum()               # chamfers and fillets are not floors
        for g in [g for g in np.argsort(-a)[:6] if a[g] >= small]:
            pts = world[slope][grp == g].reshape(-1, 3)
            deg = float(np.degrees(np.arccos(np.clip(nh[grp == g][:, 2].mean(), -1, 1))))
            slopes.append((deg, float(a[g]), pts.min(0), pts.max(0)))
    return levels, slopes


def axis_names(up):
    """For an axis-aligned up: (up's axis, its sign, the two other axes), e.g. -z gives ('z', -1, ('x', 'y'))."""
    k = int(np.flatnonzero(up)[0])
    return "xyz"[k], int(np.sign(up[k])), tuple(c for c in "xyz" if c != "xyz"[k])


def faces_data(mesh, up):
    """The flat levels and slopes of a mesh facing an axis-aligned `up`, in world (model) coordinates, as data:
    levels [{height, area, extent: {axis: [lo, hi]}}], slopes [{degrees, area, along: [lo, hi], extent}]."""
    ax, sign, others = axis_names(up)
    k = "xyz".index(ax)
    ext = lambda lo, hi: {c: [float(lo["xyz".index(c)]), float(hi["xyz".index(c)])] for c in others}
    levels, slopes = up_faces(mesh, up)
    return ([{"height": sign * z + 0.0, "area": a, "extent": ext(lo, hi)} for z, a, lo, hi in levels],
            [{"degrees": d, "area": a, "along": [float(lo[k]), float(hi[k])], "extent": ext(lo, hi)}
             for d, a, lo, hi in slopes])


def print_faces(up, levels, slopes):
    """Prints the flat levels and slopes from faces_data."""
    ax, sign, others = axis_names(up)
    print(f"flat levels facing {'+-'[int(sign < 0)]}{ax} (within 1 degree; largest {MAX_LEVELS}, heights within 0.05 mm "
          f"joined, sorted by height; all in model coordinates):")
    if not levels:
        print("  none")
    span = lambda e: ", ".join(f"{c} {lo:.2f} to {hi:.2f}" for c, (lo, hi) in e.items())
    for q in levels:
        print(f"level: {ax} {q['height']:.2f} mm, area {q['area']:.1f} mm2, " + span(q["extent"]))
    for q in slopes:
        print(f"slope: {q['degrees']:.1f} degrees from flat, area {q['area']:.1f} mm2, {ax} {q['along'][0]:.2f} to "
              f"{q['along'][1]:.2f}, " + span(q["extent"]) +
              ". A tilted floor: a pad on it needs the height under its own pin (run probe there).")


def world_axes(rot):
    """Which world axes the base frame's x and y are, e.g. 'base x = world +y, base y = world +z'."""
    def name(v):
        k = int(np.argmax(np.abs(v)))
        return f"{'+-'[int(v[k] < 0)]}{'xyz'[k]}" if abs(abs(v[k]) - 1) < 1e-9 else f"[{fmt(v)}]"
    return f"base x = world {name(rot[0])}, base y = world {name(rot[1])}, up = world {name(rot[2])}"


def inspect(path, up=(0, 0, 1), scale=1.0):
    """What inspect finds, as data (a .json path is a project, see inspect_project_data). For a 3D file: its units
    guess ("mm", "metres" or "too_big") and largest size, bounds, size, triangles, its bodies (largest first, by
    bounding box) with name, bounds, triangles and watertight, and its flat levels and slopes facing `up` (see
    faces_data; None when in metres and not scaled, since every level would read about 0 mm). Lengths in mm."""
    if path.lower().endswith(".json"):
        return inspect_project_data(path)
    found, kind = bodies(path, scale)
    m_all = trimesh.util.concatenate([m for _, m in found])
    size = [float(x) for x in m_all.extents]
    ranked = sorted(found, key=lambda q: -np.prod(np.maximum(q[1].extents, 1e-9)))
    d = {"kind": "file", "path": path, "step": is_step(path), "scale": scale, "up": list(up),
         "units": "metres" if metres(size) else "too_big" if max(size) > 2000 else "mm", "largest_mm": max(size),
         "bounds": m_all.bounds.tolist(), "size": size, "triangles": len(m_all.faces), "bodies_from": kind,
         "bodies": [{"name": name, "bounds": m.bounds.tolist(), "triangles": len(m.faces),
                     "watertight": bool(m.is_watertight)} for name, m in ranked],
         "levels": None, "slopes": None}
    if not (d["units"] == "metres" and scale == 1):
        d["levels"], d["slopes"] = faces_data(m_all, up)
    return d


def inspect_file(path, up, scale=1.0):
    d = inspect(path, up, scale)
    nd = 5 if d["units"] == "metres" else 2                 # 0.01 mm when the numbers are metres
    found = d["bodies"]
    print(f"file: {path}")
    if d["step"]:
        print("units: STEP read in mm (cascadio gives metres; wire_anything converts them back)")
    if scale != 1:
        print(f"scale: {scale:g} applied (as \"scale\": {scale:g} on a part would)")
    print(f"bounds: {box(d['bounds'], nd)} mm")
    print(f"size: {mm(d['size'], nd)} mm")
    print(f"triangles: {d['triangles']}")
    for line in units_lines(d["size"]):
        print(line)
    if d["bodies_from"] == "mesh":
        print(f"bodies: 1 (watertight: {'yes' if found[0]['watertight'] else 'no'})")
    else:
        what = "named bodies in the assembly" if d["bodies_from"] == "assembly" else "separate connected pieces in this mesh"
        print(f"bodies: {len(found)} {what}")
        print("note: a file with several bodies loads as ONE part with one side (base or lid). To give bodies "
              "different sides, or drop some, run: python -m wire_anything split FILE OUT_DIR")
        if len(found) > MAX_BODIES:
            print(f"bodies listed: the {MAX_BODIES} largest (by bounding box), then one line for the rest")
        for b in found[:MAX_BODIES]:
            print(f"body: {b['name']!r} bounds {box(b['bounds'], nd)} mm, {b['triangles']} triangles, "
                  f"watertight {'yes' if b['watertight'] else 'no'}")
        rest = [np.subtract(b["bounds"][1], b["bounds"][0]) for b in found[MAX_BODIES:]]
        if rest:
            print(f"rest: {len(rest)} smaller bodies, none over {mm([max(float(e.max()) for e in rest)], nd)} "
                  f"mm across and {mm([max(abs(float(np.dot(e, up))) for e in rest)], nd)} mm tall along "
                  f"the up axis (split writes them all)")
    if not all(b["watertight"] for b in found):
        print("note watertight: a body that is not watertight (closed) counts as solid from far below up to its top "
              "(base) or from its bottom up (lid), so it can block pins and wires under or over it. If one is in the "
              "way, replace it with a \"box\" part of its real size.")
    if d["levels"] is None:
        print("flat levels: skipped, since in metres every level would read about 0 mm. Rerun with --scale 1000 to "
              "see them in mm")
    else:
        print_faces(up, d["levels"], d["slopes"])
    return 0


def inspect_project_data(path):
    """A project's parts as routing will see them, as data: each part's kind (board, box, file), side, bounds after
    scale and move (world), footprint in the base's frame, watertight, units guess, and a file part's flat levels
    (when base_normal is an axis). With base parts: the base's main floor and top (base frame), and per lid where it
    sits: "over", "partly_over" (under half its footprint over a base part) or "beside", whether it is too low (at or
    below the floor), and when either is wrong a "suggest_move" (world, the whole "move" to set on the part) that
    puts it centred over the base and resting on its top (it may still need turning over)."""
    from . import load_project
    p = load_project(path, netlist_file=False)
    normal = p.get("base_normal", (0, 0, 1))
    rot = frame_for(normal)
    d = {"kind": "project", "path": path, "base_normal": list(normal), "frame": world_axes(rot), "parts": [],
         "lids": []}
    rows = []
    for part in p["parts"]:
        m = part_mesh(part)
        v = m.vertices @ rot.T
        lo, hi = v.min(0), v.max(0)
        rows.append((part, m, lo, hi))
        size = [float(x) for x in m.extents]
        q = {"name": part["name"], "kind": "board" if "mesh" in part else ("box" if "box" in part else "file"),
             "side": part.get("side", "base"), "bounds": m.bounds.tolist(), "size": size,
             "footprint": {"x": [float(lo[0]), float(hi[0])], "y": [float(lo[1]), float(hi[1])]},
             "height": [float(lo[2]), float(hi[2])], "watertight": bool(m.is_watertight),
             "units": "metres" if metres(size) else "too_big" if max(size) > 2000 else "mm", "largest_mm": max(size),
             **{k: part[k] for k in ("scale", "move") if k in part}}
        if q["kind"] == "file" and tuple(normal) in UPS.values():   # its own floors and post tops, after scale and move
            q["levels"], q["slopes"] = faces_data(m, normal)
        d["parts"].append(q)
    base = [r for r in rows if r[0].get("side", "base") == "base"]
    if not base:
        return d
    levels, _ = up_faces(trimesh.util.concatenate([m for _, m, _, _ in base]), normal)
    floor = max(levels, key=lambda q: q[1])[0] if levels else min(lo[2] for _, _, lo, _ in base)
    top = max(hi[2] for _, _, _, hi in base)          # a lid floating higher is not flagged: standoffs make that normal
    blo, bhi = np.min([r[2] for r in base], 0), np.max([r[3] for r in base], 0)
    d["floor"], d["top"] = float(floor), float(top)
    for part, m, lo, hi in rows:
        if part.get("side") != "lid":
            continue
        own = float(np.prod(np.maximum(hi[:2] - lo[:2], 1e-9)))
        cover = max([float(np.prod(np.clip(np.minimum(hi[:2], bh[:2]) - np.maximum(lo[:2], bl[:2]), 0, None)))
                     for _, _, bl, bh in base], default=0.0) / own
        low = bool(lo[2] <= floor + 1e-3)
        lid = {"name": part["name"], "placement": "beside" if cover == 0 else "partly_over" if cover < 0.5 else "over",
               "cover": cover, "lowest": float(lo[2]), "too_low": low, "suggest_move": None}
        if cover < 0.5 or low:
            shift = np.zeros(3)
            if cover < 0.5:
                shift[:2] = (blo[:2] + bhi[:2] - lo[:2] - hi[:2]) / 2
            if cover == 0 or low:
                shift[2] = top - lo[2]
            lid["suggest_move"] = [round(float(x), 2) + 0.0 for x in np.add(part.get("move", (0, 0, 0)), rot.T @ shift)]
        d["lids"].append(lid)
    return d


def inspect_project(path):
    d = inspect_project_data(path)
    print(f"project: {path}")
    print(f"base_normal: {fmt(d['base_normal'])} (footprints and heights below are in the base's frame: {d['frame']})")
    for q in d["parts"]:
        extra = "".join(f", {k} {q[k]}" for k in ("scale", "move") if k in q)
        print(f"part: {q['name']!r} {q['kind']}, side {q['side']}, bounds {box(q['bounds'])} mm, "
              f"watertight {'yes' if q['watertight'] else 'no'}{extra}")
        if q["kind"] == "file":
            for line in units_lines(q["size"], f"part {q['name']!r}"):
                if line.startswith("WARNING"):
                    print(line)
            if "levels" in q:
                print_faces(d["base_normal"], q["levels"], q["slopes"])
        if q["kind"] == "board":
            (x0, x1), (y0, y1) = q["footprint"]["x"], q["footprint"]["y"]
            print(f"board: {q['name']!r} footprint x {x0:.2f} to {x1:.2f}, y {y0:.2f} to {y1:.2f}")
    for lid in d["lids"]:
        name, cover, lo, floor = lid["name"], lid["cover"], lid["lowest"], d["floor"]
        if cover == 0:
            print(f"WARNING lid {name!r}: lies BESIDE the base, not over it (a print layout). Wires need the lid "
                  f"over them: move it into its fitted place with \"move\": [dx, dy, dz] on this part (and turn it over "
                  f"first if it was printed upside down).")
            continue
        if cover < 0.5:
            print(f"WARNING lid {name!r}: only {cover:.0%} of its footprint lies over a base part. Wires only "
                  f"run under a lid, so check it sits where it will be fitted; shift it with \"move\".")
        if lid["too_low"]:
            print(f"WARNING lid {name!r}: its lowest point (z {lo:.2f}) is at or below the base's main floor "
                  f"(z {floor:.2f}), so it fills the room where wires run. It is probably still where it was printed, "
                  f"or upside down: move it up with \"move\" so it sits on the base's top (z {d['top']:.2f}).")
        elif cover >= 0.5:
            print(f"lid {name!r}: over the base ({cover:.0%} of its footprint lies over a base part), "
                  f"lowest point z {lo:.2f} above the floor at z {floor:.2f}")
    return 0


def probe(path, x, y):
    from . import load_project
    p = load_project(path, netlist_file=False)
    normal = p.get("base_normal", (0, 0, 1))
    rot = frame_for(normal)
    r = p.get("wire_diameter_mm", 0.5) / 2
    clear = p.get("clearance_mm", 0.05)
    print(f"probe: x {x:.2f} y {y:.2f} in the base's frame ({world_axes(rot)})")
    print(f"line (world): from [{fmt(rot.T @ (x, y, 0))}] along [{fmt(rot.T @ (0, 0, 1))}]")
    solid, has_lid, meshes = [], False, []
    for part in p["parts"]:
        m = part_mesh(part)
        side = part.get("side", "base")
        meshes.append((part["name"], m, side))
        has_lid |= side == "lid"
        hs = hits((m.vertices @ rot.T)[m.faces], x, y, 1.0, 1, 1)
        got = spans(hs, bool(m.is_watertight), side).get((0, 0), [])
        if got:
            zs = np.sort(hs[2])
            odd = len(zs[np.r_[True, np.diff(zs) > 1e-6]]) % 2      # as spans counts them
            note = (" (not watertight: solid assumed to its far side)" if not m.is_watertight else
                    " (crossed an odd number of times, e.g. touching bodies whose shared face counts once: solid "
                    "assumed to its far side, as the router does)" if odd else "")
            where = ", ".join(f"{lo:.2f} to {hi:.2f}" for lo, hi in got).replace("-inf", "below").replace("inf", "above")
            print(f"crosses: {part['name']!r} side {side}, solid z {where}{note}")
        solid += [(lo, hi, side) for lo, hi in got]
    if not solid:
        print("crosses: nothing. No part lies on this line, so no wire can run here (a wire needs a base part "
              "under it).")
        return 1
    # the same rule the router uses for open gaps (solid below, and a lid above in a project with a lid)
    probe_space = types.SimpleNamespace(solid={(0, 0): merge(solid)}, has_lid=has_lid, clear=0.0)
    gaps = Space.gaps(probe_space, (0, 0), 0.0)
    need = 2 * (r + clear)
    if not gaps:
        print("gaps: none. There is no open stretch with a base part below" + (" and the lid above" if has_lid else "") +
              ", so no wire can run here.")
        return 1
    for lo, hi in gaps:
        tall = "open above" if hi == np.inf else f"{hi - lo:.2f} mm tall"
        fits = hi - lo >= need
        print(f"gap: z {lo:.2f} to {'above' if hi == np.inf else f'{hi:.2f}'} ({tall}), "
              f"{'a wire fits' if fits else f'too low for a {2 * r:.2f} mm wire (needs {need:.2f})'}")
    fit = [g for g in gaps if g[1] - g[0] >= need]
    if not fit:
        print(f"floor: none. No gap here is {need:.2f} mm tall, so a {2 * r:.2f} mm wire cannot run on this line.")
        return 1
    floor = fit[0][0]
    pad = floor + r + clear
    print(f"floor: z {floor:.2f} mm (top of the solid under the first gap a wire fits in)")
    print(f"pad: z {pad:.2f} mm = floor + wire radius {r:.2f} + clearance {clear:.2f}; world point "
          f"[{fmt(rot.T @ (x, y, pad))}] (use this as a pad's \"at\" for a pin on this floor)")
    return router_view(p, meshes, x, y, pad)


def router_view(p, meshes, x, y, pad):
    """What the router itself sees at the nearest grid spot: its floor and ceiling maps are spread by the wire's
    own width, so near a wall or a board edge it may have no room where the bare line above has a gap.
    Built by space(), as setup() builds it."""
    from . import space
    sp = space(p, [m for _, m, _ in meshes])
    i, j = sp.cell(x, y)
    if not (0 <= i < sp.nx and 0 <= j < sp.ny):
        print("WARNING router: this spot is outside the routing grid (beyond the base parts), so no wire runs here.")
        return 1
    sx, sy = sp.xy(i, j)
    open_ = [(float(sp.floor[k, i, j]), float(sp.ceil[k, i, j])) for k in range(sp.floor.shape[0]) if sp.inside[k, i, j]]
    if not open_:
        print(f"WARNING router: at its nearest grid spot (x {sx:.2f} y {sy:.2f}) the router has NO room for this wire: "
              f"a wall, edge or part lies within wire radius + clearance, or the lid is not over it. Pick a spot "
              f"further from edges, or a thinner wire.")
        return 1
    for lo, hi in open_:
        print(f"router: at grid spot x {sx:.2f} y {sy:.2f} a wire centre may sit from z {lo:.2f} to "
              f"{'above' if hi == np.inf else f'{hi:.2f}'}")
    if min(lo for lo, _ in open_) > pad + 1e-6:
        print(f"WARNING router: its lowest wire centre here (z {min(lo for lo, _ in open_):.2f}) is above the pad "
              f"(z {pad:.2f}): something higher lies within the wire's width of this spot. Move the pad away from it.")
    return 0


HELP = {
    "inspect": """python -m wire_anything inspect FILE... [--up x|y|z|-x|-y|-z] [--scale K]
A 3D file (STL, OBJ, 3MF, GLB, STEP; STEP is read in mm): its bounds and size in mm, a units guess, its separate
bodies (named bodies of an assembly, or connected pieces of one mesh) with bounds, triangles and watertight yes/no,
its flat levels: heights of faces within 1 degree of up (floors, post tops, ledges, rim), with area and extent, and
its slopes (faces 1 to 30 degrees from up, such as a tilted floor). All in model coordinates.
--up picks the direction counted as up (default z). --scale K multiplies the model first (use 1000 for metres).
A project.json: every part with its side and bounds after scale and move, each file part's flat levels, whether each
lid sits over the base (and above its floor) or beside it, and the boards' footprints.""",
    "split": """python -m wire_anything split FILE OUT_DIR [--scale K]
Writes one STL per body: each named body of an assembly (STEP, GLB, 3MF), or each connected piece of one mesh. A STEP
file is converted to mm; any other file keeps its own units. --scale K multiplies every body by K. If the result looks
like metres (under 2 across), it says so: rerun with --scale 1000, and then put no "scale" on the pieces. Existing files are never overwritten (a number is added). Prints a table: file,
name, bounds, watertight. Then use the bodies you need as parts, each with its own side.""",
    "probe": """python -m wire_anything probe project.json X Y
python -m wire_anything probe project.json --world X Y Z
Follows the line through (X, Y) along the project's base_normal and prints each part it crosses (side, solid
spans), the open gaps where a wire may run (above a base part, below the lid if there is one), and the pad height
for a pin on the first floor a wire fits on there: floor + wire radius + clearance_mm. Then what the router itself
sees at the nearest grid spot, where the wire's own width counts: near a wall it may have no room. X, Y and heights
are in the base's own frame: the model turned so base_normal points up; the first line says which world axes those
are. With base_normal [0, 0, 1] (the default) that is the model's own x, y, z. --world X Y Z takes a model point
instead (for example a pin's position); only its position across the base counts.""",
}


def main(argv):
    cmd, args = argv[0], list(argv[1:])
    if not args or "-h" in args or "--help" in args:
        print(HELP[cmd])
        return 0 if args else 2
    try:
        if cmd == "inspect":
            up = (0, 0, 1)
            if "--up" in args:
                k = args.index("--up")
                if k + 1 >= len(args) or args[k + 1] not in UPS:
                    print(HELP[cmd])
                    return 2
                up = UPS[args[k + 1]]
                del args[k:k + 2]
            scale = 1.0
            if "--scale" in args:
                k = args.index("--scale")
                try:
                    scale = float(args[k + 1])
                    assert scale > 0
                except (IndexError, ValueError, AssertionError):
                    print("--scale takes a number above 0")
                    return 2
                del args[k:k + 2]
            if not args:
                print(HELP[cmd])
                return 2
            code = 0
            for k, f in enumerate(args):
                if k:
                    print()
                code = max(code, inspect_project(f) if f.lower().endswith(".json") else inspect_file(f, up, scale))
            return code
        if cmd == "split":
            scale = 1.0
            if "--scale" in args:
                k = args.index("--scale")
                try:
                    scale = float(args[k + 1])
                    assert scale > 0
                except (IndexError, ValueError, AssertionError):
                    print("--scale takes a number above 0")
                    return 2
                del args[k:k + 2]
            if len(args) != 2:
                print(HELP[cmd])
                return 2
            return split(args[0], args[1], scale)
        if cmd == "probe":
            world = "--world" in args
            if world:
                args.remove("--world")
            if len(args) != (4 if world else 3):
                print(HELP[cmd])
                return 2
            try:
                xyz = [float(a) for a in args[1:]]
            except ValueError:
                print("X, Y (and Z with --world) must be numbers (mm)")
                return 2
            if world:
                from . import load_project
                rot = frame_for(load_project(args[0], netlist_file=False).get("base_normal", (0, 0, 1)))
                xyz = list(rot @ xyz)[:2]
            return probe(args[0], *xyz)
    except (OSError, ValueError, NotImplementedError) as e:      # NotImplementedError: trimesh can't read the type
        print(f"ERROR: {e}")
        return 2
    print(HELP.get(cmd, __doc__))
    return 2


def split(path, out_dir, scale=1.0):
    found, kind = bodies(path, scale)
    os.makedirs(out_dir, exist_ok=True)
    units = "in mm (STEP converted)" if is_step(path) else "in the file's own units (only STEP is converted)"
    print(f"split: {len(found)} {'bodies' if kind == 'assembly' else 'pieces' if kind == 'pieces' else 'body'} "
          f"from {path}, {units}{f', times {scale:g}' if scale != 1 else ''}")
    size = trimesh.util.concatenate([m for _, m in found]).extents
    nd = 5 if metres(size) else 2
    if nd == 5:
        print(f"WARNING units: the result is only {float(max(size)):.4g} across at its largest, so it looks like "
              f"metres: rerun with --scale {1000 * scale:g} (and put no scale on the pieces)")
    table = csv.writer(sys.stdout, lineterminator="\n")
    table.writerow(["file", "name", "bounds", "watertight"])
    used = set()
    for name, m in found:
        base = os.path.splitext(name)[0] if kind == "mesh" else name     # a lone mesh is named by its file: no .stl.stl
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "body"
        data = m.export(file_type="stl")
        for n in range(1, 10000):
            fname = f"{stem}.stl" if n == 1 else f"{stem}_{n}.stl"
            if fname in used:
                continue
            try:
                with open(os.path.join(out_dir, fname), "xb") as f:      # never overwrite a file already there
                    f.write(data)
                break
            except FileExistsError:
                continue
        used.add(fname)
        table.writerow([os.path.join(out_dir, fname), name, box(m.bounds, nd), "yes" if m.is_watertight else "no"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
