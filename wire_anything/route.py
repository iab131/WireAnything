"""Find a path for every wire in 3D: across the base and up or down along its normal, in layers.

Layers: heights along the base's normal (+z in the turned frame, see model.py) are cut into layers one wire
thickness apart, layer 0 lying on the base. A grid spot is (layer, i, j); it is open where that height is free space
(not inside a part, under the lid), and taken where another wire already lies. Wires on two neighbouring layers
never touch, so a wire passes another by going a layer up or down, or around it.

Paths: A* over the spots, one wire at a time. Across, a wire moves only in the mode's directions (8 for an
enclosure, 4 for a breadboard); up or down, it runs straight along the normal. Every bend costs extra, turning to go
up or down costs a bend, and every mm of height costs `climb_cost`, so a wire keeps one height and changes it only
where that saves more than it costs: to reach a pin at another height, or to pass over a part or another wire.
Lying right beside a wire costs a little less (beside a mate, a wire that starts and ends near this one, less
again), so wires form flat ribbons and bundles. After the first pass each wire is ripped up and routed again with
all the others in place (rip-up and reroute), so early wires also avoid the later ones.

Heights come straight from the layers: a wire's height is its layer's height, so it is flat wherever its layer is.
"""
import heapq
import math

import numpy as np

try:
    import wire_anything_core as CORE                       # search() compiled (core/, Rust); same paths, much faster
    if getattr(CORE, "VERSION", 1) < 3:
        CORE = None                                         # an old build, from before layers: rebuild core/
except ImportError:
    CORE = None                                         # not built: the pure-Python search below

# flags per spot (layer, i, j), worked out for one wire by Router.rules
FREE = 1    # the wire may be here
OWN = 2     # by its own pad
OVER = 4    # over a part
NEAR = 8    # right beside another wire, on the same layer (a ribbon)
PULL = 16   # right beside a mate (a bundle)
CROSS = 32  # over or under another wire (it lies in this column, on another layer)

DIRS8 = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
MODES = {
    # turn45/turn90: extra cost of a bend across, in mm of wire; two 45s cost more than one 90, so no zigzags.
    # zbend: extra cost of turning to go up or down, or back to across. climb_cost: per mm of height, up or down.
    # over_part: cost factor over a part (None: never). cross: cost of passing over or under another wire, once
    # (charged per mm in its column, spread over one wire width). hug: cost factor right beside a wire (ribbons). bundle: cost factor right beside a mate,
    # a wire that starts and ends near this one (see mates), so the two run together. high: cost factor per mm a
    # wire runs above the base, so it lies low and climbs only where it must. weight: above 1 the search is faster
    # and may return a path up to that many times the cheapest. together: route every wire at once and let them
    # negotiate for room (see negotiate) instead of one after another; rounds, share, share_grow, history: its
    # settings.
    "enclosure": dict(dirs=8, turn45=5.0, turn90=8.0, zbend=4.0, climb_cost=3.0, high=0.02, weight=3.0, over_part=1.6, cross=5.0, together=False, rounds=40, share=0.5,
                      share_grow=1.4, history=1.0,
                      hug=0.85, bundle=0.5, passes=3, stub=1.0, slack=10.0, round_to=5.0),
    # breadboard: square bends only, flat on the board, around chips, never over them; neat beats short
    "breadboard": dict(dirs=4, turn45=None, turn90=10.0, zbend=12.0, climb_cost=10.0, high=0.05, weight=3.0, over_part=None, cross=60.0, together=False, rounds=40, share=0.5,
                       share_grow=1.4, history=1.0,
                       hug=0.7, bundle=0.5, passes=3, stub=0.0, slack=0.0, round_to=2.54),
}
MAX_LAYERS = 400
# routing "2d": each wire lies as low as it can and rises only to pass over a wire or a part, or to reach a pin, then
# drops back. A stronger cost for running above the base does it; 0.5 got most of the lowering on the desk pet (mean
# height 2.3 mm lower than 3d) for about 20% more wire, while 2 or 5 added bends and bumps for little more.
ROUTING = {"3d": {}, "2d": {"high": 0.5}}


class NoRoute(Exception):
    pass


def mates(ends, share=0.2):
    """Wires that should run as a bundle: {id: {ids}} for pairs whose two ends each lie within `share` of the
    distance they span from the other wire's ends (either way round). ends: {id: (a, b)}, points."""
    out = {wid: set() for wid in ends}
    items = list(ends.items())
    for k, (u, (a, b)) in enumerate(items):
        for v, (c, d) in items[k + 1:]:
            reach = share * min(math.dist(a, b), math.dist(c, d))
            if max(math.dist(a, c), math.dist(b, d)) <= reach or \
                    max(math.dist(a, d), math.dist(b, c)) <= reach:
                out[u].add(v)
                out[v].add(u)
    return out


class Router:
    def __init__(self, space, pads, wires, mode="enclosure", ground=None, keepouts=(), **opts):
        """pads: {name: {"at": (x, y, z), "exit": (dx, dy) or None}} in model coordinates.
        wires: [{"id", "from", "to", ...}]; a wire may also have "via": [points it must pass, in order] and
        "locked": true with its "path" (model points) to keep that path. keepouts: [{"box": [corner, corner]}] in
        model coordinates: no wire runs over the box's outline seen from above, except at its own pins.
        opts: any MODES setting, to override the mode's, and routing: "3d" (the default: a wire takes whatever height
        pays) or "2d" (it lies as low as it can; see ROUTING)."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {sorted(MODES)}, not {mode!r}")
        routing = opts.pop("routing", "3d")
        if routing not in ROUTING:
            raise ValueError(f"routing must be one of {sorted(ROUTING)}, not {routing!r}")
        self.sp, self.mode, self.routing = space, mode, routing
        self.o = {**MODES[mode], **ROUTING[routing], **opts}
        self.dirs = DIRS8 if self.o["dirs"] == 8 else DIRS8[::2]
        self.turn_cost = {0: 0.0}
        nd = len(self.dirs)
        for t in range(1, nd // 2 + 1):
            ang = 360 / nd * t
            c = self.o["turn45"] if ang == 45 else self.o["turn90"] if ang == 90 else None
            if c is not None:
                self.turn_cost[t] = self.turn_cost[-t] = c
        sp = space
        fl = np.where(sp.inside[0], sp.floor[0], np.nan)
        # the base's own surface: the most common floor height; anything higher is a part a wire would climb onto
        if ground is None:
            vals = np.round(fl[~np.isnan(fl)] / 0.1) * 0.1
            u, cnt = np.unique(vals, return_counts=True)
            ground = float(u[cnt.argmax()])
        self.ground = ground
        self.over = sp.inside & (sp.floor > ground + 0.3)
        self.pads = {}
        for name, p in pads.items():
            at = sp.turn(p["at"])
            ex = p.get("exit")
            self.pads[name] = (at, self.snap(*sp.turn_dir(ex)) if ex is not None else None)
        self.radius = {w["id"]: float(w.get("diameter_mm", 2 * sp.r)) / 2 for w in wires}   # each wire's own size
        rmax = max(self.radius.values(), default=sp.r)
        self.joint = 0.6 + 2 * rmax + self.o["stub"]        # mm round its own pad where a wire may squeeze in
        self.dz = 2 * rmax + 0.1                            # mm between layers: wires a layer apart never touch
        # layer 0 lies on the base; the top layer clears every part, the lid's highest point and every pad
        tops = [float(np.max(sp.floor[sp.inside]))] if sp.inside.any() else [ground]
        tops += [at[2] for at, _ in self.pads.values()]
        if np.isfinite(sp.ceil[sp.inside]).any():
            tops.append(float(np.max(sp.ceil[sp.inside & np.isfinite(sp.ceil)])))
        self.K = min(MAX_LAYERS, int(math.ceil((max(tops) - ground) / self.dz)) + 4)
        keep = 2 * sp.r + 0.2                               # no wire runs over a joint that isn't its own
        self.keepout = {}                                   # column -> pads (x, y, z) whose joint covers it
        m = int(math.ceil(keep / sp.step))
        for at, _ in self.pads.values():
            i, j = sp.cell(at[0], at[1])
            for ci in range(i - m, i + m + 1):
                for cj in range(j - m, j + m + 1):
                    if math.dist(sp.xy(ci, cj), at[:2]) <= keep:
                        self.keepout.setdefault((ci, cj), set()).add((round(at[0], 2), round(at[1], 2), round(at[2], 2)))
        for w in wires:
            for end in (w["from"], w["to"]):
                if end not in self.pads:
                    raise ValueError(f"wire {w['id']}: no pad named {end!r}")
        self.wires = wires
        self.mates = mates({w["id"]: (self.pads[w["from"]][0], self.pads[w["to"]][0]) for w in wires})
        self.cells = {}                                     # wire id -> its path, as grid spots (layer, i, j)
        self.cover = {}                                     # wire id -> spots it takes, and spots beside it
        K = self.K
        self.used = np.zeros((K, sp.nx, sp.ny), np.int16)  # wires taking each spot
        self.near = np.zeros((K, sp.nx, sp.ny), np.int16)  # wires lying one lane over, on the same layer
        self.grids = {}                                     # wire radius -> (open, over a part, layer 0 height)
        self.boxes = []                                     # the columns under each keep-out box, on the grid
        for k in keepouts or ():
            lo, hi = k["box"]
            corners = [sp.turn((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
            (i0, j0), (i1, j1) = (sp.cell(min(c[0] for c in corners), min(c[1] for c in corners)),
                                  sp.cell(max(c[0] for c in corners), max(c[1] for c in corners)))
            self.boxes.append({(i, j) for i in range(max(i0, 0), min(i1, sp.nx - 1) + 1)
                               for j in range(max(j0, 0), min(j1, sp.ny - 1) + 1)})
        self.avoid = {}                                     # wire id -> spots where a check found it clashing
        self.share = None                                   # while negotiating: extra cost per mm at each spot, and
                                                            # other wires' spots are not closed but cost that
        self.zero = np.zeros((K, sp.nx, sp.ny), np.float32)
        self.rounds = []                                    # while negotiating: every wire's spots after each round

    def view(self, wid):
        """The space as this wire sees it (its own floor, ceiling and open spots, from its size)."""
        return self.sp.at(self.radius.get(wid, self.sp.r))

    def grid(self, wid):
        """The layers as wire wid sees them: (open [layer, i, j]: its centre fits at that layer's height there;
        over [layer, i, j]: open, and over a part; z0: the height of its layer 0, lying on the base)."""
        r = round(self.radius.get(wid, self.sp.r), 4)
        if r not in self.grids:
            sp = self.view(wid)
            # shortcut: the ground is rounded to 0.1 mm, so layer 0 sits up to 0.06 mm above it rather than in it
            z0 = self.ground + (r - self.sp.r) + 0.06
            z = (z0 + self.dz * np.arange(self.K))[:, None, None]
            opn = np.zeros((self.K, sp.nx, sp.ny), bool)
            ovr = np.zeros_like(opn)
            for m in range(sp.floor.shape[0]):
                hold = sp.inside[m] & (sp.floor[m] - 0.02 <= z) & (z <= sp.ceil[m] + 0.02)
                opn |= hold
                ovr |= hold & (sp.floor[m] > z0 + 0.3)
            self.grids[r] = (opn, ovr, z0)
        return self.grids[r]

    def layer(self, z, z0):
        """The layer nearest height z."""
        return min(self.K - 1, max(0, int(round((z - z0) / self.dz))))

    def snap(self, dx, dy):
        """The nearest allowed direction to (dx, dy), as an index into self.dirs."""
        a = math.degrees(math.atan2(dy, dx))
        return round(a / (360 / len(self.dirs))) % len(self.dirs)

    # ---- paths ----
    def end_cell(self, at, e):
        sp = self.sp
        if e is None or not self.o["stub"]:
            return sp.cell(at[0], at[1])
        dx, dy = self.dirs[e]
        n = math.hypot(dx, dy)
        return sp.cell(at[0] + dx / n * self.o["stub"], at[1] + dy / n * self.o["stub"])

    def rules(self, w, free_exits=False):
        """Where wire w may go and what each spot costs, as flags per spot [layer, i, j] (FREE, OWN, OVER, NEAR,
        PULL, CROSS; see the names at the top), and (start spot, goal spot, exit at start, exit at goal).
        Near its own pads (and stub ends), from a joint's reach below the pad's height up, and out of the parts (but
        out of a pin sunk in a part, within a joint's reach), a wire may squeeze in; elsewhere a spot is free if it is open, free of other wires, not by
        another wire's pad, not where a check found it clashing, not in a keep-out area, and not over a part where
        the mode forbids it."""
        sp, o = self.view(w["id"]), self.o
        opn, ovr, z0 = self.grid(w["id"])
        K, nx, ny = self.K, sp.nx, sp.ny
        (pa, ea), (pb, eb) = self.pads[w["from"]], self.pads[w["to"]]
        if free_exits or w["from"].split(".")[0] == w["to"].split(".")[0]:
            ea = eb = None                                  # a jumper across one part: any way out
        ca, cb = self.end_cell(pa, ea), self.end_cell(pb, eb)
        ka, kb = self.layer(pa[2], z0), self.layer(pb[2], z0)
        sa, sb = (ka, *ca), (kb, *cb)
        via = [n for n in (w["from"], w["to"]) if "#via" in n]   # a point to pass: no squeezing there, only its spot
        zone = (self.joint - o["stub"]) / sp.step
        mk = int(math.ceil(self.joint / self.dz))           # layers a joint reaches up and down
        m = int(zone) + 1
        near_own = {sa, sb}
        for name, k0, cols, at in ((w["from"], ka, (sp.cell(*pa[:2]), ca), pa), (w["to"], kb, (sp.cell(*pb[:2]), cb), pb)):
            if name in via:
                continue
            sunk = sp.solid_at(*cols[0], at[2])             # a pin inside its part: the wire comes out through it
            for q in cols:
                for di in range(-m, m + 1):
                    for dj in range(-m, m + 1):
                        if math.hypot(di, dj) <= zone:
                            c = (q[0] + di, q[1] + dj)
                            # squeezing past an edge is fine, and up out of a pocket to where there is room;
                            # through a part only out of a pin sunk in it, at the pin or its stub end
                            near_own.update((k, *c) for k in range(max(0, k0 - mk), K)
                                            if not sp.solid_at(*c, z0 + k * self.dz)
                                            or (sunk and c in cols and k <= k0 + mk))
        mine = {(round(p[0], 2), round(p[1], 2)) for p in (pa, pb)}
        foreign = set()                                     # spots by another wire's pad, around its height
        for c, ats in self.keepout.items():
            for at in ats:
                if at[:2] not in mine:
                    k0 = self.layer(at[2], z0)
                    foreign.update((k, *c) for k in range(max(0, k0 - mk), min(K, k0 + mk + 1)))

        def mask(spots):
            out = np.zeros((K, nx, ny), bool)
            a = np.array([v for v in spots if 0 <= v[0] < K and 0 <= v[1] < nx and 0 <= v[2] < ny], int).reshape(-1, 3)
            out[tuple(a.T)] = True
            return out
        own = mask(near_own)
        taken = self.used > 0
        bad = (taken if self.share is None else np.zeros_like(taken)) | mask(foreign) | mask(self.avoid.get(w["id"], ()))
        blocked = self.blocked_for(w)
        if blocked:
            cols = np.zeros((nx, ny), bool)
            ij = np.array(sorted(blocked), int).reshape(-1, 2)
            cols[ij[:, 0], ij[:, 1]] = True
            bad |= cols[None]
        if o["over_part"] is None:
            bad |= ovr
        flags = ((own | (opn & ~bad)) * FREE + own * OWN + (ovr & ~own) * OVER + (self.near > 0) * NEAR
                 + (mask(self.pull(w)) & ~taken) * PULL + (taken.any(0) & ~own) * CROSS).astype(np.uint8)
        return flags, sa, sb, ea, eb

    def passable(self, flags):
        """ok(spot): whether a wire may be at that spot, from its flags."""
        K, nx, ny = flags.shape

        def ok(v):
            return 0 <= v[0] < K and 0 <= v[1] < nx and 0 <= v[2] < ny and bool(flags[v] & FREE)
        return ok

    def blocked_for(self, w):
        """The keep-out columns wire w must stay out of: every box except one that holds one of its own ends."""
        ends = {self.sp.cell(*self.pads[n][0][:2]) for n in (w["from"], w["to"])}
        return set().union(*(b for b in self.boxes if not b & ends))

    def path(self, w, free_exits=False):
        """The cheapest path for wire w, as spots (layer, i, j), given every other wire already placed."""
        sp, o = self.view(w["id"]), self.o
        flags, sa, sb, ea, eb = self.rules(w, free_exits)
        args = (sa, sb, -1 if ea is None else ea, -1 if eb is None else eb, self.dirs,
                [math.hypot(*d) * sp.step for d in self.dirs], list(self.turn_cost.items()), sp.step,
                o["over_part"] or 1.0, o["hug"], o["bundle"], o["cross"] / (2 * (sp.r + self.sp.r)), o["high"] * self.dz,
                o["climb_cost"] * self.dz, o["zbend"], o["weight"], self.dz)
        res = (CORE.path if CORE else search)(flags, self.zero if self.share is None else self.share, *args)
        if res is None:
            raise NoRoute(f"wire {w['id']}: no way from {w['from']} to {w['to']}")
        return res

    def pull(self, w):
        """The spots right beside wire w's mates laid already (see mates): there a step costs `bundle`, not `hug`."""
        return set().union(*(self.cover[m][1] for m in self.mates.get(w["id"], ()) if m in self.cover))

    def best(self, w, free_exits=False):
        """A wire's path: the cheapest one, then cleaned up (straighten). A locked wire keeps its own path; a wire
        with points to pass goes from one to the next."""
        if self.kept(w):
            return self.traced(w)
        if w.get("via"):
            # shortcut: each point is a stand-in pad, so near it a wire may squeeze like at a pin; fine for points in
            # open space, upgrade to a plain goal spot if points near other wires start to matter
            names = [w["from"]] + [f"{w['id']}#via{k}" for k in range(len(w["via"]))] + [w["to"]]
            for name, at in zip(names[1:-1], w["via"]):
                self.pads[name] = (self.sp.turn(at), None)
            try:
                cells = []
                for a, b in zip(names, names[1:]):
                    leg = self.best({**w, "from": a, "to": b, "via": []}, free_exits)
                    cells += leg[1:] if cells and leg[0] == cells[-1] else leg
                return cells
            finally:
                for name in names[1:-1]:                    # stand-ins only while routing: never in the outputs
                    self.pads.pop(name, None)
        cells, _ = self.path(w, free_exits)
        return self.straighten(w, cells, free_exits) if self.o.get("straighten", True) else cells

    def kept(self, w):
        """A locked wire's own path, turned like the space; None if it isn't locked, or a pin it ends on has moved
        since (then it is routed again)."""
        if not (w.get("locked") and w.get("path")):
            return None
        pts = [self.sp.turn(p) for p in w["path"]]
        ends = (self.pads[w["from"]][0], self.pads[w["to"]][0])
        if not all(math.dist(q, e) < 0.5 for q, e in zip((pts[0], pts[-1]), ends)):
            return None
        blocked = self.blocked_for(w)                       # a keep-out box drawn over it since: route it again
        for a, b in zip(pts, pts[1:]):
            n = max(1, int(math.dist(a[:2], b[:2]) / (self.sp.step / 2)))
            if any(self.sp.cell(a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n) in blocked for t in range(n + 1)):
                return None
        return pts

    def traced(self, w):
        """A locked wire's own path as spots, on the layer of its height at each point, stepping one layer at a time
        so it is taken at every height it passes: the others go round or over it."""
        sp, cells = self.sp, []
        z0 = self.grid(w["id"])[2]
        pts = self.kept(w)
        for a, b in zip(pts, pts[1:]):
            n = max(1, int(math.dist(a, b) / (sp.step / 2)))
            for t in range(n + 1):
                x, y, z = (a[q] + (b[q] - a[q]) * t / n for q in range(3))
                c = (self.layer(z, z0), *sp.cell(x, y))
                while cells and cells[-1][0] != c[0]:       # up or down one layer at a time, in the column it was in
                    p = cells[-1]
                    cells.append((p[0] + (1 if c[0] > p[0] else -1), p[1], p[2]))
                if not cells or c != cells[-1]:
                    cells.append(c)
        return cells

    def straighten(self, w, cells, free_exits=False):
        """Clean up a path: wherever the stretch between two of its corners on one layer can be one straight run,
        or one bend, on that layer and in the mode's directions, take it, if that leaves fewer bends (going up or
        down counts as a bend), adds at most 3% to the length, runs over parts no more than before, and every spot
        obeys the same rules as the search. So a wire that went up and back down for nothing runs flat."""
        sp = self.sp
        flags, _, _, ea, eb = self.rules(w, free_exits)
        ok = self.passable(flags)
        _, ovr, _ = self.grid(w["id"])
        nd, half = len(self.dirs), len(self.dirs) // 2
        index = {d: k for k, d in enumerate(self.dirs)}

        def direction(a, b):
            """The way from a to b: a direction index across, 'up'/'down' along the normal, else None."""
            if a[1:] == b[1:]:
                return "up" if b[0] > a[0] else "down" if b[0] < a[0] else None
            dx, dy = b[-2] - a[-2], b[-1] - a[-1]
            g = max(abs(dx), abs(dy))
            return index.get((dx // g if dx else 0, dy // g if dy else 0)) if dx == 0 or dy == 0 or abs(dx) == abs(dy) else None

        def run(a, d, n):
            di, dj = self.dirs[d]
            return [(a[0], a[1] + di * k, a[2] + dj * k) for k in range(1, n + 1)]

        def links(a, b):
            """Ways from a to b on a's layer with at most one bend, as the spots after a, up to and including b."""
            if a[0] != b[0] or a[1:] == b[1:]:
                return []
            d = direction(a, b)
            if isinstance(d, int):
                return [run(a, d, max(abs(b[-2] - a[-2]), abs(b[-1] - a[-1])))]
            dx, dy = b[-2] - a[-2], b[-1] - a[-1]
            sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
            if nd == 4:
                legs = [((sx, 0), abs(dx), (0, sy), abs(dy)), ((0, sy), abs(dy), (sx, 0), abs(dx))]
            else:
                k = min(abs(dx), abs(dy))
                rest = (sx, 0) if abs(dx) > abs(dy) else (0, sy)
                legs = [((sx, sy), k, rest, abs(abs(dx) - abs(dy))), (rest, abs(abs(dx) - abs(dy)), (sx, sy), k)]
            out = []
            for d1, n1, d2, n2 in legs:
                first = run(a, index[d1], n1)
                out.append(first + run(first[-1] if first else a, index[d2], n2))
            return out

        def score(path):
            ds = [direction(path[k], path[k + 1]) for k in range(len(path) - 1)]
            bends = sum(ds[k] != ds[k + 1] for k in range(len(ds) - 1))
            if ds and ea is not None and ds[0] != ea:
                bends += 1
            if ds and eb is not None and ds[-1] != (eb + half) % nd:
                bends += 1
            length = sum(math.dist(path[k - 1], path[k]) for k in range(1, len(path)))   # grid units; a ratio
            over = sum(bool(ovr[v]) for v in path)
            return bends, length, over

        def legal(path, lo, hi):
            for k in range(max(lo, 1), min(hi, len(path) - 1) + 1):
                u, v = path[k - 1], path[k]
                if not ok(v):
                    return False
                di, dj = v[-2] - u[-2], v[-1] - u[-1]
                if di and dj and not (ok((u[0], u[1] + di, u[2])) and ok((u[0], u[1], u[2] + dj))):
                    return False                            # no cutting a corner past something
            return True

        cur = score(cells)
        changed = True
        while changed:
            changed = False
            corners = [0] + [k for k in range(1, len(cells) - 1)
                             if direction(cells[k - 1], cells[k]) != direction(cells[k], cells[k + 1])] + [len(cells) - 1]
            for i in range(len(corners) - 1):
                for j in range(len(corners) - 1, i + 1, -1):
                    a, b = corners[i], corners[j]
                    for link in links(cells[a], cells[b]):
                        new = cells[:a + 1] + link + cells[b + 1:]
                        if len(set(new)) != len(new):
                            continue                        # a loop back over itself
                        sc = score(new)
                        if (sc[0] < cur[0] and sc[1] <= cur[1] * 1.03 + 1e-9 and sc[2] <= cur[2]
                                and legal(new, a + 1, a + len(link))):
                            cells, cur, changed = new, sc, True
                            break
                    if changed:
                        break
                if changed:
                    break
        return cells

    def footprint(self, cells, r):
        """Spots a wire of radius r along cells takes (a typical wire centred there would touch it), and spots one
        lane over (up to 0.35 mm past touching, or the next grid spot on a coarser grid), on its own layer. A run up
        or down takes its column, and the columns it touches, on both layers."""
        sp = self.sp
        touch = r + sp.r
        lane = max(touch + 0.35, sp.step * 1.01)
        taken, beside = set(), set()
        m = int(math.ceil(lane / sp.step))
        for k in range(len(cells) - 1):
            ca, cb = cells[k], cells[k + 1]
            a, b = sp.xy(*ca), sp.xy(*cb)
            n = max(1, int(math.dist(a, b) / (sp.step / 2)))
            layers = {ca[0], cb[0]}
            for t in range(n + 1):
                x, y = a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n
                i, j = sp.cell(x, y)
                for ci in range(i - m, i + m + 1):
                    for cj in range(j - m, j + m + 1):
                        if not (0 <= ci < sp.nx and 0 <= cj < sp.ny):
                            continue
                        dd = math.dist(sp.xy(ci, cj), (x, y))
                        if dd < lane:
                            (taken if dd < touch - 0.01 else beside).update((L, ci, cj) for L in layers)
        return taken, beside - taken

    def place(self, wid, cells, sign=1):
        if sign > 0:
            self.cells[wid] = cells
            self.cover[wid] = self.footprint(cells, self.radius.get(wid, self.sp.r))
        for c in self.cover[wid][0]:
            self.used[c] += sign
        for c in self.cover[wid][1]:
            self.near[c] += sign
        if sign < 0:
            del self.cells[wid], self.cover[wid]

    def order(self):
        """Ground and power first (they run furthest and others fit around them), then the smallest box spanned by
        each wire's ends first: those wires have the fewest good ways."""
        def key(w):
            (pa, _), (pb, _) = self.pads[w["from"]], self.pads[w["to"]]
            ends = (w["from"] + " " + w["to"]).upper()
            power = w.get("colour") in ("red", "black") or any(s in ends for s in ("GND", "VCC", "VDD", "VIN"))
            return (not power, abs(pa[0] - pb[0]) * abs(pa[1] - pb[1]) + math.dist(pa[:2], pb[:2]))
        return sorted(self.wires, key=key)

    def route_all(self, log=print, progress=None):
        """Route every wire; returns the routed wires in routing order. A wire with no way at all is left out and
        listed in self.unrouted (why in self.why, its code in self.why_code), so one blocked wire doesn't stop the
        rest. progress, if given, is called after each wire: {"done", "total", "wire"}, plus "pass" (from 1) in the
        rip-up passes."""
        order = sorted(self.order(), key=lambda w: self.kept(w) is None)   # locked wires first: the rest go round them
        angled, self.unrouted, self.why, self.why_code = set(), [], {}, {}
        if self.o["together"]:
            return self.negotiate(order, angled, log, progress)
        for k, w in enumerate(order):
            if progress and k:                              # the wire before is done (routed or not)
                progress({"done": k, "total": len(order), "wire": order[k - 1]["id"]})
            try:
                cells = self.best(w)
            except NoRoute:
                try:
                    cells = self.best(w, free_exits=True)    # no room straight out of a pad: leave it any way
                except NoRoute:
                    self.unrouted.append(w["id"])
                    self.why_code[w["id"]], self.why[w["id"]] = self.diagnose(w)
                    log(f"no way for wire {w['id']} ({w['from']} -> {w['to']}): {self.why[w['id']]}")
                    continue
                angled.add(w["id"])
            self.place(w["id"], cells)
        if progress and order:
            progress({"done": len(order), "total": len(order), "wire": order[-1]["id"]})
        order = [w for w in order if w["id"] in self.cells]
        for p in range(self.o["passes"]):                  # rip up and reroute each wire, all others in place
            changed = 0
            for k, w in enumerate(order):
                old = self.cells[w["id"]]
                self.place(w["id"], old, -1)
                try:
                    cells = self.best(w, free_exits=w["id"] in angled)
                except NoRoute:
                    cells = old
                self.place(w["id"], cells)
                changed += cells != old
                if progress:
                    progress({"pass": p + 1, "done": k + 1, "total": len(order), "wire": w["id"]})
            log(f"reroute pass {p + 1}: {changed} wires moved")
            if not changed:
                break
        self.angled = angled
        return [w for w in self.order() if w["id"] in self.cells]

    def negotiate(self, order, angled, log=print, progress=None):
        """Route every wire at once (negotiated congestion, as chip routers do): each round every wire takes its
        cheapest path with the others in place, but may run where another wire is, at a cost per mm that grows each
        round (`share`, times `share_grow`), plus a lasting cost on spots fought over before (`history` more each
        round), so the wires settle who gets which room. Ends when no wire runs where another one is, or after
        `rounds`; then every wire still in another's way is routed again the usual way, around the others. Each
        round's paths are kept in self.rounds."""
        o, sp = self.o, self.sp
        history = np.zeros_like(self.zero)
        cost = o["share"]
        ends = {w["id"]: [self.pads[w["from"]][0][:2], self.pads[w["to"]][0][:2]] for w in order}
        clash = {}
        for n in range(o["rounds"]):
            for k, w in enumerate(order):
                if w["id"] in self.unrouted:
                    continue
                if w["id"] in self.cells:
                    self.place(w["id"], self.cells[w["id"]], -1)
                self.share = history + np.float32(cost) * (self.used > 0)
                try:
                    try:
                        cells = self.best(w, free_exits=w["id"] in angled)
                    except NoRoute:
                        cells = self.best(w, free_exits=True)    # no room straight out of a pad: leave it any way
                        angled.add(w["id"])
                except NoRoute:
                    self.unrouted.append(w["id"])
                    continue
                finally:
                    self.share = None
                self.place(w["id"], cells)
                if progress:
                    progress({"pass": n + 1, "done": k + 1, "total": len(order), "wire": w["id"]})
            clash = {}
            for wid, cells in list(self.cells.items()):    # spots of a wire inside another wire's room
                self.place(wid, cells, -1)
                bad = [c for c in cells if self.used[c] and
                       all(math.dist(sp.xy(*c), e) > self.joint for e in ends[wid])]
                self.place(wid, cells)
                if bad:
                    clash[wid] = bad
            self.rounds.append({wid: list(c) for wid, c in self.cells.items()})
            log(f"together, round {n + 1}: {len(clash)} wires run where another one is")
            if not clash:
                break
            for cells in clash.values():
                for c in cells:
                    history[c] += o["history"]
            cost *= o["share_grow"]
        for w in order:                                     # still in another's way: around the others, the usual way
            if w["id"] in clash:
                self.place(w["id"], self.cells[w["id"]], -1)
                try:
                    self.place(w["id"], self.best(w, free_exits=True))
                except NoRoute:
                    self.unrouted.append(w["id"])
        for wid in self.unrouted:
            w = next(x for x in order if x["id"] == wid)
            self.why_code[wid], self.why[wid] = self.diagnose(w)
            log(f"no way for wire {wid} ({w['from']} -> {w['to']}): {self.why[wid]}")
        self.angled = angled
        return [w for w in self.order() if w["id"] in self.cells]

    def diagnose(self, w):
        """Why wire w has no way: (code, plain words). Retries with one rule relaxed at a time and names the first
        one that lets it through. Codes: crowded, boxed_in, over_part, keepout_area, lid_before, else sealed."""
        o = self.o
        codes = {"room": "crowded", "keepout": "boxed_in", "over": "over_part", "boxes": "keepout_area",
                 "avoid": "lid_before"}
        tries = [("room", "other wires already fill every way between its pins: move parts apart, use thinner "
                          "wire, or route this wire first"),
                 ("keepout", "other pins block every way out: give its pin more space, or pick a pin nearer the edge"),
                 ("over", "the only way runs over a part, which this mode does not allow"),
                 ("boxes", "a keep-out area closes off every way between its pins (or its points to pass): move or "
                           "shrink the area"),
                 ("avoid", "the only ways were where it clashed with another wire before")]
        for what, reason in tries:
            saved = (self.used, self.keepout, o["over_part"], self.avoid, self.boxes)
            try:
                if what == "room":
                    self.used = np.zeros_like(self.used)
                elif what == "keepout":
                    self.keepout = {}
                elif what == "over" and o["over_part"] is None:
                    o["over_part"] = 1.0
                elif what == "avoid":
                    self.avoid = {}
                elif what == "boxes" and self.boxes:
                    self.boxes = []
                else:
                    continue
                self.best(w, free_exits=True)
                return codes[what], reason
            except NoRoute:
                pass
            finally:
                self.used, self.keepout, o["over_part"], self.avoid, self.boxes = saved
        return "sealed", "parts, walls or the lid close off every way between its pins: check the pins sit inside the open space"

    def settle(self, order, log=print, rounds=4):
        """Lay every wire, then run the checks. A wire that left its space or passes through a wire laid before it
        is rerouted around those spots, and all are laid again."""
        from . import check
        sp = self.sp
        pos = {w["id"]: i for i, w in enumerate(order)}
        ends = {w["id"]: (self.pads[w["from"]][0], self.pads[w["to"]][0]) for w in order}
        jumpers = {w["id"] for w in order if w["from"].split(".")[0] == w["to"].split(".")[0]}
        locked = {w["id"]: self.kept(w) is not None for w in order}
        for n in range(rounds + 1):
            out = self.lay(order)
            trouble = {}
            views = {w["id"]: self.view(w["id"]) for w in order}
            for wid, _, p in check.clearance(sp, out, ends, self.joint, jumpers, views):
                trouble.setdefault(wid, set()).add(p)
            for (a, b), p in check.overlaps(sp, out, ends, self.joint + 2.0, self.radius).items():
                later, other = (a, b) if pos[a] > pos[b] else (b, a)
                if any(math.dist(p[:2], e[:2]) <= self.joint + sp.step for e in ends[later]) or locked[later]:
                    later = other                           # at its own pin, or locked, it can't move: move the other
                trouble.setdefault(later, set()).add(p)
            movable = [w for w in order if w["id"] in trouble and not locked[w["id"]]]
            if not movable or n == rounds:
                return out
            moved = []
            for w in movable:
                z0 = self.grid(w["id"])[2]
                grow = set()
                for p in trouble[w["id"]]:
                    i, j = sp.cell(p[0], p[1])
                    f = (p[2] - z0) / self.dz
                    for k in {math.floor(f), math.ceil(f)}:  # the layers on either side of the clash
                        grow.update((k, i + di, j + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1))
                self.avoid.setdefault(w["id"], set()).update(grow)
                old = self.cells[w["id"]]
                self.place(w["id"], old, -1)
                try:
                    cells = self.best(w, free_exits=w["id"] in self.angled)
                except NoRoute:
                    cells = old
                self.place(w["id"], cells)
                if cells != old:
                    moved.append(w["id"])
            if moved:                                       # a wire with no other way keeps its path: no claim for it
                log(f"rerouted {', '.join(sorted(moved))} around a clash a check found (normal; the report says if "
                    "anything is left)")

    # ---- points ----
    def lay(self, order):
        """Each wire's points, in model-free turned coordinates: its spots at their layers' heights, from pad to pad.
        Each end is then straightened if the result still clears every other wire, laid before or after it."""
        sp = self.sp
        out, laid, where = {}, {}, {}
        for w in order:
            (pa, _), (pb, _) = self.pads[w["from"]], self.pads[w["to"]]
            if self.kept(w):                                # locked: exactly its own path
                full = self.kept(w)
            else:
                z0 = self.grid(w["id"])[2]
                pts = [(*sp.xy(*c), z0 + c[0] * self.dz) for c in self.cells[w["id"]]]
                full = self.unclip([pa] + simplify(pts) + [pb], self.view(w["id"]))
                full = [p for k, p in enumerate(full) if k == 0 or math.dist(p, full[k - 1]) > 0.05]
            out[w["id"]] = full
            where[w["id"]] = self.record(full, laid, (pa, pb), self.view(w["id"]).r, w["id"])
        for w in order:
            if self.kept(w):
                continue
            v, full = self.view(w["id"]), out[w["id"]]
            ends = (self.pads[w["from"]][0], self.pads[w["to"]][0])
            for side in (False, True):                     # straighten each end, if the result still fits
                better = align_ends(full, sp.step, self.dirs, (side,))
                if better != full and self.fits(better, laid, ends, v, w["id"]):
                    full = better
            if full != out[w["id"]]:
                for c in where[w["id"]]:                    # its points as laid: the straightened ones instead
                    laid[c] = [e for e in laid[c] if e[5] != w["id"]]
                where[w["id"]] = self.record(full, laid, ends, v.r, w["id"])
                out[w["id"]] = full
        return out

    def unclip(self, full, sp):
        """The points with a corner added wherever a straight run between two heights would cut through a part (off a
        pin near a part's edge): across at one height, then straight up or down."""
        def cuts(a, b):
            return any(sp.solid_at(*sp.cell(x, y), z) for t in range(1, 20)
                       for x, y, z in [tuple(a[k] + (b[k] - a[k]) * t / 20 for k in range(3))])
        out = [full[0]]
        for b in full[1:]:
            a = out[-1]
            if abs(a[2] - b[2]) > 1e-6 and cuts(a, b):
                for m in ((b[0], b[1], a[2]), (a[0], a[1], b[2])):
                    if not cuts(a, m) and not cuts(m, b):
                        out.append(m)
                        break
            out.append(b)
        return out

    def record(self, full, laid, ends, r, wid):
        """Remember a laid wire wid of radius r: its points every 0.1 mm, by grid column. Returns those columns."""
        sp = self.sp
        cols = set()
        for k in range(len(full) - 1):
            a, b = full[k], full[k + 1]
            n = max(1, int(math.dist(a, b) / 0.1))
            for t in range(n + 1):
                x, y, z = (a[q] + (b[q] - a[q]) * t / n for q in range(3))
                c = sp.cell(x, y)
                laid.setdefault(c, []).append((x, y, z, ends, r, wid))
                cols.add(c)
        return cols

    def fits(self, full, laid, ends, sp, me):
        """Whether wire me stays in its space (sp: as it sees it) and clear of every other laid wire (the same tests
        the checks run)."""
        embedded = [sp.solid_at(*sp.cell(e[0], e[1]), e[2]) for e in ends]
        for k in range(len(full) - 1):
            a, b = full[k], full[k + 1]
            n = max(1, int(math.dist(a, b) / 0.1))
            for t in range(n + 1):
                p = tuple(a[q] + (b[q] - a[q]) * t / n for q in range(3))
                if self.clash(laid, p, ends, sp.r, me):
                    return False
                near = [math.dist(p[:2], e[:2]) <= self.joint for e in ends]
                if any(near):                               # at a joint: touching the part is fine, going through isn't
                    if sp.solid_at(*sp.cell(p[0], p[1]), p[2]) and not any(x and y for x, y in zip(near, embedded)):
                        return False
                    continue
                if sp.level_at(*sp.cell(p[0], p[1]), p[2]) is None:
                    return False
        return True

    def clash(self, laid, s, ends, r, me):
        """Whether a point s of wire me, of radius r, passes through another laid wire (touching is fine), away from
        a joint they share."""
        sp = self.sp
        i, j = sp.cell(s[0], s[1])
        m = int(math.ceil((r + max(self.radius.values(), default=sp.r)) / sp.step))
        for ci in range(i - m, i + m + 1):
            for cj in range(j - m, j + m + 1):
                for x, y, z, other, ro, wid in laid.get((ci, cj), ()):
                    if wid == me or math.dist((x, y, z), s) >= r + ro - 1e-6:
                        continue
                    shared = [e for e in ends if any(math.dist(e[:2], f[:2]) < 0.05 for f in other)]
                    if any(math.dist(s[:2], e[:2]) <= self.joint + 2.0 for e in shared):
                        continue                            # twisted in with it at a joint they share
                    return True
        return False


def search(flags, extra, sa, sb, ea, eb, dirs, steps, turns, step, over_f, hug, bundle, cross, high, climb, zbend, weight,
           dz):
    """The cheapest path from spot sa to spot sb, as spots (layer, i, j), and its cost; None when there is no way.
    flags: [layer, i, j] (see FREE...). extra: [layer, i, j], float32: more cost per mm at each spot (up or down: per
    dz mm). ea/eb: exit directions (index into dirs), -1 for any. steps: each direction's
    step in mm. turns: (turn, cost) pairs. over_f, hug, bundle: cost factors over a part, beside a wire, beside a
    mate. cross: per mm over or under another wire. high: cost factor per layer up. climb: per layer up or down.
    zbend: turning to go up or down, or back to across. weight: how much the guess of the cost left counts (above 1:
    a faster search for a path at most that many times the cheapest). A state is a spot and a heading: one of dirs across, or up
    (len(dirs)) or down. core/src/lib.rs is the same search, step for step: change both together."""
    K, nx, ny = flags.shape
    nd, half = len(dirs), len(dirs) // 2
    UP, DOWN = nd, nd + 1
    cheapest = min(hug, bundle, 1.0)
    diag = math.sqrt(2) - 1

    def h(v):
        di, dj = abs(v[1] - sb[1]), abs(v[2] - sb[2])
        d = di + dj if nd == 4 else max(di, dj) + diag * min(di, dj)
        return (d * step * cheapest + abs(v[0] - sb[0]) * climb) * weight

    def ok(v):
        return 0 <= v[0] < K and 0 <= v[1] < nx and 0 <= v[2] < ny and flags[v] & FREE

    goal = (-1, -1, -1)
    q, dist, prev = [], {}, {}
    for d in ([ea] if ea >= 0 else range(nd + 2)):
        dist[(sa, d)] = 0.0
        heapq.heappush(q, (h(sa), 0.0, sa, d))
    found = False
    while q:
        _, g, u, d = heapq.heappop(q)
        if u == goal:
            found = True
            break
        if g > dist.get((u, d), math.inf):
            continue
        k, i, j = u
        if u == sb:                                         # arrive pointing back at the pad: bend there if needed
            fin = math.inf
            if eb < 0:
                fin = g
            elif d >= nd:
                fin = g + zbend
            else:
                want = (eb + half) % nd
                t = min((d - want) % nd, (want - d) % nd)
                for tt, tc in turns:
                    if tt == t:
                        fin = g + tc
                        break
            if fin < dist.get((goal, 0), math.inf):
                dist[(goal, 0)] = fin
                prev[(goal, 0)] = (u, d)
                heapq.heappush(q, (fin, fin, goal, 0))
        if d >= nd:                                         # going up or down: turn to any way across
            moves = [(nd_, zbend) for nd_ in range(nd)]
        else:
            moves = [((d + t) % nd, tc) for t, tc in turns]
        for nd_, tc in moves:
            di, dj = dirs[nd_]
            v = (k, i + di, j + dj)
            if not ok(v):
                continue
            if di and dj and not (ok((k, i + di, j)) and ok((k, i, j + dj))):
                continue                                    # no cutting a corner past something
            f = flags[v]
            mult = 1.0 + high * k
            if f & OVER:
                mult *= over_f
            if f & PULL:
                mult *= bundle
            elif f & NEAR:
                mult *= hug
            ng = g + steps[nd_] * (mult + (cross if f & CROSS else 0.0) + float(extra[v])) + tc
            if ng < dist.get((v, nd_), math.inf):
                dist[(v, nd_)] = ng
                prev[(v, nd_)] = (u, d)
                heapq.heappush(q, (ng + h(v), ng, v, nd_))
        for nd_, dk in ((UP, 1), (DOWN, -1)):
            if d == (DOWN if dk > 0 else UP):
                continue                                    # no turning back on itself
            v = (k + dk, i, j)
            if not ok(v):
                continue
            ng = g + climb + (0.0 if d == nd_ else zbend) + dz * float(extra[v])
            if ng < dist.get((v, nd_), math.inf):
                dist[(v, nd_)] = ng
                prev[(v, nd_)] = (u, d)
                heapq.heappush(q, (ng + h(v), ng, v, nd_))
    if not found:
        return None
    out, s = [], prev[(goal, 0)]
    while s in prev:
        out.append(s[0])
        s = prev[s]
    out.append(s[0])
    return out[::-1], dist[(goal, 0)]


def align_ends(full, step, dirs, sides=(False, True)):
    """Pads rarely sit exactly on the grid, which leaves a small kink right at each pad. Fix it at each end: if the
    wire runs straight on from the pad, shift that run sideways onto the pad's line (and drop a point that
    overshoots the pad); if it turns right away, slide that corner along the next run so the bit into the pad
    runs exactly in one of the mode's directions."""
    for rev in sides:
        pts = list(full[::-1] if rev else full)
        if len(pts) < 4:
            break
        pad, p1, p2 = pts[0], pts[1], pts[2]
        u = (p2[0] - p1[0], p2[1] - p1[1])
        n = math.hypot(*u)
        if n < 1e-9:
            continue
        u = (u[0] / n, u[1] / n)
        dx, dy = pad[0] - p1[0], pad[1] - p1[1]
        along = dx * u[0] + dy * u[1]
        off = (dx - along * u[0], dy - along * u[1])
        if abs(along) > 1e-6 and abs(abs(along) - math.hypot(dx, dy)) < 0.75 * step and along < step:
            # nearly in line with the run: shift the run sideways, all of it up to the next bend
            k = 2
            while k + 1 < len(pts) - 1:
                v = (pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1])
                if abs(u[0] * v[1] - u[1] * v[0]) > 1e-6 or u[0] * v[0] + u[1] * v[1] < 0:
                    break
                k += 1
            if k < len(pts) - 2 and 1e-6 < math.hypot(*off) <= 0.75 * step:
                for m in range(1, k + 1):
                    pts[m] = (pts[m][0] + off[0], pts[m][1] + off[1], pts[m][2])
                if along > 0:
                    del pts[1]                              # it overshot the pad: run straight into it
        else:
            # it turns right after the pad: slide p1 along u until pad -> p1 runs in an allowed direction
            d = (p1[0] - pad[0], p1[1] - pad[1])
            a = math.atan2(d[1], d[0])
            best = min(dirs, key=lambda e: abs(math.remainder(a - math.atan2(e[1], e[0]), 2 * math.pi)))
            e = (best[0] / math.hypot(*best), best[1] / math.hypot(*best))
            cr = u[0] * e[1] - u[1] * e[0]
            if abs(cr) > 1e-6:
                t = -(d[0] * e[1] - d[1] * e[0]) / cr
                if 1e-6 < abs(t) <= 0.75 * step:
                    pts[1] = (p1[0] + t * u[0], p1[1] + t * u[1], p1[2])
        full = pts[::-1] if rev else pts
    return full


def simplify(pts):
    """Drop points in the middle of a straight run, keeping every bend and every change of slope."""
    pts = [p for k, p in enumerate(pts) if k == 0 or math.dist(p, pts[k - 1]) > 1e-9]   # a repeat isn't a bend
    keep = [pts[0]]
    for k in range(1, len(pts) - 1):
        u = [pts[k][q] - pts[k - 1][q] for q in range(3)]
        v = [pts[k + 1][q] - pts[k][q] for q in range(3)]
        cr = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if math.hypot(*cr) > 1e-6:
            keep.append(pts[k])
    return keep + [pts[-1]] if len(pts) > 1 else keep
