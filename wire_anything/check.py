"""Checks a routing must pass, and numbers that say how neat it is.

Must pass: no wire into a part or the lid (`clearance`), no two wires through each other (`overlaps`), no pile of
wires taller than the gap (`piles`). Neatness: crossings, bends, height reversals (a wire going up then down: what
looks like bobbing), steep steps and detour (routed length over straight distance).
"""
import math


def samples(full, every=0.1):
    for k in range(len(full) - 1):
        a, b = full[k], full[k + 1]
        n = max(1, int(math.dist(a, b) / every))
        for t in range(n + (k == len(full) - 2)):
            yield tuple(a[q] + (b[q] - a[q]) * t / n for q in range(3))


def near_end(p, ends, d):
    return any(math.dist(p[:2], e[:2]) <= d for e in ends)


def clearance(sp, paths, ends, joint, jumpers=(), views=None):
    """Points where a wire leaves its allowed space (outside the base or lid, into a part, into the lid), away from
    its own joints (within `joint` mm of its pads a wire is soldered to the part, so it may touch it). A jumper
    between two pins of one part lies on that part, so it is only checked against the lid. views: each wire's own
    view of the space (from its size); the shared one when not given."""
    bad = []
    space = sp
    for wid, full in paths.items():
        sp = (views or {}).get(wid, space)
        embedded = [any(sp.solid_at(*sp.cell(e[0], e[1]), e[2]) for _ in [0]) for e in ends[wid]]
        for p in samples(full):
            i, j = sp.cell(p[0], p[1])
            near = [near_end(p, [e], joint) for e in ends[wid]]
            if any(near):
                # at its own joint a wire may touch the part, but its centre may not pass through solid material,
                # unless the pin itself sits inside that part (a leg in heat-shrink)
                if sp.solid_at(i, j, p[2]) and not any(n and emb for n, emb in zip(near, embedded)):
                    bad.append((wid, "through a part at its joint", p))
                continue
            if wid in jumpers:
                if 0 <= i < sp.nx and 0 <= j < sp.ny and sp.level_at(i, j, p[2]) is None and \
                        any(sp.inside[k, i, j] and p[2] > sp.ceil[k, i, j] + 0.02 for k in range(sp.floor.shape[0])) and \
                        not any(sp.inside[k, i, j] and p[2] <= sp.ceil[k, i, j] + 0.02 for k in range(sp.floor.shape[0])):
                    bad.append((wid, "into the lid", p))
                continue
            if sp.level_at(i, j, p[2]) is not None:
                continue
            open_ = [k for k in range(sp.floor.shape[0]) if 0 <= i < sp.nx and 0 <= j < sp.ny and sp.inside[k, i, j]]
            if not open_:
                bad.append((wid, "outside", p))
                continue
            k = min(open_, key=lambda k: max(sp.floor[k, i, j] - p[2], p[2] - sp.ceil[k, i, j]))
            if p[2] < sp.floor[k, i, j]:
                bad.append((wid, f"into a part by {sp.floor[k, i, j] - p[2]:.2f} mm", p))
            else:
                bad.append((wid, f"into the lid or a part above by {p[2] - sp.ceil[k, i, j]:.2f} mm", p))
    return bad


def overlaps(sp, paths, ends, shared, radius=None):
    """Pairs of wires that pass through each other (centres closer than their two radii added), away from a pad
    they share. radius: each wire's radius; the shared one when not given."""
    rad = lambda w: (radius or {}).get(w, sp.r)
    grid = {}
    for wid, full in paths.items():
        for p in samples(full, 0.15):
            grid.setdefault(sp.cell(p[0], p[1]), []).append((wid, p))
    pairs = {}
    for (i, j), here in grid.items():
        near = [q for di in (-1, 0, 1) for dj in (-1, 0, 1) for q in grid.get((i + di, j + dj), ())]
        for w1, p in here:
            for w2, q in near:
                if w1 >= w2 or (w1, w2) in pairs:
                    continue
                if math.dist(p, q) < rad(w1) + rad(w2) - 0.03:
                    if near_end(p, ends[w1], shared) and near_end(p, ends[w2], shared):
                        continue                            # twisted together at a joint they share
                    pairs[(w1, w2)] = p
    return pairs


def seg_cross(a, b, c, d):
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2, d3, d4 = o(c, d, a), o(c, d, b), o(a, b, c), o(a, b, d)
    return d1 * d2 < -1e-12 and d3 * d4 < -1e-12


NUDGES = [(s * 1.3e-4, t * 0.7e-4) for s, t in ((1, 1), (-1, -1), (1, -1), (-1, 1))]


def crossings(paths, ends, shared=3.0):
    """Places where one wire crosses over another, seen from above (not counting at a pad both share). Wires on a
    grid often meet at a corner or run along the same line for a stretch, which a strict segment test misses: the
    second wire is nudged a tiny step off the grid so each real crossing shows once. A wire that only touches the
    other and turns back crosses it 0 or 2 times depending on the nudge's side, so each pair takes the fewest."""
    ids = sorted(paths)
    segs = {w: [(a, b, min(a[0], b[0]) - 1e-3, max(a[0], b[0]) + 1e-3, min(a[1], b[1]) - 1e-3, max(a[1], b[1]) + 1e-3)
                for a, b in zip(p, p[1:])] for w, p in paths.items()}
    out = []
    for x, w1 in enumerate(ids):
        for w2 in ids[x + 1:]:
            near = [(s, t) for s in segs[w1] for t in segs[w2]   # segment pairs whose boxes touch: all that can cross
                    if s[2] <= t[3] and t[2] <= s[3] and s[4] <= t[5] and t[4] <= s[5]]
            if not near:
                continue
            best = None
            for dx, dy in NUDGES:
                found = []
                for (a, b, *_), (c, d, *_) in near:
                    c, d = (c[0] + dx, c[1] + dy), (d[0] + dx, d[1] + dy)
                    if seg_cross(a, b, c, d):
                        mid = ((a[0] + b[0] + c[0] + d[0]) / 4, (a[1] + b[1] + c[1] + d[1]) / 4)
                        if near_end(mid, ends[w1], shared) and near_end(mid, ends[w2], shared):
                            continue
                        found.append((w1, w2, mid))
                if best is None or len(found) < len(best):
                    best = found
            out += best
    return out


def piles(router, paths):
    """Spots where the wires piled up are thicker, added together, than the gap between floor and lid: (spot,
    the wire ids, their thickness in mm, the gap in mm). Spots outside the open space are only reached at joints
    (the wires are soldered there), so they are left to `crowded_joints`."""
    sp = router.sp
    count, thick, ids = {}, {}, {}
    for wid, full in paths.items():
        seen = set()
        for p in samples(full, 0.2):
            i, j = sp.cell(p[0], p[1])
            k = sp.level_at(i, j, p[2])
            seen.add((-1 if k is None else k, i, j))           # -1: not in an open level (at a joint)
        for c in seen:
            count[c] = count.get(c, 0) + 1
            ids.setdefault(c, []).append(wid)
            thick[c] = thick.get(c, 0.0) + 2 * router.radius.get(wid, sp.r)
    ok = [c for c in count if 0 <= c[1] < sp.nx and 0 <= c[2] < sp.ny]
    tall = []
    for c in ok:
        if c[0] < 0:
            continue
        gap = sp.ceil[c] - sp.floor[c] + 2 * sp.r          # the real gap: floor to lid, less the clearances
        if count[c] > 1 and thick[c] > gap + 0.05:
            tall.append((c[1:], sorted(ids[c]), round(thick[c], 2), round(float(gap), 2)))
    joints = {}
    for c in ok:
        if c[0] < 0:
            joints[c[1:]] = joints.get(c[1:], 0) + count[c]
    crowded = [(c, n) for c, n in joints.items() if n >= 3]
    return tall, crowded


def lid_room(sp, paths, radius, ends=None, joint=0.0):
    """How much room the lid leaves over the wires, heights along base_normal: the highest wire top, the lowest lid
    surface over any wire, and the least room at one spot (mm, wire id, point in the turned frame). None without a
    lid or a wire. ends, joint: as in `clearance`, which excuses a wire within `joint` mm of its own pads (soldered
    there), so those spots don't count here either."""
    if not sp.has_lid or not paths:
        return None
    top, lid, least = -math.inf, math.inf, (math.inf, None, None)
    for wid, full in paths.items():
        r = radius.get(wid, sp.r)
        for p in samples(full, 0.5):
            if ends and near_end(p, ends[wid], joint):
                continue
            top = max(top, p[2] + r)
            i, j = sp.cell(p[0], p[1])
            c = sp.raw_ceil[i, j] if 0 <= i < sp.nx and 0 <= j < sp.ny else math.nan
            if math.isnan(c):
                continue                                    # no lid over this spot (out past its edge)
            lid = min(lid, float(c))
            if c - p[2] - r < least[0]:
                least = (float(c - p[2] - r), wid, p)
    return top, lid, least


def shape(full):
    """Per wire: length, bends seen from above, height reversals, steepest step, detour."""
    length = sum(math.dist(full[k], full[k + 1]) for k in range(len(full) - 1))
    bends = 0
    for k in range(1, len(full) - 1):
        u = (full[k][0] - full[k - 1][0], full[k][1] - full[k - 1][1])
        v = (full[k + 1][0] - full[k][0], full[k + 1][1] - full[k][1])
        nu, nv = math.hypot(*u), math.hypot(*v)
        if nu > 1e-6 and nv > 1e-6 and abs(u[0] * v[1] - u[1] * v[0]) > 1e-3 * nu * nv:
            bends += 1
    inner = full[1:-1]                                      # the drop onto each pad is the joint, not bobbing
    reversals, last, steep = 0, 0, 0.0
    for k in range(len(inner) - 1):
        dz = inner[k + 1][2] - inner[k][2]
        run = math.dist(inner[k][:2], inner[k + 1][:2])
        if abs(dz) > 0.05:
            s = 1 if dz > 0 else -1
            reversals += last != 0 and s != last
            last = s
            steep = max(steep, abs(dz) / max(run, 1e-9))
    straight = max(math.dist(full[0][:2], full[-1][:2]), 1.0)
    return {"length_mm": round(length, 1), "bends": bends, "height_reversals": reversals,
            "steepest": round(min(steep, 99.0), 2), "detour": round(length / straight, 2)}
