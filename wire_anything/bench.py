"""Judge the router on many cases at once, so a change that helps one model and hurts others shows up.

    python -m wire_anything.bench [--seeds 3] [--kinds breadboard,enclosure,breadboard-xl,enclosure-xl] [--real test]
                              [--split tune|test|all] [--set cross=25] [--jobs 8] [--json out.json] [--compare old.json]

Runs generated cases (wire_anything/gen.py) and every */project.json under the --real folder, each in its own process,
and prints one line per case, then a summary per split.

Splits: every case is in "tune" or "test". Change settings by looking at tune cases only; a change counts only if the
test cases, which it never saw, still all pass and get no worse. Generated seeds 1-999 are tune, 1001 and up are test.
A real case's split comes from <real>/split.json ({"tune": [names], "test": [names]}) or, if it isn't listed, from
a hash of its folder name (about one in three goes to test).

Score per case: passed (every wire routed, every check met) comes first. Then `cost`, lower is neater:
    cost = extra bends/wire + 2 * height reversals/wire + 3 * crossings/wire + 2 * (mean detour - 1)
Extra bends are bends beyond the fewest a wire between its two ends could have (Freerouting's scoring idea: measure
against a lower bound, not raw counts): 0 if the ends line up along an allowed direction, else 1.
`bundled` (higher is neater; not part of cost): for wires that start near each other and end near each other, the
share of their length run side by side (bundled() below); blank when a case has no such pair.
A case that fails has no cost; the summary counts it as failed instead. Seconds are reported, not scored.
With --compare, each case's cost is divided by its cost in the earlier run, and the summary gives the geometric mean
of those ratios per split (below 1: neater), over cases that pass in both runs, so big cases don't drown small ones.

Human baseline: a real case converted from a drawing (a Fritzing breadboard) has the author's own wire paths in
human.json beside its project.json. They are scored with the same measures and cost, and the case's line in the
"against the person who drew it" table shows both. A drawing is flat, so its height reversals are 0, and Fritzing
lets a wire be drawn straight across a chip: those wires are counted as "over parts", which a real jumper can't do
and the router never does.
"""
import math
import argparse
import glob
import hashlib
import json
import os
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

from . import check, gen, load_project, run, setup
from .route import mates

COLS = ("split", "wires", "passed", "unrouted", "problems", "crossings", "extra_bends_per_wire",
        "height_reversals_per_wire", "mean_detour", "cost", "bundled", "seconds")
NEAT = ("crossings_per_wire", "extra_bends_per_wire", "height_reversals_per_wire", "mean_detour", "cost", "bundled",
        "seconds")
TEST_SEED = 1001


def cost(r):
    return round(r["extra_bends_per_wire"] + 2 * r["height_reversals_per_wire"] + 3 * r["crossings_per_wire"]
                 + 2 * (r["mean_detour"] - 1), 3)


def bundled(wires):
    """How well wire pairs that start near each other and end near each other (route.mates) run as a bundle: the
    mean, over such pairs, of the share of the shorter wire that lies within one wire width of the other (gap between
    them at most one more wire). None if no pair qualifies."""
    paths = {w["id"]: [tuple(q) for q in w["path"]] for w in wires}
    r = {w["id"]: w["diameter_mm"] / 2 for w in wires}
    pairs = {tuple(sorted((u, v))) for u, vs in mates({k: (p[0], p[-1]) for k, p in paths.items()}).items() for v in vs}
    if not pairs:
        return None

    def gap(p, pts):                                   # how far point p lies from the polyline pts
        best = math.inf
        for a, b in zip(pts, pts[1:]):
            ab = [b[q] - a[q] for q in range(3)]
            n = sum(x * x for x in ab)
            t = 0.0 if n < 1e-12 else max(0.0, min(1.0, sum((p[q] - a[q]) * ab[q] for q in range(3)) / n))
            best = min(best, math.dist(p, [a[q] + t * ab[q] for q in range(3)]))
        return best

    shares = []
    for u, v in pairs:
        if check.shape(paths[u])["length_mm"] > check.shape(paths[v])["length_mm"]:
            u, v = v, u
        pts = list(check.samples(paths[u], 0.5))
        reach = 2 * (r[u] + r[v])
        shares.append(sum(gap(p, paths[v]) <= reach for p in pts) / len(pts))
    return round(sum(shares) / len(shares), 3)


def fewest_bends(a, b, mode):
    """The fewest bends a wire from a to b needs, seen from above: 0 if they line up along a direction the mode allows."""
    dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
    if min(dx, dy) < 0.3 or (mode != "breadboard" and abs(dx - dy) < 0.3):
        return 0
    return 1


def human(path, p, mode):
    """The author's own layout from human.json beside the project, scored like a route; None if there is none."""
    f = os.path.join(os.path.dirname(os.path.abspath(path)), "human.json")
    if not os.path.exists(f):
        return None
    with open(f) as fh:
        drawn = {w["id"]: [tuple(q) for q in w["path"]] for w in json.load(fh)["wires"]}
    sp, router = setup(p, log=lambda *_: None)
    ends = {wid: (pts[0], pts[-1]) for wid, pts in drawn.items()}
    shapes = {wid: check.shape(pts) for wid, pts in drawn.items()}
    over = 0
    for wid, pts in drawn.items():                          # drawn across a part body, away from its own pins
        for q in check.samples(pts, 0.25):
            if min(math.dist(q[:2], e[:2]) for e in ends[wid]) < 1.5:
                continue
            t = sp.turn(q)
            c = sp.cell(t[0], t[1])
            if 0 <= c[0] < sp.nx and 0 <= c[1] < sp.ny and router.over[:, c[0], c[1]].any():   # on any level
                over += 1
                break
    n = max(len(drawn), 1)
    cross = len(check.crossings(drawn, ends))
    out = {"crossings": cross, "crossings_per_wire": round(cross / n, 3),
           "extra_bends_per_wire": round(sum(max(0, shapes[w]["bends"] - fewest_bends(pts[0], pts[-1], mode))
                                             for w, pts in drawn.items()) / n, 3),
           "height_reversals_per_wire": round(sum(s["height_reversals"] for s in shapes.values()) / n, 3),
           "mean_detour": round(sum(s["detour"] for s in shapes.values()) / n, 2), "over_parts": over,
           "length_mm": round(sum(s["length_mm"] for s in shapes.values()))}
    out["cost"] = cost(out)
    return out


def one(job):
    name, path, settings, split = job
    head = {"split": split, "wires": 0}
    t = time.time()
    try:
        p = load_project(path)
        p["settings"] = {**p.get("settings", {}), **settings}
        head["wires"] = len(p["wires"])
        r = run(p, None, log=lambda *_: None)
    except Exception as e:                                     # a crash is a result too: show it, don't stop the rest
        return name, {**head, "passed": False, "error": f"{type(e).__name__}: {e}"[:200], "seconds": round(time.time() - t)}
    n = r["neatness"]
    out = {**head, "passed": r["passed"], "unrouted": len(r["problems"]["unrouted"]),
           "problems": sum(len(v) if isinstance(v, list) else 0 for k, v in r["problems"].items() if k != "unrouted"),
           "crossings": n["crossings"], "crossings_per_wire": round(n["crossings"] / max(len(p["wires"]), 1), 3),
           **{k: n[k] for k in ("bends_per_wire", "height_reversals_per_wire", "mean_detour")},
           "seconds": round(time.time() - t)}
    extra = sum(max(0, w["bends"] - fewest_bends(w["path"][0], w["path"][-1], r["mode"])) for w in r["wires"])
    out["extra_bends_per_wire"] = round(extra / max(len(r["wires"]), 1), 3)
    out["cost"] = cost(out)
    out["length_mm"] = round(sum(w["length_mm"] for w in r["wires"]))
    out["bundled"] = bundled(r["wires"])
    h = human(path, load_project(path), r["mode"])
    if h:
        out["human"] = h
    return name, out


def real_split(folder, name):
    try:
        with open(os.path.join(folder, "split.json")) as f:
            listed = json.load(f)
    except FileNotFoundError:
        listed = {}
    for split in ("tune", "test"):
        if name in listed.get(split, ()):
            return split
    return "test" if int(hashlib.sha1(name.encode()).hexdigest(), 16) % 3 == 0 else "tune"


def summary(results):
    """Per split: cases, passed, and the mean of each neatness column over the cases that passed."""
    out = {}
    for split in ("tune", "test"):
        rs = [r for r in results.values() if r["split"] == split]
        ok = [r for r in rs if r["passed"]]
        if rs:
            out[split] = {"cases": len(rs), "passed": len(ok),
                          **{k: round(sum(v) / len(v), 3) if v else None
                             for k in NEAT for v in [[r[k] for r in ok if r.get(k) is not None]]}}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seeds", type=int, default=3, help="generated cases per kind and split")
    ap.add_argument("--first", type=int, default=1, help="first tune seed")
    ap.add_argument("--kinds", default="breadboard,enclosure,breadboard-xl,enclosure-xl", help="generated kinds to run")
    ap.add_argument("--real", default=None, help="a folder with */project.json cases (git-ignored test/ works)")
    ap.add_argument("--split", default="all", choices=("tune", "test", "all"))
    ap.add_argument("--only", default=None, help="run only cases whose name contains this")
    ap.add_argument("--set", action="append", default=[], help="a setting for every case, like cross=25")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--json", default=None, help="also write all results to this file")
    ap.add_argument("--compare", default=None, help="a --json file from an earlier run: show what changed")
    a = ap.parse_args(argv)
    settings = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = float(v) if v.replace(".", "", 1).lstrip("-").isdigit() else v
    tmp = tempfile.mkdtemp(prefix="wire_anything-bench-")
    splits = ("tune", "test") if a.split == "all" else (a.split,)
    jobs = []
    for kind in [k for k in a.kinds.split(",") if k]:
        for split in splits:
            first = a.first if split == "tune" else TEST_SEED
            for s in range(first, first + a.seeds):
                jobs.append((f"{kind}-{s}", gen.make(kind, s, os.path.join(tmp, f"{kind}-{s}")), settings, split))
    if a.real:
        for path in sorted(glob.glob(os.path.join(a.real, "*", "project.json"))):
            name = os.path.basename(os.path.dirname(path))
            split = real_split(a.real, name)
            if split in splits:
                jobs.append((name, path, settings, split))
    if a.only:
        jobs = [j for j in jobs if a.only in j[0]]
    jobs.sort(key=lambda j: -os.path.getsize(j[1]))                 # big cases first, so the pool ends together
    with ProcessPoolExecutor(a.jobs) as ex:
        results = dict(sorted(ex.map(one, jobs), key=lambda kv: (kv[1]["split"], kv[0])))
    w = max(len(n) for n in results) + 2
    print("case".ljust(w) + " ".join(c[:10].rjust(10) for c in COLS))
    for name, r in results.items():
        if "error" in r:
            print(name.ljust(w) + f"{r['split']:>10} {r['wires']:>10} CRASH {r['error']}")
            continue
        print(name.ljust(w) + " ".join(str(r.get(c, "")).rjust(10) for c in COLS))
    vs = {n: r for n, r in results.items() if r.get("human") and r.get("passed")}
    if vs:
        print("\nAgainst the person who drew it (lower cost is neater; over parts: wires drawn across a chip):")
        print("case".ljust(w) + "".join(h.rjust(13) for h in ("cost ours", "cost human", "cross ours", "cross human",
                                                              "bends ours", "bends human", "length ours", "length hum.", "human over")))
        for n, r in vs.items():
            h = r["human"]
            print(n.ljust(w) + "".join(str(v).rjust(13) for v in (r["cost"], h["cost"], r["crossings"], h["crossings"],
                  r["extra_bends_per_wire"], h["extra_bends_per_wire"], r["length_mm"], h["length_mm"], h["over_parts"])))
        better = sum(r["cost"] < r["human"]["cost"] for r in vs.values())
        print(f"Neater than the drawing (lower cost) in {better} of {len(vs)} cases.")
    summ = summary(results)
    old = oldres = None
    if a.compare:
        with open(a.compare) as f:
            o = json.load(f)
        old, oldres = o.get("summary", {}), o.get("results", {})
    print()
    for split, s in summ.items():
        line = f"{split}: {s['passed']}/{s['cases']} pass. Mean over passing cases: " + \
               ", ".join(f"{k} {s[k]}" for k in NEAT)
        print(line)
        if old and split in old:
            o = old[split]
            print(f"  before: {o['passed']}/{o['cases']} pass, " + ", ".join(f"{k} {o.get(k)}" for k in NEAT))
            pairs = [(r["cost"], oldres[n]["cost"]) for n, r in results.items() if r["split"] == split and r["passed"]
                     and oldres.get(n, {}).get("passed") and oldres[n]["cost"] > 0]
            if pairs:
                g = math.exp(sum(math.log(max(c, 1e-3) / b) for c, b in pairs) / len(pairs))
                s["cost_ratio"] = round(g, 3)
                print(f"  cost now / before, geometric mean over {len(pairs)} cases passing in both: {g:.3f}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"settings": settings, "results": results, "summary": summ}, f, indent=1)
    return 0 if all(r["passed"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
