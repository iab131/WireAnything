"""The space wires may use, as height maps on a grid, in levels.

Wires lie against a base (a frame, a board, a breadboard) and must stay under an optional lid (a shell, a cover).
Everything is turned so the base's normal points up (+z). Over each grid spot, a vertical line through the parts
enters and leaves solid material; the open stretches between are gaps. Usually a spot has one usable gap: from the
highest base-side part to the lowest lid-side part, the floor and ceiling. Where a part overhangs (a board on
standoffs, a shelf with a hole, a wall with a window) a spot has several gaps, one above the other: levels. Every
height map is an array [level, i, j], with level 0 the lowest; a wire moves to a neighbour's level wherever their
heights overlap (past a board's edge, through a hole). Spots with one usable gap use the plain two-map arrays
(identical to a single-level router); only spots near several gaps are worked out gap by gap.
"""
import contextlib
import ctypes
import copy
import math
import os
import sys

import numpy as np
import trimesh


def frame_for(normal):
    """A rotation that turns `normal` into +z (rows are the new x, y, z axes)."""
    n = np.asarray(normal, float)
    n /= np.linalg.norm(n)
    a = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
    x = a - (a @ n) * n                                                # the model's x, flattened onto the base
    x /= np.linalg.norm(x)
    return np.array([x, np.cross(n, x), n])


def load_mesh(path):
    """Any mesh trimesh reads (STL, OBJ, PLY, 3MF, GLB; STEP with cascadio installed), as one mesh, in the file's
    units except STEP: cascadio hands STEP over in metres, so it is turned back into mm. Vertices are merged so a
    closed solid reads as watertight."""
    with quiet_step(path):
        m = trimesh.load(path, force="mesh")
    if not isinstance(m, trimesh.Trimesh) or not len(m.faces):
        raise ValueError(f"{path}: no triangles")
    m.merge_vertices(merge_tex=True, merge_norm=True)       # seams (STEP faces, GLB normals) would read as open edges
    if is_step(path):
        m.apply_scale(1000.0)
    return m


def is_step(path):
    return str(path).lower().endswith((".step", ".stp"))


@contextlib.contextmanager
def quiet_step(path):
    """OpenCascade (under cascadio) prints notes on stdout while it reads STEP; send them to stderr instead, so the
    command's own output stays clean for whoever reads it."""
    if not is_step(path):
        yield
        return
    sys.stdout.flush()
    keep = os.dup(1)
    os.dup2(2, 1)
    try:
        yield
    finally:
        try:
            ctypes.CDLL(None).fflush(None)                  # C's own stdout buffer, written before fd 1 goes back
        except (OSError, AttributeError):
            pass
        os.dup2(keep, 1)
        os.close(keep)


def part_mesh(part):
    """A project part's mesh: built in memory (a library board) or read from its file. A file part's "scale" (a
    number or [sx, sy, sz]) and then "move" ([dx, dy, dz] mm) apply here, to a freshly read mesh each time, so every
    user of the part sees it placed the same way and nothing is scaled twice."""
    if "mesh" in part:
        return part["mesh"]
    if "box" in part:                                       # a plain block: {"box": [[x0, y0, z0], [x1, y1, z1]]}
        return trimesh.creation.box(bounds=part["box"])
    m = load_mesh(part["file"])
    if "scale" in part:
        m.apply_transform(np.diag(list(np.broadcast_to(np.asarray(part["scale"], float), 3)) + [1.0]))
    if "move" in part:
        m.apply_translation(part["move"])
    return m


def hits(tris, x0, y0, step, nx, ny):
    """Every place the triangles cross the vertical line through each spot centre: (i, j, z) arrays."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    det = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
    keep = np.abs(det) > 1e-12
    a, b, c, det = a[keep], b[keep], c[keep], det[keep]
    lo = np.clip(np.floor((np.minimum(np.minimum(a, b), c)[:, :2] - (x0, y0)) / step).astype(int), 0, (nx - 1, ny - 1))
    hi = np.clip(np.ceil((np.maximum(np.maximum(a, b), c)[:, :2] - (x0, y0)) / step).astype(int), 0, (nx - 1, ny - 1))
    w, h = hi[:, 0] - lo[:, 0] + 1, hi[:, 1] - lo[:, 1] + 1
    n = w * h
    out = []
    for start in range(0, len(n), 20000):
        s = slice(start, start + 20000)
        t = np.repeat(np.arange(len(n))[s], n[s])
        k = np.arange(n[s].sum()) - np.repeat(np.cumsum(n[s]) - n[s], n[s])
        i, j = lo[t, 0] + k % w[t], lo[t, 1] + k // w[t]
        px, py = x0 + i * step, y0 + j * step
        l1 = ((b[t, 1] - c[t, 1]) * (px - c[t, 0]) + (c[t, 0] - b[t, 0]) * (py - c[t, 1])) / det[t]
        l2 = ((c[t, 1] - a[t, 1]) * (px - c[t, 0]) + (a[t, 0] - c[t, 0]) * (py - c[t, 1])) / det[t]
        l3 = 1 - l1 - l2
        ins = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
        out.append((i[ins], j[ins], (l1 * a[t, 2] + l2 * b[t, 2] + l3 * c[t, 2])[ins]))
    if not out:
        return np.zeros(0, int), np.zeros(0, int), np.zeros(0)
    return tuple(np.concatenate([o[q] for o in out]) for q in range(3))


def spans(mesh_hits, closed, side):
    """Solid stretches per spot {(i, j): [(lo, hi)]} from the crossings: a closed (watertight) mesh is solid between
    each pair of crossings. A mesh that isn't closed, or a spot crossed an odd number of times, falls back to the
    plain rule: a base part is solid from far below up to its top, a lid part from its bottom up."""
    i, j, z = mesh_hits
    out = {}
    if not len(z):
        return out
    order = np.lexsort((z, j, i))
    i, j, z = i[order], j[order], z[order]
    key = i.astype(np.int64) * 1_000_003 + j
    cut = np.flatnonzero(np.r_[True, key[1:] != key[:-1], True])
    for a, b in zip(cut[:-1], cut[1:]):
        zs = z[a:b]
        zs = zs[np.r_[True, np.diff(zs) > 1e-6]]               # one crossing per surface (shared edges hit twice)
        if closed and len(zs) % 2 == 0:
            out[(int(i[a]), int(j[a]))] = [(float(zs[k]), float(zs[k + 1])) for k in range(0, len(zs), 2)]
        else:
            out[(int(i[a]), int(j[a]))] = [(-np.inf, float(zs[-1]))] if side == "base" else [(float(zs[0]), np.inf)]
    return out


def raster(tris, x0, y0, step, nx, ny, top):
    """The highest (top=True) or lowest z of the triangles over each grid spot centre; NaN where none.
    Exact for each triangle that covers a spot centre; edge-on (vertical) triangles add nothing."""
    out = np.full((nx, ny), -np.inf if top else np.inf)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    det = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
    keep = np.abs(det) > 1e-12
    a, b, c, det = a[keep], b[keep], c[keep], det[keep]
    lo = np.floor((np.minimum(np.minimum(a, b), c)[:, :2] - (x0, y0)) / step).astype(int)
    hi = np.ceil((np.maximum(np.maximum(a, b), c)[:, :2] - (x0, y0)) / step).astype(int)
    lo = np.clip(lo, 0, (nx - 1, ny - 1))
    hi = np.clip(hi, 0, (nx - 1, ny - 1))
    w, h = hi[:, 0] - lo[:, 0] + 1, hi[:, 1] - lo[:, 1] + 1
    n = w * h
    for start in range(0, len(n), 20000):                              # chunks: big meshes stay within memory
        s = slice(start, start + 20000)
        t = np.repeat(np.arange(len(n))[s], n[s])
        k = np.arange(n[s].sum()) - np.repeat(np.cumsum(n[s]) - n[s], n[s])
        i = lo[t, 0] + k % w[t]
        j = lo[t, 1] + k // w[t]
        px, py = x0 + i * step, y0 + j * step
        l1 = ((b[t, 1] - c[t, 1]) * (px - c[t, 0]) + (c[t, 0] - b[t, 0]) * (py - c[t, 1])) / det[t]
        l2 = ((c[t, 1] - a[t, 1]) * (px - c[t, 0]) + (a[t, 0] - c[t, 0]) * (py - c[t, 1])) / det[t]
        l3 = 1 - l1 - l2
        inside = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
        z = l1 * a[t, 2] + l2 * b[t, 2] + l3 * c[t, 2]
        (np.maximum if top else np.minimum).at(out, (i[inside], j[inside]), z[inside])
    out[np.isinf(out)] = np.nan
    return out


def merge(spans_):
    """Overlapping or touching (lo, hi, side) stretches joined; the side of a joined stretch is "lid" if any part of
    it is, so a lid stays a lid."""
    out = []
    for lo, hi, side in sorted(spans_, key=lambda s: s[0]):
        if out and lo <= out[-1][1] + 1e-6:
            a, b, s = out[-1]
            out[-1] = (a, max(b, hi), "lid" if "lid" in (s, side) else s)
        else:
            out.append((lo, hi, side))
    return out


def spread(f, r_cells, top):
    """Each spot takes the highest (top) or lowest value within r_cells: room for the wire's own width."""
    out = f.copy()
    r = int(math.ceil(r_cells))
    for di in range(-r, r + 1):
        for dj in range(-r, r + 1):
            if di * di + dj * dj > r_cells * r_cells + 1e-9:
                continue
            s = np.full_like(f, np.nan)
            s[max(di, 0):f.shape[0] + min(di, 0), max(dj, 0):f.shape[1] + min(dj, 0)] = \
                f[max(-di, 0):f.shape[0] + min(-di, 0), max(-dj, 0):f.shape[1] + min(-dj, 0)]
            out = np.fmax(out, s) if top else np.fmin(out, s)
    return out


class Space:
    """The grid: floor and ceiling over each spot, in the turned frame (base normal = +z)."""

    def __init__(self, parts, normal=(0, 0, 1), step=0.5, wire_r=0.25, clearance=0.05, margin=2.0, anchor=None,
                 level_r=None):
        """parts: [(name, trimesh mesh, 'base' | 'lid')] in model coordinates. anchor: a model point that falls
        exactly on a grid spot (a pad: on a breadboard every hole then lands on the grid). level_r: the thinnest
        wire's radius; levels are laid out for it, so a level means the same gap for every wire size."""
        self.rot = frame_for(normal)
        self.step, self.r, self.clear = step, wire_r, clearance
        self.r0 = min(level_r or wire_r, wire_r)
        turned = [(n, m.vertices @ self.rot.T, m.faces, side) for n, m, side in parts]
        allv = np.vstack([v for _, v, _, s in turned if s == "base"])
        lo, hi = allv[:, :2].min(0) - margin, allv[:, :2].max(0) + margin
        if anchor is not None:
            at = (self.rot @ np.asarray(anchor, float))[:2]
            lo = at - np.ceil((at - lo) / step) * step
        self.x0, self.y0 = lo
        self.nx, self.ny = (np.ceil((hi - lo) / step).astype(int) + 1)
        self.parts = {}
        floor = np.full((self.nx, self.ny), np.nan)
        ceil = np.full((self.nx, self.ny), np.nan)
        solid = {}                                             # spot -> [(lo, hi, side)] from every part
        for (name, v, f, side), (_, mesh, _) in zip(turned, parts):
            if side not in ("base", "lid"):
                raise ValueError(f"part {name}: side must be 'base' or 'lid', not {side!r}")
            tris = v[f]
            hs = hits(tris, self.x0, self.y0, step, self.nx, self.ny)
            if len(hs[2]):
                h = np.full((self.nx, self.ny), -np.inf if side == "base" else np.inf)
                (np.maximum if side == "base" else np.minimum).at(h, (hs[0], hs[1]), hs[2])
                h[np.isinf(h)] = np.nan
            else:
                h = np.full((self.nx, self.ny), np.nan)
            if side == "base":
                floor = np.fmax(floor, h)
            else:
                ceil = np.fmin(ceil, h)
            self.parts[name] = (side, h)
            for c, sp_ in spans(hs, bool(getattr(mesh, "is_watertight", False)), side).items():
                solid.setdefault(c, []).extend((lo, hi, side) for lo, hi in sp_)
        self.has_lid = any(s == "lid" for _, _, _, s in turned)
        self.raw_floor, self.raw_ceil = floor, ceil
        self.solid = {c: merge(v) for c, v in solid.items()}
        self.views = {}
        self.multi = self.levelled(self.r0)                    # spots with more than one usable gap, or none at all
        self.floor, self.ceil, self.inside = self.fields(wire_r)

    def gaps(self, c, r):
        """The usable gaps of spot c for a wire of radius r: open stretches with solid below and, in a project with a
        lid, a lid-side part above; tall enough for the wire."""
        out, below = [], -np.inf
        sol = self.solid.get(c, [])
        for k, (lo, hi, side) in enumerate(sol + [(np.inf, np.inf, None)]):
            if below > -np.inf and lo - below >= 2 * (r + self.clear):
                if not self.has_lid or any(s == "lid" and l >= lo - 1e-9 for l, _, s in sol[k:]):
                    out.append((below, lo))
            below = max(below, hi)
        return out

    def levelled(self, r):
        """Spots that need levels: several usable gaps, or one that isn't simply floor to ceiling. Every other spot
        keeps the plain maps."""
        multi = set()
        for c in self.solid:
            g = self.gaps(c, r)
            if len(g) > 1:
                multi.add(c)
            elif len(g) == 1:
                f, h = self.raw_floor[c], self.raw_ceil[c]
                if not (abs(g[0][0] - f) < 1e-6 if not np.isnan(f) else False) or \
                        not (abs(g[0][1] - h) < 1e-6 if not np.isnan(h) else g[0][1] == np.inf):
                    multi.add(c)
        return multi

    def fields(self, r):
        """Floor, ceiling and open spots for a wire of radius r, as [level, i, j] arrays: its centre keeps r plus the
        clearance from every edge, so a thin wire can use gaps a thick one can't."""
        reach = (r + self.clear) / self.step
        floor = spread(self.raw_floor, reach, True) + r + self.clear   # lowest a wire's centre may sit
        ceil = spread(self.raw_ceil, reach, False) - r - self.clear    # highest
        inside = ~np.isnan(spread(self.raw_floor, reach, False))       # base under the whole wire
        if self.has_lid:
            inside &= ~np.isnan(spread(self.raw_ceil, reach, True))    # and inside the lid
        ceil = np.where(np.isnan(ceil), np.inf, ceil)
        floor = np.where(np.isnan(floor), -np.inf, floor)
        inside &= ceil >= floor
        if not self.multi:
            return floor[None], ceil[None], inside[None]
        m = int(math.ceil(reach))
        near = {(ci, cj) for i, j in self.multi for ci in range(i - m, i + m + 1) for cj in range(j - m, j + m + 1)
                if 0 <= ci < self.nx and 0 <= cj < self.ny}            # spots whose wire would reach a levelled one
        disk = [(di, dj) for di in range(-m, m + 1) for dj in range(-m, m + 1) if di * di + dj * dj <= reach * reach + 1e-9]
        m0 = int(math.ceil((self.r0 + self.clear) / self.step))
        disk0 = [(di, dj) for di in range(-m0, m0 + 1) for dj in range(-m0, m0 + 1)
                 if di * di + dj * dj <= ((self.r0 + self.clear) / self.step) ** 2 + 1e-9]
        found = {}
        for c in near:
            base = self.levels_at(c, self.r0, disk0)            # the level layout, the same for every wire size
            mine = base if abs(r - self.r0) < 1e-9 else self.levels_at(c, r, disk)
            found[c] = [max([q for q in mine if q[0] >= lo - 1e-6 and q[1] <= hi + 1e-6], default=None,
                            key=lambda q: q[1] - q[0]) for lo, hi in base]   # this size's share of each level
        L = max([1] + [len(v) for v in found.values()])
        F, C, I = np.full((L,) + floor.shape, -np.inf), np.full((L,) + floor.shape, np.inf), np.zeros((L,) + floor.shape, bool)
        F[0], C[0], I[0] = floor, ceil, inside
        for c, lv in found.items():
            I[(slice(None),) + c] = False
            for k, q in enumerate(lv):
                if q is not None:
                    F[k][c], C[k][c], I[k][c] = q[0], q[1], True
        return F, C, I

    def levels_at(self, c, r, disk):
        """The heights a wire's centre may take at spot c, as sorted (lo, hi): its own gaps, less every solid within
        the wire's reach grown by r plus the clearance; the wire needs solid below it, and a lid above it in a
        project with a lid, all across its width."""
        pad = r + self.clear
        block = []
        nbrs = [(c[0] + di, c[1] + dj) for di, dj in disk]
        for n in nbrs:
            block += [(lo - pad, hi + pad) for lo, hi, _ in self.solid.get(n, [])]
        block = merge([(lo, hi, None) for lo, hi in block])
        out = []
        for lo, hi in self.gaps(c, r):
            pieces = [(lo, hi)]
            for bl, bh, _ in block:
                pieces = [q for a, b in pieces for q in ((a, min(b, bl)), (max(a, bh), b)) if q[1] >= q[0]]
            for a, b in pieces:
                if all(0 <= n[0] < self.nx and 0 <= n[1] < self.ny and
                       any(l < b for l, _, _ in self.solid.get(n, [])) and
                       (not self.has_lid or any(s == "lid" and h_ > a for _, h_, s in self.solid.get(n, [])))
                       for n in nbrs):
                    out.append((a, b))
        return out

    def level_at(self, i, j, z, tol=0.02):
        """The level at spot (i, j) whose heights hold z, or None."""
        if not (0 <= i < self.nx and 0 <= j < self.ny):
            return None
        for k in range(self.floor.shape[0]):
            if self.inside[k, i, j] and self.floor[k, i, j] - tol <= z <= self.ceil[k, i, j] + tol:
                return k
        return None

    def solid_at(self, i, j, z):
        """Whether height z at spot (i, j) is inside a part (its centre line passes through solid material)."""
        return any(lo + 1e-6 < z < hi - 1e-6 for lo, hi, _ in self.solid.get((i, j), []))

    def at(self, r):
        """This space as a wire of radius r sees it: the same grid with that wire's floor, ceiling and open spots."""
        r = round(r, 4)
        if abs(r - self.r) < 1e-9:
            return self
        if r not in self.views:
            view = copy.copy(self)
            view.r = r
            view.floor, view.ceil, view.inside = view.fields(r)
            self.views[r] = view
        return self.views[r]

    def cell(self, x, y):
        return int(round((x - self.x0) / self.step)), int(round((y - self.y0) / self.step))

    def xy(self, *c):
        """A spot's centre; c is (i, j) or (level, i, j)."""
        return self.x0 + c[-2] * self.step, self.y0 + c[-1] * self.step

    def turn(self, p):
        """A model point into the turned frame."""
        return tuple(self.rot @ np.asarray(p, float))

    def back(self, p):
        """A turned point back into model coordinates."""
        return tuple(self.rot.T @ np.asarray(p, float))

    def turn_dir(self, d):
        """A model direction (2 or 3 numbers) into the turned frame's x, y."""
        d = np.asarray(list(d) + [0.0] * (3 - len(d)), float)
        return tuple((self.rot @ d)[:2])
