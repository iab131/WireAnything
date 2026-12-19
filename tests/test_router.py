"""Small made-up models that check the router keeps its promises. Run: pytest -q"""
import json
import math

import trimesh

import wire_anything
from wire_anything import route


def box(lo, hi):
    return trimesh.creation.box(bounds=[lo, hi])


def project(tmp, parts, pads, wires, **extra):
    files = []
    for k, (mesh, side) in enumerate(parts):
        f = tmp / f"part{k}.stl"
        mesh.export(f)
        files.append({"file": f.name, "side": side})
    p = {"parts": files, "pads": pads, "wires": wires, **extra}
    (tmp / "project.json").write_text(json.dumps(p))
    return str(tmp / "project.json")


def test_breadboard_goes_around_chips_square_and_flat(tmp_path):
    board = box((0, 0, 0), (60, 40, 8))
    chip_a = box((20, 12, 8), (30, 28, 12))
    chip_b = box((36, 12, 8), (46, 28, 12))
    top = 8.0
    pads = {"a.1": {"at": [5.08, 20.32, top]}, "b.1": {"at": [55.88, 20.32, top]},
            "a.2": {"at": [5.08, 15.24, top]}, "b.2": {"at": [55.88, 15.24, top]},
            "a.3": {"at": [5.08, 25.4, top]}, "b.3": {"at": [55.88, 25.4, top]}}
    wires = [{"id": f"W{k}", "from": f"a.{k}", "to": f"b.{k}", "colour": c} for k, c in ((1, "blue"), (2, "black"), (3, "red"))]
    path = project(tmp_path, [(board, "base"), (chip_a, "base"), (chip_b, "base")], pads, wires,
                   mode="breadboard", grid_mm=1.27, wire_diameter_mm=1.0)
    rep = wire_anything.run(path, str(tmp_path / "out"), log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    assert rep["neatness"]["crossings"] == 0
    for w in rep["wires"]:
        pts = w["path"]
        for a, b in zip(pts, pts[1:]):
            assert abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6, f"{w['id']} runs at an angle"
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            over_chip = any(x0 - 0.5 < mid[0] < x1 + 0.5 and 12 - 0.5 < mid[1] < 28 + 0.5 for x0, x1 in ((20, 30), (36, 46)))
            assert not over_chip or max(a[2], b[2]) < 8.0 + 1.0 + 0.2, f"{w['id']} goes over a chip"
        assert w["height_reversals"] == 0
        assert w["cut_mm"] % 2.54 < 1e-6 or 2.54 - w["cut_mm"] % 2.54 < 1e-6
    for f in ("result.json", "cutlist.csv", "wires.stl", "wires.glb", "top.svg"):
        assert (tmp_path / "out" / f).exists()


def test_enclosure_climbs_over_a_part_under_the_lid_and_stays_flat_on_top(tmp_path):
    base = box((0, 0, 0), (50, 30, 2))
    block = box((20, 0, 2), (30, 30, 4))                     # a 2 mm tall part across the whole way
    lid = trimesh.boolean.difference([box((-1, -1, 2), (51, 31, 9)), box((1, 1, 1.9), (49, 29, 7))])
    pads = {"a.1": {"at": [5, 15, 2.3], "exit": [1, 0]}, "b.1": {"at": [45, 15, 2.3], "exit": [-1, 0]}}
    wires = [{"id": "A", "from": "a.1", "to": "b.1", "colour": "green"}]
    path = project(tmp_path, [(base, "base"), (block, "base"), (lid, "lid")], pads, wires, grid_mm=0.5, wire_diameter_mm=0.5)
    rep = wire_anything.run(path, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    w = rep["wires"][0]
    assert max(p[2] for p in w["path"]) < 7 - 0.25           # under the lid
    assert max(p[2] for p in w["path"]) > 4                  # over the block
    assert w["height_reversals"] <= 2                        # up over the block and down once: no bobbing
    top = [p for p in w["path"] if p[2] > 4]
    assert len({round(p[2], 3) for p in top}) == 1 and min(p[0] for p in top) > 15, \
        "one height across the block, climbing only near it"


def test_crossing_wires_go_over_each_other_and_not_through(tmp_path):
    base = box((0, 0, 0), (40, 40, 2))
    z = 2.3
    pads = {"h.a": {"at": [3, 20, z]}, "h.b": {"at": [37, 20, z]}, "v.a": {"at": [20, 3, z]}, "v.b": {"at": [20, 37, z]}}
    wires = [{"id": "H", "from": "h.a", "to": "h.b"}, {"id": "V", "from": "v.a", "to": "v.b"}]
    path = project(tmp_path, [(base, "base")], pads, wires)
    rep = wire_anything.run(path, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    assert rep["neatness"]["crossings"] == 1
    assert all(w["height_reversals"] <= 2 for w in rep["wires"])
    assert all(w["bends"] == 0 for w in rep["wires"]), [w["bends"] for w in rep["wires"]]


def test_unknown_pad_is_an_error(tmp_path):
    path = project(tmp_path, [(box((0, 0, 0), (10, 10, 1)), "base")], {"a": {"at": [1, 1, 1]}},
                   [{"id": "X", "from": "a", "to": "nope"}])
    try:
        wire_anything.run(path, None, log=lambda *_: None)
    except ValueError as e:
        assert "nope" in str(e)
    else:
        raise AssertionError("expected an error")


def test_generated_breadboard_passes(tmp_path):
    from wire_anything import gen
    rep = wire_anything.run(gen.make("breadboard", 1, str(tmp_path / "bb")), None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    assert not rep["problems"]["unrouted"]


def test_routing_every_wire_together_settles_with_no_wire_in_anothers_way(tmp_path):
    import json
    from wire_anything import gen
    path = gen.make("enclosure", 1, str(tmp_path / "en"))
    p = json.load(open(path))
    p["settings"] = {"together": True}
    json.dump(p, open(path, "w"))
    logs = []
    rep = wire_anything.run(path, None, log=logs.append)
    assert rep["passed"], rep["problems"]
    assert any("together, round" in m for m in logs) and logs[[k for k, m in enumerate(logs) if "together" in m][-1]].endswith(
        ": 0 wires run where another one is"), "the rounds end with no wire in another's way"


def test_generated_large_cases_have_real_build_sizes(tmp_path):
    import json
    from wire_anything import gen
    for kind in ("breadboard-xl", "enclosure-xl"):
        for seed in (1, 2):
            p = json.load(open(gen.make(kind, seed, str(tmp_path / f"{kind}-{seed}"))))
            assert 50 <= len(p["wires"]) <= 150, (kind, seed, len(p["wires"]))
            ends = [e for w in p["wires"] for e in (w["from"], w["to"])]
            assert len(ends) == len(set(ends))                 # each pin and rail spot takes one wire
            assert all(w["from"] in p["pads"] and w["to"] in p["pads"] for w in p["wires"])


def test_wire_climbs_straight_up_through_a_hole_in_a_shelf(tmp_path):
    base = box((0, 0, 0), (30, 20, 2))
    shelf = trimesh.boolean.difference([box((0, 0, 6), (30, 20, 8)), box((13, 8, 5), (17, 12, 9))])   # a 4 mm hole
    lid = trimesh.boolean.difference([box((-1, -1, 2), (31, 21, 14)), box((1, 1, 1.9), (29, 19, 12))])
    pads = {"lo.1": {"at": [5, 10, 2.3], "exit": [1, 0]}, "hi.1": {"at": [25, 10, 8.3], "exit": [-1, 0]}}
    wires = [{"id": "A", "from": "lo.1", "to": "hi.1", "colour": "red"}]
    path = project(tmp_path, [(base, "base"), (shelf, "base"), (lid, "lid")], pads, wires, grid_mm=0.5, wire_diameter_mm=0.5)
    rep = wire_anything.run(path, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    pts = rep["wires"][0]["path"]
    at_shelf = [q for a, b in zip(pts, pts[1:]) for t in range(21)
                for q in [[a[k] + (b[k] - a[k]) * t / 20 for k in range(3)]] if 6 - 0.25 < q[2] < 8 + 0.25]
    assert at_shelf and all(13 < q[0] < 17 and 8 < q[1] < 12 for q in at_shelf), "the wire changes level only inside the hole"


def test_wire_leaves_a_pin_near_a_part_edge_over_the_edge_not_through_it(tmp_path):
    base = box((0, 0, 0), (40, 30, 2))
    part = box((10, 10, 2), (20, 20, 5))                     # 3 mm tall; its pin sits 0.8 mm in from the edge
    lid = trimesh.boolean.difference([box((-1, -1, 2), (41, 31, 10)), box((1, 1, 1.9), (39, 29, 8))])
    pads = {"p.1": {"at": [19.2, 15, 5.3], "exit": [1, 0]}, "q.1": {"at": [32, 15, 2.3], "exit": [-1, 0]}}
    wires = [{"id": "A", "from": "p.1", "to": "q.1", "colour": "red"}]
    path = project(tmp_path, [(base, "base"), (part, "base"), (lid, "lid")], pads, wires, grid_mm=0.5, wire_diameter_mm=0.5)
    rep = wire_anything.run(path, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]


def test_simplify_keeps_a_bend_at_a_repeated_point():
    from wire_anything.route import simplify
    assert simplify([(0, 0, 1), (1, 0, 1), (2, 0, 3), (2, 0, 3), (1, 0, 8)]) == [(0, 0, 1), (1, 0, 1), (2, 0, 3), (1, 0, 8)]


def plate_with_lid(tmp_path, pads, wires, **extra):
    tmp_path.mkdir(parents=True, exist_ok=True)
    base = box((0, 0, 0), (50, 30, 2))
    lid = trimesh.boolean.difference([box((-1, -1, 2), (51, 31, 9)), box((1, 1, 1.9), (49, 29, 7))])
    return project(tmp_path, [(base, "base"), (lid, "lid")], pads, wires, **{"grid_mm": 0.5, "wire_diameter_mm": 0.5, **extra})


def points(rep, wid, step=0.2):
    pts = next(w["path"] for w in rep["wires"] if w["id"] == wid)
    return [[a[k] + (b[k] - a[k]) * t / 10 for k in range(3)] for a, b in zip(pts, pts[1:]) for t in range(11)]


def test_keepout_via_and_locked_wire(tmp_path):
    pads = {"p.a": {"at": [5, 15, 2.3]}, "p.b": {"at": [45, 15, 2.3]}, "q.a": {"at": [5, 5, 2.3]}, "q.b": {"at": [45, 5, 2.3]}}
    straight = [{"id": "A", "from": "p.a", "to": "p.b"}]

    keep = {"box": [[20, 8, 0], [30, 22, 10]]}                          # right across the straight way
    rep = wire_anything.run(plate_with_lid(tmp_path / "k", pads, straight, keepouts=[keep]), None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    assert not any(20 < q[0] < 30 and 8 < q[1] < 22 for q in points(rep, "A")), "a wire ran over the keep-out box"

    via = [{"id": "A", "from": "p.a", "to": "p.b", "via": [[25, 26, 2.3]]}]
    rep = wire_anything.run(plate_with_lid(tmp_path / "v", pads, via), None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    assert min(math.dist(q[:2], (25, 26)) for q in points(rep, "A")) < 1.0, "the wire missed its point"

    first = rep["wires"][0]["path"]                                     # lock that path, then add a wire across it
    locked = [{"id": "A", "from": "p.a", "to": "p.b", "locked": True, "path": first}, {"id": "B", "from": "q.a", "to": "q.b"}]
    rep = wire_anything.run(plate_with_lid(tmp_path / "l", pads, locked), None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    a = points(rep, "A")
    assert max(min(math.dist(q[:2], p[:2]) for p in a) for q in [[x, y] for x, y, _ in first]) < 0.6, "the locked wire moved"
    assert next(w for w in rep["wires"] if w["id"] == "A")["path"] == first          # exactly its own path

    over = [{"box": [[20, 20, 0], [30, 30, 10]]}]                       # a keep-out drawn over it since: routed again
    rep = wire_anything.run(plate_with_lid(tmp_path / "o", pads, locked, keepouts=over), None, log=lambda *_: None)
    assert rep["passed"] and not any(20 < q[0] < 30 and 20 < q[1] < 30 for q in points(rep, "A"))

    moved = {**pads, "p.b": {"at": [45, 10, 2.3]}}                    # its pin moved since: routed again, not kept
    rep = wire_anything.run(plate_with_lid(tmp_path / "m", moved, locked), None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
    assert next(w for w in rep["wires"] if w["id"] == "A")["path"][-1][:2] == [45, 10]


def test_grooves_are_cut_under_wires_on_the_floor(tmp_path):
    pads = {"p.a": {"at": [5, 15, 2.3]}, "p.b": {"at": [45, 15, 2.3]}}
    path = plate_with_lid(tmp_path, pads, [{"id": "A", "from": "p.a", "to": "p.b"}])
    rep = wire_anything.run(path, str(tmp_path / "out"), log=lambda *_: None, formats=("grooves",))
    assert rep["passed"]
    cut = trimesh.load(tmp_path / "out" / "base_grooved.stl")
    plate = 50 * 30 * 2
    assert cut.is_watertight and plate - 40 * 0.5 < cut.volume < plate - 5, cut.volume   # a groove about 40 mm long


def test_locking_a_wire_keeps_the_wires_it_crossed_where_they_were(tmp_path):
    pads = {"a.1": {"at": [5, 15, 2.3]}, "a.2": {"at": [45, 15, 2.3]}, "b.1": {"at": [25, 3, 2.3]}, "b.2": {"at": [25, 27, 2.3]}}
    wires = [{"id": "A", "from": "a.1", "to": "a.2"}, {"id": "B", "from": "b.1", "to": "b.2"}]
    rep = wire_anything.run(plate_with_lid(tmp_path / "1", pads, wires), None, log=lambda *_: None)
    top = {w["id"]: max(q[2] for q in w["path"]) for w in rep["wires"]}
    over = max(top, key=top.get)                                        # the one that goes over the other
    path = next(w["path"] for w in rep["wires"] if w["id"] == over)
    locked = [{**w, "locked": True, "path": path} if w["id"] == over else w for w in wires]
    rep = wire_anything.run(plate_with_lid(tmp_path / "2", pads, locked), None, log=lambda *_: None)
    under = next(w for w in rep["wires"] if w["id"] != over)
    assert rep["passed"] and max(q[2] for q in under["path"]) <= top[under["id"]] + 0.01


def test_a_pin_inside_a_keepout_area_can_still_be_reached(tmp_path):
    pads = {"p.a": {"at": [5, 15, 2.3]}, "p.b": {"at": [25, 15, 2.3]}}
    rep = wire_anything.run(plate_with_lid(tmp_path, pads, [{"id": "A", "from": "p.a", "to": "p.b"}],
                                       keepouts=[{"box": [[15, 5, 0], [35, 25, 10]]}]), None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]


def test_mates_are_wires_that_start_and_end_near_each_other():
    ends = {"A": ((0, 0, 0), (50, 0, 0)), "B": ((0, 3, 0), (50, 5, 0)),   # 3 and 5 mm apart over 50 mm: mates
            "C": ((50, 2, 0), (0, 2, 0)),                                # the same, drawn the other way round
            "D": ((0, 20, 0), (50, 20, 0)),                              # 20 mm off: not
            "E": ((0, 1, 0), (5, 1, 0))}                                 # starts near, but short: not
    m = route.mates(ends)
    assert m["A"] == {"B", "C"} and m["C"] == {"A", "B"} and not m["D"] and not m["E"]


def test_a_coarse_grid_still_has_a_lane_beside_each_wire(tmp_path):
    board = box((0, 0, 0), (40, 20, 8))
    pads = {"a.1": {"at": [5.08, 10.16, 8.0]}, "b.1": {"at": [35.56, 10.16, 8.0]}}
    path = project(tmp_path, [(board, "base")], pads, [{"id": "W1", "from": "a.1", "to": "b.1"}],
                   mode="breadboard", grid_mm=1.27, wire_diameter_mm=0.8)
    _, router = wire_anything.setup(wire_anything.load_project(path), log=lambda *_: None)
    router.route_all(log=lambda *_: None)
    assert router.near.sum() > 0                                  # else hug and bundle never apply on this grid


def test_failures_carry_a_code_and_routing_reports_progress(tmp_path):
    pads = {"g.1": {"at": [25, 15, 2.3]}, **{f"p.{k}": {"at": [5 + 10 * k, 5, 2.3]} for k in range(5)}}
    wires = [{"id": f"W{k}", "from": f"p.{k}", "to": "g.1"} for k in range(5)]
    seen = []
    rep = wire_anything.run(plate_with_lid(tmp_path / "s", pads, wires, wire_diameter_mm=1.6), None,
                            log=lambda *_: None, progress=seen.append)   # 5 thick wires on one pad: too tall a pile
    [f] = rep["failures"]
    assert f["code"] == "stack_too_tall" and f["pad"] == "g.1" and sorted(f["wires"]) == [w["id"] for w in wires]
    assert rep["problems"]["piles_too_tall"][0]["code"] == "stack_too_tall"
    first = [e for e in seen if "pass" not in e]
    assert [e["done"] for e in first] == [1, 2, 3, 4, 5] and {e["total"] for e in first} == {5}
    assert sorted(e["wire"] for e in first) == [w["id"] for w in wires]
    assert all(e["pass"] >= 1 for e in seen[5:])

    pads = {"p.a": {"at": [5, 15, 2.3]}, "p.b": {"at": [45, 15, 2.3]}}
    rep = wire_anything.run(plate_with_lid(tmp_path / "k", pads, [{"id": "A", "from": "p.a", "to": "p.b"}],
                                           keepouts=[{"box": [[20, -5, 0], [30, 35, 10]]}]), None, log=lambda *_: None)
    assert [(f["code"], f["wire"]) for f in rep["failures"]] == [("keepout_area", "A")]   # a wall right across


def test_coded_lists_every_problem_once():
    problems = {"unrouted": [{"wire": "A", "from": "a", "to": "b", "why": "w", "code": "crowded"}],
                "into_parts_or_lid": [{"wire": "B", "what": "into the lid", "at": [1, 2, 3], "code": "into_lid"}],
                "wires_through_each_other": [{"wires": ["B", "C"], "at": [4, 5, 6], "code": "through_wire"}],
                "piles_too_tall": [{"code": "stack_too_tall", "at": [7, 8], "wires": 3, "ids": ["A", "B", "C"],
                                    "pad": "U.1", "thickness_mm": 3, "gap_mm": 2}],
                "check": ["part x: too small"]}
    out = wire_anything.coded(problems)
    assert [f["code"] for f in out] == ["crowded", "into_lid", "through_wire", "stack_too_tall", "check_error"]
    assert out[1]["at"] == [1, 2, 3] and out[2]["wires"] == ["B", "C"] and out[3]["pad"] == "U.1"


def test_breadboard_library_boards_route_from_the_holes_beside_them(tmp_path):
    """An Uno beside a half breadboard, a BME280 on it: each pin's pad is the hole just past its board's edge, at the
    height the board rests on, so jumpers never lie on a board's top, and every wire routes."""
    p = {"mode": "breadboard", "grid_mm": 1.27, "wire_diameter_mm": 1.0,
         "parts": [{"name": "breadboard", "box": [[0, 0, -8.5], [82.6, 54.6, 0]]},
                   {"name": "table beside", "box": [[-90, -10, -1], [0, 65, 0]]}],
         "boards": [{"ref": "UNO", "part": "arduino-uno-r3", "at": [-45, 27.3, 0]},
                    {"ref": "BME", "part": "adafruit-bme280", "at": [41.91, 27.94, 0], "rotate": 90}],
         "wires": [{"id": "W1", "from": "UNO.5", "to": "BME.1"}, {"id": "W2", "from": "UNO.6", "to": "BME.3"},
                   {"id": "W3", "from": "UNO.31", "to": "BME.6"}, {"id": "W4", "from": "UNO.32", "to": "BME.4"}]}
    (tmp_path / "project.json").write_text(json.dumps(p))
    loaded = wire_anything.load_project(str(tmp_path / "project.json"))
    assert loaded["pads"]["BME.1"]["at"] == [53.34, 20.32, 0.55]    # pin at x 48.26, edge at 50.8: two holes out
    report = wire_anything.run(loaded, log=lambda *a: None)
    assert report["passed"], report["problems"]


def test_crossing_through_a_corner_or_along_a_shared_stretch_is_counted():
    from wire_anything import check
    flat = [(0, 0, 0), (10, 0, 0)]
    paths = {"A": flat,
             "B": [(4, 5, 0), (4, 0, 0), (6, 0, 0), (6, -5, 0)],    # along A for 2 mm, in above, out below: crosses
             "C": [(8, 5, 0), (8, 0, 0), (9, 0, 0), (9, 5, 0)]}     # touches A and turns back: no crossing
    ends = {w: (p[0], p[-1]) for w, p in paths.items()}
    assert [c[:2] for c in check.crossings(paths, ends, shared=0.1)] == [("A", "B")]


def test_report_notes_a_wire_that_goes_the_long_way_round():
    w = {"id": "W1", "from": "A.1", "to": "B.1", "length_mm": 196.0, "detour": 3.5}
    short = {**w, "id": "W2", "length_mm": 30.0, "detour": 3.0}           # far round, but only 20 mm extra
    notes = wire_anything.long_way({"wires": [w, short]})
    assert len(notes) == 1 and notes[0].startswith("NOTE W1") and "56 mm apart" in notes[0]


def test_animate_writes_a_page_with_every_wire(tmp_path):
    import json
    from wire_anything import animate, gen
    path = gen.make("enclosure", 1, str(tmp_path / "en"))
    wire_anything.run(path, str(tmp_path / "out"), log=lambda *_: None)
    assert animate.main(["animate", path, str(tmp_path / "out")]) == 0
    page = (tmp_path / "out" / "animate.html").read_text()
    data = json.loads(page.split("const D = ", 1)[1].split(";\n", 1)[0])
    assert len(data["wires"]) == len(json.load(open(path))["wires"]) and data["parts"] and not data["rounds"]


def test_2d_routing_goes_round_a_part_on_the_floor_where_3d_climbs_over_it(tmp_path):
    base = box((0, 0, 0), (50, 30, 2))
    block = box((20, 0, 2), (30, 24, 4))                     # a 2 mm tall part with a gap beside it
    lid = trimesh.boolean.difference([box((-1, -1, 2), (51, 31, 9)), box((1, 1, 1.9), (49, 29, 7))])
    pads = {"a.1": {"at": [5, 8, 2.3], "exit": [1, 0]}, "b.1": {"at": [45, 8, 2.3], "exit": [-1, 0]}}
    top = {}
    for routing in ("3d", "2d"):
        (tmp_path / routing).mkdir()
        path = project(tmp_path / routing, [(base, "base"), (block, "base"), (lid, "lid")], pads,
                       [{"id": "A", "from": "a.1", "to": "b.1"}], grid_mm=0.5, wire_diameter_mm=0.5,
                       settings={"routing": routing})
        rep = wire_anything.run(path, None, log=lambda *_: None)
        assert rep["passed"] and rep["routing"] == routing, rep["problems"]
        top[routing] = max(p[2] for p in rep["wires"][0]["path"])
    assert top["3d"] > 4 > top["2d"], top                    # 3d over the block, 2d round it


def test_unknown_routing_is_an_error(tmp_path):
    path = plate_with_lid(tmp_path, {"a.1": {"at": [5, 15, 2.3]}, "b.1": {"at": [45, 15, 2.3]}},
                          [{"id": "A", "from": "a.1", "to": "b.1"}], settings={"routing": "flat"})
    try:
        wire_anything.run(path, None, log=lambda *_: None)
    except ValueError as e:
        assert "routing must be one of" in str(e)
    else:
        raise AssertionError("routing 'flat' was accepted")
