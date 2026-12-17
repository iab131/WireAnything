"""Find a path for every wire, then a height for every point of it.

Paths: A* on the grid, one wire at a time, moving only in the mode's directions (8 for an enclosure, 4 for a
breadboard). Every bend, every climb onto a part and every spot already taken by another wire costs extra, and lying
right beside a wire costs a little less (beside a mate, a wire that starts and ends near this one, less again), so
wires form flat ribbons and bundles with few bends and few crossings. After the first pass each wire is ripped up and
routed again with all the others in place (rip-up and reroute), so early wires also avoid the later ones.

Heights: a wire lies on the floor; where it crosses wires already laid it goes over them; it never climbs or drops
faster than `climb`, and between two bumps close together it stays up instead of bobbing.

Levels: a grid spot is (level, i, j) (see model.py). A step goes to the next column's level whose heights overlap the
current one, so a wire passes under a board on standoffs and climbs past its edge, or through a hole in a shelf.
"""
import heapq
import math

import numpy as np

try:
    import wire_anything_core as CORE                       # the search compiled (core/, Rust); same paths, much faster
except ImportError:
    CORE = None                                         # not built: the pure-Python search below

DIRS8 = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
MODES = {
    # turn45/turn90: extra cost of a bend, in mm of wire; two 45s cost more than one 90, so no zigzags. over_part:
    # cost factor over a part (None: never). climb_cost: per mm of height climbed. cross: per wire crossed, once.
    # along: per spot run on top of another wire (a pile). hug: cost factor right beside a wire (ribbons). bundle:
    # cost factor right beside a mate, a wire that starts and ends near this one (see mates), so the two run together.
    "enclosure": dict(dirs=8, turn45=5.0, turn90=8.0, over_part=1.6, climb_cost=2.0, cross=15.0, along=3.0,
                      hug=0.85, bundle=0.5, climb=0.6, bridge=10, smooth=2, passes=3, stub=1.0, slack=10.0, round_to=5.0),
    # breadboard: square bends only, flat on the board, around chips, never over them; neat beats short
    "breadboard": dict(dirs=4, turn45=None, turn90=10.0, over_part=None, climb_cost=0.0, cross=60.0, along=12.0,
                       hug=0.7, bundle=0.5, climb=1.0, bridge=10, smooth=0, passes=3, stub=0.0, slack=0.0, round_to=2.54),
}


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
        opts: any MODES setting, to override the mode's."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {sorted(MODES)}, not {mode!r}")
        self.sp, self.mode = space, mode
        self.o = {**MODES[mode], **opts}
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
        keep = 2 * sp.r + 0.2                               # no wire runs over a joint that isn't its own
        self.keepout = {}
        m = int(math.ceil(keep / sp.step))
        for at, _ in self.pads.values():
            i, j = sp.cell(at[0], at[1])
            for ci in range(i - m, i + m + 1):
                for cj in range(j - m, j + m + 1):
                    if math.dist(sp.xy(ci, cj), at[:2]) <= keep:
                        self.keepout.setdefault((ci, cj), set()).add((round(at[0], 2), round(at[1], 2)))
        for w in wires:
            for end in (w["from"], w["to"]):
                if end not in self.pads:
                    raise ValueError(f"wire {w['id']}: no pad named {end!r}")
        self.wires = wires
        self.mates = mates({w["id"]: (self.pads[w["from"]][0], self.pads[w["to"]][0]) for w in wires})
        self.cells = {}                                     # wire id -> its path, as grid spots
        self.cover = {}                                     # wire id -> spots it takes, and spots beside it
        L = sp.floor.shape[0]
        self.used = np.zeros((L, sp.nx, sp.ny), int)        # wires taking each spot
        self.stack = np.zeros((L, sp.nx, sp.ny))            # ...and their thickness added up, in mm
        self.axis = np.zeros((L, sp.nx, sp.ny, len(self.dirs) // 2), int)   # ...and which way they run there
        self.near = np.zeros((L, sp.nx, sp.ny), int)        # wires lying one lane over
        self.vertical = {}                                  # column -> wires climbing through it (a hole, an edge)
        self.boxes = []                                     # the columns under each keep-out box, on the grid
        for k in keepouts or ():
            lo, hi = k["box"]
            corners = [sp.turn((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
            (i0, j0), (i1, j1) = (sp.cell(min(c[0] for c in corners), min(c[1] for c in corners)),
                                  sp.cell(max(c[0] for c in corners), max(c[1] for c in corners)))
            self.boxes.append({(i, j) for i in range(max(i0, 0), min(i1, sp.nx - 1) + 1)
                               for j in range(max(j0, 0), min(j1, sp.ny - 1) + 1)})
        self.avoid = {}                                     # wire id -> spots where it got stuck under the lid
        self.stuck = {}

    def view(self, wid):
        """The space as this wire sees it (its own floor, ceiling and open spots, from its size)."""
        return self.sp.at(self.radius.get(wid, self.sp.r))

    def snap(self, dx, dy):
        """The nearest allowed direction to (dx, dy), as an index into self.dirs."""
        a = math.degrees(math.atan2(dy, dx))
        return round(a / (360 / len(self.dirs))) % len(self.dirs)

    def node(self, ij, z, sp):
        """The spot (level, i, j) at column ij holding height z (the nearest level if none holds it; 0 if none)."""
        i, j = ij
        if not (0 <= i < sp.nx and 0 <= j < sp.ny):
            return (0, i, j)
        best, gap = 0, math.inf
        for k in range(sp.floor.shape[0]):
            if sp.inside[k, i, j]:
                d = max(sp.floor[k, i, j] - z, z - sp.ceil[k, i, j], 0.0)
                if d < gap:
                    best, gap = k, d
        return (best, i, j)

    def onward(self, u, col, sp):
        """The levels of column col a wire at spot u can step to: those whose heights overlap u's (all of them, if
        u itself isn't open: a wire squeezed at its pad)."""
        L = sp.floor.shape[0]
        i, j = col
        if L == 1 or not (0 <= i < sp.nx and 0 <= j < sp.ny):
            return [(0, i, j)]
        if not sp.inside[u]:
            out = [(m, i, j) for m in range(L) if sp.inside[m, i, j]]
            return out or [(u[0], i, j)]
        lo, hi = sp.floor[u], sp.ceil[u]
        out = [(m, i, j) for m in range(L) if sp.inside[m, i, j]
               and max(lo, sp.floor[m, i, j]) <= min(hi, sp.ceil[m, i, j]) + 1e-6]
        return out or ([] if sp.inside[:, i, j].any() else [(u[0], i, j)])   # a column closed at every height (only by
                                                                               # its own pad); never past a part between

    def passable(self, ok, u, col, sp):
        """Whether a diagonal step's corner column is clear at u's heights."""
        return any(ok(v) for v in self.onward(u, col, sp))

    # ---- paths ----
    def end_cell(self, at, e):
        sp = self.sp
        if e is None or not self.o["stub"]:
            return sp.cell(at[0], at[1])
        dx, dy = self.dirs[e]
        n = math.hypot(dx, dy)
        return sp.cell(at[0] + dx / n * self.o["stub"], at[1] + dy / n * self.o["stub"])

    def rules(self, w, free_exits=False):
        """Where wire w may go: (ok(spot), at_own(spot), start spot, goal spot, exit at start, exit at goal).
        Near its own pads (and stub ends) a wire may squeeze in; elsewhere a spot must be open, have room, not be
        another wire's pad, and not be over a part where the mode forbids it."""
        sp, o = self.view(w["id"]), self.o
        (pa, ea), (pb, eb) = self.pads[w["from"]], self.pads[w["to"]]
        if free_exits or w["from"].split(".")[0] == w["to"].split(".")[0]:
            ea = eb = None                                  # a jumper across one part: any way out
        ca, cb = self.end_cell(pa, ea), self.end_cell(pb, eb)
        sa, sb = self.node(ca, pa[2], sp), self.node(cb, pb[2], sp)
        via = [n for n in (w["from"], w["to"]) if "#via" in n]   # a point to pass: no squeezing there, only its spot
        own = [c for n, cs in ((w["from"], (sp.cell(*pa[:2]), ca)), (w["to"], (sp.cell(*pb[:2]), cb))) if n not in via for c in cs]
        gap = sp.ceil - sp.floor + 1e-6                     # how much of other wires' thickness may lie here
        zone = (self.joint - o["stub"]) / sp.step
        mine = {(round(pa[0], 2), round(pa[1], 2)), (round(pb[0], 2), round(pb[1], 2))}
        avoid = self.avoid.get(w["id"], set())
        m = int(zone) + 1                                   # worked out once per wire, then looked up
        near_own = {(q[0] + di, q[1] + dj) for q in own for di in range(-m, m + 1) for dj in range(-m, m + 1)
                    if math.dist((q[0] + di, q[1] + dj), q) <= zone} | {c for n, c in ((w["from"], ca), (w["to"], cb)) if n in via}
        blocked = self.blocked_for(w)
        foreign = {c for c, at in self.keepout.items() if at - mine}

        def at_own(v):
            return v[-2:] in near_own

        def ok(v):
            k, i, j = v
            if not (0 <= i < sp.nx and 0 <= j < sp.ny):
                return False
            if (i, j) in near_own:
                return True
            if not sp.inside[v] or self.stack[v] > gap[v] or (i, j) in avoid or (i, j) in foreign or (i, j) in self.vertical \
                    or (i, j) in blocked:
                return False
            return o["over_part"] is not None or not self.over[v]
        ok.spots = near_own, avoid | foreign | set(self.vertical) | blocked, gap   # the same rules, for the compiled search
        return ok, at_own, sa, sb, ea, eb

    def blocked_for(self, w):
        """The keep-out columns wire w must stay out of: every box except one that holds one of its own ends."""
        ends = {self.sp.cell(*self.pads[n][0][:2]) for n in (w["from"], w["to"])}
        return set().union(*(b for b in self.boxes if not b & ends))

    def path(self, w, free_exits=False):
        """The cheapest path for wire w, as grid spots, given every other wire already placed."""
        sp, o = self.view(w["id"]), self.o
        width = 2 * (sp.r + self.sp.r)                      # about how far a crossing runs over another wire
        ok, at_own, sa, sb, ea, eb = self.rules(w, free_exits)
        pull = self.pull(w)
        bundle = o["bundle"] if pull else 1.0
        if CORE is not None and all(0 <= c[1] < sp.nx and 0 <= c[2] < sp.ny for c in (sa, sb)):
            def mask(cells):
                m = np.zeros((sp.nx, sp.ny), bool)
                ij = np.array([c for c in cells if 0 <= c[0] < sp.nx and 0 <= c[1] < sp.ny], int).reshape(-1, 2)
                m[ij[:, 0], ij[:, 1]] = True
                return m
            near_own, blocked, gap = ok.spots
            res = CORE.path(sp.inside, self.over, self.used, self.stack, gap, self.near, self.axis, sp.floor, sp.ceil,
                            mask(near_own), mask(blocked), self.spots(pull), sa, sb, -1 if ea is None else ea,
                            -1 if eb is None else eb,
                            self.dirs, [math.hypot(*d) * sp.step for d in self.dirs], list(self.turn_cost.items()),
                            sp.step, width, o["over_part"], o["hug"], bundle, o["along"], o["cross"], o["climb_cost"])
            if res is None:
                raise NoRoute(f"wire {w['id']}: no way from {w['from']} to {w['to']}")
            return res

        cheapest = min(o["hug"], bundle, 1.0)

        def h(v):
            di, dj = abs(v[1] - sb[1]), abs(v[2] - sb[2])
            d = di + dj if len(self.dirs) == 4 else max(di, dj) + (math.sqrt(2) - 1) * min(di, dj)
            return d * sp.step * cheapest

        nd = len(self.dirs)
        goal = (-1, -1, -1)
        q, dist, prev = [], {}, {}
        for d in ([ea] if ea is not None else range(nd)):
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
            if u == sb:                                     # arrive pointing back at the pad: bend there if needed
                want = (eb + nd // 2) % nd if eb is not None else d
                t = min((d - want) % nd, (want - d) % nd)
                if t in self.turn_cost:
                    fin = g + self.turn_cost[t]
                    if fin < dist.get((goal, 0), math.inf):
                        dist[(goal, 0)] = fin
                        prev[(goal, 0)] = (u, d)
                        heapq.heappush(q, (fin, fin, goal, 0))
            for t, tc in self.turn_cost.items():
                nd_ = (d + t) % nd
                di, dj = self.dirs[nd_]
                for v in self.onward(u, (u[1] + di, u[2] + dj), sp):
                    if not ok(v):
                        continue
                    if di and dj and not (self.passable(ok, u, (u[1] + di, u[2]), sp) and
                                          self.passable(ok, u, (u[1], u[2] + dj), sp)):
                        continue                            # no cutting a corner past something
                    self.relax(o, sp, u, d, v, nd_, di, dj, tc, g, at_own, width, dist, prev, q, h, pull, bundle)
        if not found:
            raise NoRoute(f"wire {w['id']}: no way from {w['from']} to {w['to']}")
        out, s = [], prev[(goal, 0)]
        while s in prev:
            out.append(s[0])
            s = prev[s]
        out.append(s[0])
        return out[::-1], dist[(goal, 0)]

    def pull(self, w):
        """The spots right beside wire w's mates laid already (see mates): there a step costs `bundle`, not `hug`."""
        return set().union(*(self.cover[m][1] for m in self.mates.get(w["id"], ()) if m in self.cover))

    def spots(self, cells):
        """A [level, i, j] mask of the grid spots in cells."""
        m = np.zeros(self.used.shape, bool)
        if cells:
            m[tuple(np.array(list(cells), int).T)] = True
        return m

    def relax(self, o, sp, u, d, v, nd_, di, dj, tc, g, at_own, width, dist, prev, q, h, pull, bundle):
        """One step of the search: the cost of going from u (heading d) to v (heading nd_)."""
        nd = len(self.dirs)
        step = math.hypot(di, dj) * sp.step
        mult = 1.0
        if self.over[v] and not at_own(v):
            mult *= o["over_part"] or 1.0
        if self.used[v] and not at_own(v):
            along = self.axis[v][nd_ % (nd // 2)]
            # a crossing takes about 4r/step spots: charge it once across them
            extra = o["along"] * along + o["cross"] * (self.used[v] - along) * step / width
        else:
            extra = 0.0
            if v in pull:
                mult *= bundle
            elif self.near[v]:
                mult *= o["hug"]
        climb = abs(sp.floor[v] - sp.floor[u]) if np.isfinite(sp.floor[v]) and np.isfinite(sp.floor[u]) else 0.0
        ng = g + step * mult + extra + tc + o["climb_cost"] * climb
        if ng < dist.get((v, nd_), math.inf):
            dist[(v, nd_)] = ng
            prev[(v, nd_)] = (u, d)
            heapq.heappush(q, (ng + h(v), ng, v, nd_))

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
        """A locked wire's own path as grid spots, on the level of its height in each column: the others go round."""
        sp, cells = self.view(w["id"]), []
        pts = self.kept(w)
        for a, b in zip(pts, pts[1:]):
            n = max(1, int(math.dist(a[:2], b[:2]) / (sp.step / 2)))
            for t in range(n + 1):
                x, y, z = (a[q] + (b[q] - a[q]) * t / n for q in range(3))
                c = self.node(sp.cell(x, y), z, sp)
                if not cells or c != cells[-1]:
                    cells.append(c)
        return cells

    def straighten(self, w, cells, free_exits=False):
        """Clean up a path: wherever the stretch between two of its corners can be one straight run, or one bend,
        in the mode's directions, take it, if that leaves fewer bends, adds at most 3% to the length, crosses no
        more wires and runs over parts no more than before, and every spot obeys the same rules as the search."""
        sp, o = self.sp, self.o
        view = self.view(w["id"])
        ok, _, _, _, ea, eb = self.rules(w, free_exits)
        nd, half = len(self.dirs), len(self.dirs) // 2
        index = {d: k for k, d in enumerate(self.dirs)}

        def direction(a, b):
            dx, dy = b[-2] - a[-2], b[-1] - a[-1]
            g = max(abs(dx), abs(dy))
            return index.get((dx // g if dx else 0, dy // g if dy else 0)) if g and (dx == 0 or dy == 0 or abs(dx) == abs(dy)) else None

        def run(a, d, n):
            di, dj = self.dirs[d]
            return [(a[-2] + di * k, a[-1] + dj * k) for k in range(1, n + 1)]

        def lift(a, cols, b):
            """Columns after spot a, as spots on levels a wire can step through, ending on spot b; None if not."""
            out, u = [], a
            for col in cols:
                nxt = self.onward(u, col, view)
                if not nxt:
                    return None
                if col == b[-2:]:
                    if b not in nxt:
                        return None
                    nxt = [b]
                u = max(nxt, key=lambda v: (v[0] == u[0], ok(v)))
                out.append(u)
            return out

        def links(a, b):
            """Ways from a to b with at most one bend, as the spots after a, up to and including b."""
            if a[-2:] == b[-2:]:
                return []                                   # the same column on two levels: no shortcut
            d = direction(a, b)
            if d is not None:
                got = lift(a, run(a, d, max(abs(b[-2] - a[-2]), abs(b[-1] - a[-1]))), b)
                return [got] if got else []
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
                got = lift(a, first + run(first[-1] if first else a, index[d2], n2), b)
                if got:
                    out.append(got)
            return out

        def score(path):
            bends, length, cross, over = 0, 0.0, 0, 0
            ds = [direction(path[k], path[k + 1]) for k in range(len(path) - 1)]
            if ds and ea is not None and ds[0] != ea:
                bends += 1
            if ds and eb is not None and ds[-1] != (eb + half) % nd:
                bends += 1
            bends += sum(ds[k] != ds[k + 1] for k in range(len(ds) - 1))
            for k in range(1, len(path)):
                v = path[k]
                length += math.dist(path[k - 1][-2:], v[-2:]) * sp.step
                if self.used[v] and ds[k - 1] is not None:
                    cross += self.used[v] - self.axis[v][ds[k - 1] % half] > 0
                over += bool(self.over[v])
            return bends, length, cross, over

        def legal(path, lo, hi):
            for k in range(max(lo, 1), min(hi, len(path) - 1) + 1):
                u, v = path[k - 1], path[k]
                if not ok(v):
                    return False
                di, dj = v[-2] - u[-2], v[-1] - u[-1]
                if di and dj and not (self.passable(ok, u, (u[-2] + di, u[-1]), view) and
                                      self.passable(ok, u, (u[-2], u[-1] + dj), view)):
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
                        if (sc[0] < cur[0] and sc[1] <= cur[1] * 1.03 + 1e-9 and sc[2] <= cur[2] and sc[3] <= cur[3]
                                and legal(new, a + 1, a + len(link))):
                            cells, cur, changed = new, sc, True
                            break
                    if changed:
                        break
                if changed:
                    break
        return cells

    def climbs(self, cells, sp=None):
        """Where a wire changes level, as indices into cells: the spots before and after it are on levels whose
        heights don't overlap, so the wire runs up or down through this column, filling it at every height (a hole,
        an edge)."""
        sp = sp or self.sp
        return [k for k in range(1, len(cells) - 1) if sp.inside[cells[k - 1]] and sp.inside[cells[k + 1]] and
                max(sp.floor[cells[k - 1]], sp.floor[cells[k + 1]]) > min(sp.ceil[cells[k - 1]], sp.ceil[cells[k + 1]]) + 1e-6]

    def footprint(self, cells, r):
        """Spots a wire of radius r along cells takes (a typical wire centred there would touch it) with the way it
        runs there, and spots one lane over (up to 0.35 mm past touching, or the next grid spot on a coarser grid):
        on the level of the wire's own heights in each column."""
        sp = self.sp
        touch = r + sp.r
        lane = max(touch + 0.35, sp.step * 1.01)
        taken, beside = {}, set()
        m = int(math.ceil(lane / sp.step))
        for k in range(len(cells) - 1):
            ca, cb = cells[k], cells[k + 1]
            a, b = sp.xy(*ca), sp.xy(*cb)
            ax = self.snap(b[0] - a[0], b[1] - a[1]) % (len(self.dirs) // 2)
            n = max(1, int(math.dist(a, b) / (sp.step / 2)))
            level = {}
            for t in range(n + 1):
                x, y = a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n
                i, j = sp.cell(x, y)
                src = ca if t <= n / 2 else cb
                for ci in range(i - m, i + m + 1):
                    for cj in range(j - m, j + m + 1):
                        if not (0 <= ci < sp.nx and 0 <= cj < sp.ny):
                            continue
                        dd = math.dist(sp.xy(ci, cj), (x, y))
                        if dd >= lane:
                            continue
                        key = (src, ci, cj)
                        if key not in level:
                            level[key] = next(iter(self.onward(src, (ci, cj), sp)), None)
                        v = level[key]
                        if v is None:                       # no level there at this wire's heights
                            continue
                        if dd < touch - 0.01:
                            taken.setdefault(v, set()).add(ax)
                        else:
                            beside.add(v)
        return taken, beside - set(taken)

    def place(self, wid, cells, sign=1):
        sp = self.sp
        if sign > 0:
            self.cells[wid] = cells
            r = self.radius.get(wid, sp.r)
            up = {cells[k][-2:] for k in self.climbs(cells)}   # a climbing wire fills its columns, and the ones it touches
            m = int(math.ceil((r + sp.r) / sp.step))
            wide = {(i + di, j + dj) for i, j in up for di in range(-m, m + 1) for dj in range(-m, m + 1)
                    if math.hypot(di, dj) * sp.step < r + sp.r}
            self.cover[wid] = (*self.footprint(cells, r), wide)
        taken, beside, wide = self.cover[wid]
        for c in wide:
            self.vertical[c] = self.vertical.get(c, 0) + sign
            if not self.vertical[c]:
                del self.vertical[c]
        for c, axes in taken.items():
            self.used[c] += sign
            self.stack[c] += sign * 2 * self.radius.get(wid, sp.r)
            for ax in axes:
                self.axis[c][ax] += sign
        for c in beside:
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
        return [w for w in self.order() if w["id"] in self.cells]   # laid in the usual order: a locked wire that
                                                                     # crossed over another still lies over it

    def diagnose(self, w):
        """Why wire w has no way: (code, plain words). Retries with one rule relaxed at a time and names the first
        one that lets it through. Codes: crowded, boxed_in, over_part, keepout_area, lid_before, else sealed."""
        sp, o = self.sp, self.o
        codes = {"room": "crowded", "keepout": "boxed_in", "over": "over_part", "boxes": "keepout_area",
                 "avoid": "lid_before"}
        tries = [("room", "other wires already fill every way between its pins: move parts apart, use thinner "
                          "wire, or route this wire first"),
                 ("keepout", "other pins block every way out: give its pin more space, or pick a pin nearer the edge"),
                 ("over", "the only way runs over a part, which this mode does not allow"),
                 ("boxes", "a keep-out area closes off every way between its pins (or its points to pass): move or "
                           "shrink the area"),
                 ("avoid", "the only ways were where it got stuck under the lid before")]
        for what, reason in tries:
            saved = (self.stack, self.keepout, o["over_part"], self.avoid, self.boxes)
            try:
                if what == "room":
                    self.stack = np.zeros_like(self.stack)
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
                self.stack, self.keepout, o["over_part"], self.avoid, self.boxes = saved
        return "sealed", "parts, walls or the lid close off every way between its pins: check the pins sit inside the open space"

    def settle(self, order, log=print, rounds=4):
        """Lay every wire, then run the checks. A wire that got stuck (no room to go over another under the lid),
        left its space, or passes through a wire laid before it is rerouted around those spots, and all are laid
        again."""
        from . import check
        sp = self.sp
        pos = {w["id"]: i for i, w in enumerate(order)}
        ends = {w["id"]: (self.pads[w["from"]][0], self.pads[w["to"]][0]) for w in order}
        jumpers = {w["id"] for w in order if w["from"].split(".")[0] == w["to"].split(".")[0]}
        locked = {w["id"]: self.kept(w) is not None for w in order}
        for n in range(rounds + 1):
            out = self.lay(order)
            trouble = {wid: {q[-2:] for q in c} for wid, c in self.stuck.items() if c}
            views = {w["id"]: self.view(w["id"]) for w in order}
            for wid, _, p in check.clearance(sp, out, ends, self.joint, jumpers, views):
                trouble.setdefault(wid, set()).add(sp.cell(p[0], p[1]))
            for (a, b), p in check.overlaps(sp, out, ends, self.joint + 2.0, self.radius).items():
                later, other = (a, b) if pos[a] > pos[b] else (b, a)
                if any(math.dist(p[:2], e[:2]) <= self.joint + sp.step for e in ends[later]) or locked[later]:
                    later = other                           # at its own pin, or locked, it can't move: move the other
                trouble.setdefault(later, set()).add(sp.cell(p[0], p[1]))
            movable = [w for w in order if w["id"] in trouble and not locked[w["id"]]]
            if not movable or n == rounds:
                return out
            moved = []
            for w in movable:
                grow = {(i + di, j + dj) for i, j in trouble[w["id"]] for di in (-1, 0, 1) for dj in (-1, 0, 1)}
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

    # ---- heights ----
    def heights(self, cells, za, zb, ends, stack, sp):
        """A height for each spot: on the floor (the highest floor within `smooth` spots, so a wire over a row of
        parts doesn't dip between them), over any wire already there, never into the ceiling. Then eased: between
        two bumps within `bridge` spots it stays up; it never rises or drops faster than `climb`; easing only
        raises it, and where that would hit the ceiling it keeps its first height."""
        o = self.o
        r = sp.r
        base = self.corners(cells, sp.floor, max, sp)
        ceil_k = self.corners(cells, sp.ceil, min, sp)
        w = o["smooth"]
        half = len(self.dirs) // 2
        axis = [self.snap(cells[min(k + 1, len(cells) - 1)][-2] - cells[max(k - 1, 0)][-2],
                          cells[min(k + 1, len(cells) - 1)][-1] - cells[max(k - 1, 0)][-1]) % half for k in range(len(cells))]
        zs, fixed, pad = [], [], []
        floor_k = [sp.floor[c] for c in cells]
        for k, c in enumerate(cells):
            near_pad = any(math.dist(sp.xy(*c), e) <= 1.5 for e in ends)
            if not sp.inside[c] or sp.floor[c] > sp.ceil[c]:  # squeezed at a pad: keep the pad's own height
                zs.append(za if k < len(cells) / 2 else zb)
                fixed.append(True)
                pad.append(True)
                continue
            z = max(b for b in base[max(0, k - w):k + w + 1] if np.isfinite(b))
            z = min(z, ceil_k[k])
            floor_k[k] = base[k]
            zs.append(z if near_pad else min(self.over_wires(stack, c[-2:], z, axis[k], r), max(z, ceil_k[k])))
            fixed.append(False)
            pad.append(near_pad)
        first = list(zs)
        b = o["bridge"]
        for k in range(len(cells)):                         # a bump on both sides within `bridge`: stay up across
            if not fixed[k]:
                zs[k] = max(first[k], min(max(first[max(0, k - b):k + 1]), max(first[k:k + b + 1])))
        run = [math.dist(cells[k][-2:], cells[k + 1][-2:]) * sp.step * o["climb"] for k in range(len(cells) - 1)]
        for _ in range(20):
            before = list(zs)
            for order in (range(1, len(cells)), range(len(cells) - 2, -1, -1)):
                for k in order:
                    n = k - 1 if order.step == 1 else k + 1
                    if not fixed[k]:
                        zs[k] = max(zs[k], zs[n] - run[min(k, n)])
            for k, c in enumerate(cells):
                if fixed[k]:
                    continue
                z = max(zs[k], floor_k[k]) if pad[k] else self.over_wires(stack, c[-2:], max(zs[k], floor_k[k]), axis[k], r)
                zs[k] = z if z <= ceil_k[k] + 1e-9 else first[k]   # no room over the wires here: its first height
            if zs == before:
                break
        return zs, fixed

    def corners(self, cells, field, pick, sp):
        """The field at each spot, taking in the spots next to it on the path (a straight segment between two spots
        then stays within both) and the two corner spots a diagonal step passes close to."""
        out = []
        for k, c in enumerate(cells):
            f = field[c]
            for n in (k - 1, k + 1):
                if 0 <= n < len(cells) and sp.inside[cells[n]]:
                    f = pick(f, field[cells[n]])
                if 0 <= n < len(cells) and cells[n][-2] != c[-2] and cells[n][-1] != c[-1]:
                    for col in ((cells[n][-2], c[-1]), (c[-2], cells[n][-1])):
                        mine = self.onward(c, col, sp)      # the corner's level the step passes: one both ends reach
                        q = next((v for v in mine if v in self.onward(cells[n], col, sp)), mine[0] if mine else None)
                        if q is not None and sp.inside[q]:
                            f = pick(f, field[q])
            out.append(f)
        return out

    def over_wires(self, stack, c, z, axis, r):
        """The lowest height at or above z where a wire at spot c clears every wire already there. A wire running
        across another clears it one spot early on each side, so the ramp up to the crossing can't clip it; one
        running alongside only clears what it would touch, so ribbons lie flat side by side. r: this wire's
        radius; each laid wire's band already holds its own."""
        for lo, hi, core, axes in sorted(stack.get(c, ()), key=lambda iv: iv[0]):
            if not core and axis in axes:
                continue
            if z - r < hi + 0.02 and z + r > lo - 0.02:     # would touch a wire already there: go over it
                z = hi + r + 0.03
        return z

    def lay(self, order):
        """Heights for every wire, in routing order: the first wires lie flat, later ones go over them. Each wire is
        then checked against every wire already laid, every 0.1 mm, and lifted (and eased again) wherever it comes
        closer than one wire width, so no two wires pass through each other except at a joint they share."""
        sp = self.sp
        stack, out, laid = {}, {}, {}
        for w in order:
            cells = self.cells[w["id"]]
            v = self.view(w["id"])
            if self.kept(w):                                # locked: exactly its own path; later wires go over it
                out[w["id"]] = self.kept(w)
                self.stuck[w["id"]] = set()
                self.record(out[w["id"]], stack, laid, (self.pads[w["from"]][0], self.pads[w["to"]][0]), v.r)
                continue
            up = set(self.climbs(cells, v))                 # a climbing column gets two points: the height it comes in
            cells = [c for k, c in enumerate(cells) for _ in range(2 if k in up else 1)]   # at, and the one it leaves at
            (pa, ea), (pb, eb) = self.pads[w["from"]], self.pads[w["to"]]
            zs, fixed = self.heights(cells, pa[2], pb[2], (pa[:2], pb[:2]), stack, v)
            zs, self.stuck[w["id"]] = self.clear(cells, zs, fixed, laid, (pa, pb), v)
            full = self.unclip([pa] + simplify([(*sp.xy(*c), z) for c, z in zip(cells, zs)]) + [pb], v)
            full = [p for k, p in enumerate(full) if k == 0 or math.dist(p, full[k - 1]) > 0.05]
            for side in (False, True):                     # straighten each end, if the result still fits
                better = align_ends(full, sp.step, self.dirs, (side,))
                if better != full and self.fits(better, laid, (pa, pb), v):
                    full = better
            out[w["id"]] = full
            self.record(full, stack, laid, (pa, pb), v.r)
        return out

    def unclip(self, full, sp):
        """The points with a corner added wherever a straight run between two heights would cut through a part (off a
        pin near a part's edge, into a hole, past a shelf's edge): across at one height, then straight up or down."""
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

    def record(self, full, stack, laid, ends, r):
        """Remember a laid wire of radius r: per spot, the heights it takes (a first guess for later wires), and its
        points every 0.1 mm (the exact check)."""
        sp = self.sp
        band = {}
        touch = r + sp.r
        reach = touch + sp.step
        m = int(math.ceil(reach / sp.step))
        for k in range(len(full) - 1):
            a, b = full[k], full[k + 1]
            if math.dist(a, b) < 1e-9:
                continue
            flat = math.dist(a[:2], b[:2]) >= 1e-9        # a climb straight up or down runs along no axis, but counts
            ax = self.snap(b[0] - a[0], b[1] - a[1]) % (len(self.dirs) // 2) if flat else None
            n = max(1, int(math.dist(a, b) / 0.1))
            for t in range(n + 1):
                x, y, z = (a[q] + (b[q] - a[q]) * t / n for q in range(3))
                i, j = sp.cell(x, y)
                laid.setdefault((i, j), []).append((x, y, z, ends, r))
                for ci in range(i - m, i + m + 1):
                    for cj in range(j - m, j + m + 1):
                        d = math.dist(sp.xy(ci, cj), (x, y))
                        if d < reach - 0.01:
                            e = band.setdefault((ci, cj), [z, z, False, set()])
                            e[0], e[1] = min(e[0], z), max(e[1], z)
                            e[2] |= d < touch - 0.01
                            if ax is not None:
                                e[3].add(ax)
        for c, (lo, hi, core, axes) in band.items():
            stack.setdefault(c, []).append((lo - r, hi + r, core, frozenset(axes)))

    def fits(self, full, laid, ends, sp):
        """Whether a wire stays in its space (sp: as this wire sees it) and clear of every laid wire (the same tests
        the checks run)."""
        embedded = [sp.solid_at(*sp.cell(e[0], e[1]), e[2]) for e in ends]
        for k in range(len(full) - 1):
            a, b = full[k], full[k + 1]
            n = max(1, int(math.dist(a, b) / 0.1))
            for t in range(n + 1):
                p = tuple(a[q] + (b[q] - a[q]) * t / n for q in range(3))
                if p[2] < self.need(laid, p, ends, sp.r) - 1e-6:
                    return False
                near = [math.dist(p[:2], e[:2]) <= self.joint for e in ends]
                if any(near):                               # at a joint: touching the part is fine, going through isn't
                    if sp.solid_at(*sp.cell(p[0], p[1]), p[2]) and not any(x and y for x, y in zip(near, embedded)):
                        return False
                    continue
                if sp.level_at(*sp.cell(p[0], p[1]), p[2]) is None:
                    return False
        return True

    def need(self, laid, s, ends, r):
        """The lowest height a point s of a wire of radius r may have, given the wires already laid (-inf if nothing
        is near). Touching is fine (ribbons); passing through is not."""
        sp = self.sp
        i, j = sp.cell(s[0], s[1])
        m = int(math.ceil((r + max(self.radius.values(), default=sp.r)) / sp.step))
        best = -math.inf
        for ci in range(i - m, i + m + 1):
            for cj in range(j - m, j + m + 1):
                for x, y, z, other, ro in laid.get((ci, cj), ()):
                    D = r + ro
                    d = math.hypot(x - s[0], y - s[1])
                    if d >= D:
                        continue
                    shared = [e for e in ends if any(math.dist(e[:2], f[:2]) < 0.05 for f in other)]
                    if any(math.dist(s[:2], e[:2]) <= self.joint + 2.0 for e in shared):
                        continue                            # twisted in with it at a joint they share
                    best = max(best, z + math.sqrt(D * D - d * d))
        return best

    def clear(self, cells, zs, fixed, laid, ends, sp):
        o = self.o
        zs = list(zs)
        ceil_k = self.corners(cells, sp.ceil, min, sp)
        stuck = set()
        run = [math.dist(cells[k][-2:], cells[k + 1][-2:]) * sp.step * o["climb"] for k in range(len(cells) - 1)]
        span = o["bridge"]
        bridged = False
        for _ in range(15):
            lift = {}
            for k in range(len(cells) - 1):
                if fixed[k] and fixed[k + 1]:
                    continue
                a, b = (*sp.xy(*cells[k]), zs[k]), (*sp.xy(*cells[k + 1]), zs[k + 1])
                n = max(1, int(math.dist(a, b) / 0.1))
                for t in range(n + 1):
                    p = tuple(a[q] + (b[q] - a[q]) * t / n for q in range(3))
                    gap = self.need(laid, p, ends, sp.r) - p[2]
                    if gap > 1e-6:
                        for q in (k, k + 1):
                            if not fixed[q]:
                                lift[q] = max(lift.get(q, 0.0), gap + 0.005)
            if not lift:
                stuck = set()
                if bridged:
                    break
                bridged = True                              # bumps the exact check added: stay up between close ones
                first = list(zs)
                for k in range(len(cells)):
                    if not fixed[k]:
                        top = min(max(first[max(0, k - span):k + 1]), max(first[k:k + span + 1]))
                        zs[k] = max(first[k], min(top, ceil_k[k]))
            stuck = set()
            for q, dz in lift.items():
                if zs[q] + dz > ceil_k[q]:
                    stuck.add(cells[q])                     # no room to go over: the router must find another way
                zs[q] = min(zs[q] + dz, max(zs[q], ceil_k[q]))   # never up into the lid
            for order in (range(1, len(cells)), range(len(cells) - 2, -1, -1)):
                for k in order:
                    n = k - 1 if order.step == 1 else k + 1
                    if not fixed[k]:
                        zs[k] = min(max(zs[k], zs[n] - run[min(k, n)]), max(zs[k], ceil_k[k]))
        return zs, stuck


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
