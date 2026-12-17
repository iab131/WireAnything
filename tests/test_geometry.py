"""inspect, split, probe, and the part keys scale and move. Run: pytest -q tests/test_geometry.py"""
import json

import numpy as np
import pytest
import trimesh

import wire_anything
from wire_anything import geometry
from wire_anything.model import part_mesh


def tray(tmp):
    """A 60 x 40 base with a 2 mm floor and a 6 mm tall post (two pieces in one STL), and a lid printed beside it."""
    base = trimesh.util.concatenate([trimesh.creation.box(bounds=[(0, 0, 0), (60, 40, 2)]),
                                     trimesh.creation.box(bounds=[(10, 10, 2), (14, 14, 8)])])
    base.export(tmp / "base.stl")
    trimesh.creation.box(bounds=[(100, 0, 0), (160, 40, 2)]).export(tmp / "lid.stl")


def project(tmp, **extra):
    tray(tmp)
    p = {"parts": [{"file": "base.stl", "side": "base"}, {"file": "lid.stl", "side": "lid", "move": [-100, 0, 20]}],
         "wire_diameter_mm": 1.0, **extra}
    (tmp / "project.json").write_text(json.dumps(p))
    return str(tmp / "project.json")


def run(capsys, *argv):
    code = geometry.main(list(argv))
    return code, capsys.readouterr().out


def test_inspect_file(tmp_path, capsys):
    tray(tmp_path)
    code, out = run(capsys, "inspect", str(tmp_path / "base.stl"))
    assert code == 0
    assert "size: 60 40 8 mm" in out and "units: looks like mm" in out
    assert "bodies: 2 separate connected pieces" in out and "loads as ONE part" in out
    levels = [line for line in out.splitlines() if line.startswith("level:")]
    assert [line.split()[2] for line in levels] == ["2.00", "8.00"]           # the floor and the post top
    assert "area 2400.0 mm2" in levels[0] and "x 10.00 to 14.00" in levels[1]


def test_inspect_metres_and_up(tmp_path, capsys):
    trimesh.creation.box(bounds=[(0, 0, 0), (0.1, 0.05, 0.02)]).export(tmp_path / "m.stl")
    code, out = run(capsys, "inspect", str(tmp_path / "m.stl"), "--up", "x")
    assert code == 0 and "almost surely in metres" in out and '"scale": 1000' in out
    assert "level:" not in out and "flat levels: skipped" in out and "--scale 1000" in out   # no useless 0 mm levels
    code, out = run(capsys, "inspect", str(tmp_path / "m.stl"), "--up", "x", "--scale", "1000")
    assert "flat levels facing +x" in out and "level: x 100.00 mm" in out
    assert run(capsys, "inspect", str(tmp_path / "m.stl"), "--up", "w")[0] == 2


def test_assembly_bodies_and_split(tmp_path, capsys):
    scene = trimesh.Scene()
    scene.add_geometry(trimesh.creation.box(bounds=[(0, 0, 0), (10, 10, 2)]), node_name="Floor plate:1")
    scene.add_geometry(trimesh.creation.box(bounds=[(0, 0, 0), (2, 2, 2)]), node_name="Post/1",
                       transform=trimesh.transformations.translation_matrix((4, 4, 2)))
    scene.export(tmp_path / "a.glb")
    found, kind = geometry.bodies(str(tmp_path / "a.glb"))
    assert kind == "assembly" and sorted(n for n, _ in found) == ["Floor plate:1", "Post/1"]
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "Post_1.stl").write_text("keep me")
    code, out = run(capsys, "split", str(tmp_path / "a.glb"), str(tmp_path / "out"), "--scale", "2")
    assert code == 0
    assert (tmp_path / "out" / "Post_1.stl").read_text() == "keep me"               # never overwritten
    post = trimesh.load(tmp_path / "out" / "Post_1_2.stl")
    assert np.allclose(post.bounds, [(8, 8, 4), (12, 12, 8)])                       # placed, then scaled
    assert "Floor_plate_1.stl,Floor plate:1,[0 0 0] to [20 20 4],yes" in out
    assert "in the file's own units (only STEP is converted), times 2" in out and "metres" not in out


def test_split_warns_on_metres(tmp_path, capsys):
    trimesh.creation.box(bounds=[(0, 0, 0), (0.1234, 0.05, 0.02)]).export(tmp_path / "m.stl")
    code, out = run(capsys, "split", str(tmp_path / "m.stl"), str(tmp_path / "out"))
    assert code == 0 and "in mm" not in out
    assert "looks like metres: rerun with --scale 1000 (and put no scale on the pieces)" in out
    assert f"{tmp_path / 'out' / 'm.stl'},m.stl,[0 0 0] to [0.1234 0.05 0.02],yes" in out   # not m.stl.stl, not 0.12
    code, out = run(capsys, "inspect", str(tmp_path / "m.stl"))
    assert "size: 0.1234 0.05 0.02 mm" in out


def test_inspect_rounds_bounds_and_sums_up_many_bodies(tmp_path, capsys):
    boxes = [trimesh.creation.box(bounds=[(0, 0, 0), (40, 40, 2)]).apply_translation((1.49e-06, 0, 0))]
    boxes += [trimesh.creation.box(bounds=[(0, 0, 0), (1, 1, 1 + k / 100)]).apply_translation((3 * k, 50, 0))
              for k in range(25)]
    trimesh.util.concatenate(boxes).export(tmp_path / "many.stl")
    code, out = run(capsys, "inspect", str(tmp_path / "many.stl"))
    assert code == 0 and "e-0" not in out
    assert "bounds: [0 0 0] to [73 51 2] mm" in out and "size: 73 51 2 mm" in out
    assert len([line for line in out.splitlines() if line.startswith("body:")]) == 20
    assert "rest: 6 smaller bodies, none over 1.05 mm across and 1.05 mm tall along the up axis" in out
    code, out = run(capsys, "inspect", str(tmp_path / "many.stl"), "--up", "x")
    assert "none over 1.05 mm across and 1 mm tall along the up axis" in out


def test_components():
    two = trimesh.util.concatenate([trimesh.creation.box(bounds=[(0, 0, 0), (1, 1, 1)]),
                                    trimesh.creation.icosphere(radius=0.5).apply_translation((5, 0, 0)),
                                    trimesh.creation.box(bounds=[(10, 0, 0), (13, 3, 3)])])
    pieces = geometry.components(two)
    assert [len(p.faces) for p in pieces] == [12, 12, 1280]                         # biggest box first
    assert all(p.is_watertight for p in pieces)


def test_scale_and_move(tmp_path):
    tray(tmp_path)
    m = part_mesh({"file": str(tmp_path / "base.stl"), "scale": [2, 1, 0.5], "move": [1, 2, 3]})
    assert np.allclose(m.bounds, [(1, 2, 3), (121, 42, 7)])
    part = {"file": str(tmp_path / "base.stl"), "scale": 10}
    assert np.allclose(part_mesh(part).bounds, part_mesh(part).bounds)              # read fresh: never scaled twice
    p = wire_anything.load_project(project(tmp_path))
    sp, _ = wire_anything.setup(p, log=lambda *_: None)
    assert sp.has_lid and sp.inside.sum() > 0                                       # the moved lid sits over the base


@pytest.mark.parametrize("part, msg", [({"file": "base.stl", "scale": 0}, "above 0"),
                                       ({"file": "base.stl", "scale": [1, 2]}, "a number or [sx, sy, sz]"),
                                       ({"file": "base.stl", "move": [1, 2]}, "[dx, dy, dz]"),
                                       ({"file": "base.stl", "move": True}, "[dx, dy, dz]"),
                                       ({"box": [[0, 0, 0], [1, 1, 1]], "scale": 2}, "file parts only")])
def test_bad_keys(tmp_path, part, msg):
    tray(tmp_path)
    (tmp_path / "p.json").write_text(json.dumps({"parts": [part]}))
    with pytest.raises(ValueError, match=msg.replace("[", r"\[").replace("]", r"\]")):
        wire_anything.load_project(str(tmp_path / "p.json"))


def test_inspect_project(tmp_path, capsys):
    path = project(tmp_path)
    code, out = run(capsys, "inspect", path)
    assert code == 0 and "lid 'lid': over the base (100%" in out
    assert "part: 'lid' file, side lid, bounds [0 0 20] to [60 40 22] mm" in out
    raw = json.loads(open(path).read())
    del raw["parts"][1]["move"]
    open(path, "w").write(json.dumps(raw))
    assert "lies BESIDE the base" in run(capsys, "inspect", path)[1]


def test_inspect_as_data(tmp_path):
    path = project(tmp_path)
    d = geometry.inspect(str(tmp_path / "base.stl"))
    assert d["units"] == "mm" and d["largest_mm"] == 60 and d["size"] == [60, 40, 8]
    assert [b["triangles"] for b in d["bodies"]] == [12, 12] and all(b["watertight"] for b in d["bodies"])
    assert [q["height"] for q in d["levels"]] == [2, 8] and d["levels"][1]["extent"]["x"] == [10, 14]
    raw = json.loads(open(path).read())
    del raw["parts"][1]["move"]                                         # the lid lies beside the base, on the bed
    open(path, "w").write(json.dumps(raw))
    d = geometry.inspect(path)
    assert [(q["name"], q["side"]) for q in d["parts"]] == [("base", "base"), ("lid", "lid")]
    [lid] = d["lids"]
    assert lid["placement"] == "beside" and lid["suggest_move"] == [-100, 0, 8]   # centred over it, on its top
    raw["parts"][1]["move"] = lid["suggest_move"]
    open(path, "w").write(json.dumps(raw))
    assert geometry.inspect(path)["lids"][0] == {"name": "lid", "placement": "over", "cover": 1.0, "lowest": 8.0,
                                                  "too_low": False, "suggest_move": None}
    json.dumps(d)                                                       # plain data, ready for JSON


def test_probe(tmp_path, capsys):
    path = project(tmp_path, clearance_mm=0.1)
    code, out = run(capsys, "probe", path, "30", "20")
    assert code == 0
    assert "crosses: 'base' side base, solid z 0.00 to 2.00" in out
    assert "gap: z 2.00 to 20.00 (18.00 mm tall), a wire fits" in out
    assert "pad: z 2.60 mm" in out and "world point [30 20 2.6]" in out       # floor + 0.5 radius + 0.1 clearance
    assert "floor: z 8.00" in run(capsys, "probe", path, "12", "12")[1]           # on the post
    assert run(capsys, "probe", path, "300", "0")[0] == 1                           # off every part
    assert run(capsys, "probe", path, "x", "0")[0] == 2


def test_probe_turned_base(tmp_path, capsys):
    """base_normal +x: X, Y are in the base's frame and the world point comes back in the model's frame."""
    trimesh.creation.box(bounds=[(0, 0, 0), (3, 40, 30)]).export(tmp_path / "wall.stl")
    (tmp_path / "p.json").write_text(json.dumps({"parts": [{"file": "wall.stl"}], "base_normal": [1, 0, 0]}))
    rot = wire_anything.model.frame_for((1, 0, 0))
    x, y, _ = rot @ (0, 20, 15)
    code, out = run(capsys, "probe", str(tmp_path / "p.json"), str(x), str(y))
    assert code == 0 and "floor: z 3.00" in out
    assert "world point [3.3 20 15]" in out


def boxes(tmp, parts, **extra):
    (tmp / "p.json").write_text(json.dumps({"parts": parts, **extra}))
    return str(tmp / "p.json")


def test_probe_skips_a_gap_too_low(tmp_path, capsys):
    """The pad goes on the first gap the wire fits in, not on a 0.3 mm slit under it."""
    path = boxes(tmp_path, [{"name": "a", "box": [[0, 0, 0], [50, 50, 2]]}, {"name": "b", "box": [[0, 0, 2.3], [50, 50, 5]]},
                            {"name": "lid", "side": "lid", "box": [[0, 0, 20], [50, 50, 22]]}])
    code, out = run(capsys, "probe", path, "25", "25")
    assert code == 0 and "too low" in out and "floor: z 5.00" in out and "pad: z 5.30" in out
    assert "router: at grid spot x 25.00 y 25.00 a wire centre may sit from z 5.30 to 19.70" in out
    path = boxes(tmp_path, [{"name": "a", "box": [[0, 0, 0], [50, 50, 2]]}, {"name": "b", "box": [[0, 0, 2.3], [50, 50, 5]]}],
                 wire_diameter_mm=3)
    code, out = run(capsys, "probe", path, "25", "25")
    assert code == 0                                                                # open above: a wire fits there
    path = boxes(tmp_path, [{"name": "a", "box": [[0, 0, 0], [50, 50, 2]]},
                            {"name": "lid", "side": "lid", "box": [[0, 0, 2.3], [50, 50, 5]]}])
    code, out = run(capsys, "probe", path, "25", "25")
    assert code == 1 and "floor: none" in out and "pad:" not in out


def test_probe_near_a_wall_asks_the_router(tmp_path, capsys):
    """The bare line has a gap, but the wire's own width reaches the wall: the router has no room there."""
    path = boxes(tmp_path, [{"name": "floor", "box": [[0, 0, 0], [50, 50, 2]]}, {"name": "wall", "box": [[0, 0, 2], [2.2, 50, 20]]},
                            {"name": "lid", "side": "lid", "box": [[0, 0, 20], [50, 50, 22]]}], wire_diameter_mm=1.0)
    code, out = run(capsys, "probe", path, "2.6", "25")
    assert "a wire fits" in out and "router has NO room" in out and code == 1
    assert run(capsys, "probe", path, "10", "25")[0] == 0


def test_probe_world_point_and_axes(tmp_path, capsys):
    """base_normal -z: the header names the world axes, and --world takes a model point."""
    path = boxes(tmp_path, [{"name": "a", "box": [[0, 0, 0], [50, 50, 2]]}], base_normal=[0, 0, -1])
    code, out = run(capsys, "probe", path, "--world", "10", "40", "0")
    assert code == 0 and "base y = world -y" in out and "x 10.00 y -40.00" in out
    assert "crosses: 'a' side base" in out
    assert "line (world): from [10 40 0]" in out


def test_inspect_up_reports_world_axes(tmp_path, capsys):
    trimesh.creation.box(bounds=[(0, 0, 0), (10, 20, 30)]).export(tmp_path / "b.stl")
    out = run(capsys, "inspect", str(tmp_path / "b.stl"), "--up", "x")[1]
    assert "level: x 10.00 mm, area 600.0 mm2, y 0.00 to 20.00, z 0.00 to 30.00" in out
    out = run(capsys, "inspect", str(tmp_path / "b.stl"), "--up", "-z")[1]
    assert "level: z 0.00 mm, area 200.0 mm2, x 0.00 to 10.00, y 0.00 to 20.00" in out


def test_inspect_tilted_floor_is_one_slope(tmp_path, capsys):
    slab = trimesh.creation.box(bounds=[(0, 0, 0), (100, 60, 2)]).subdivide().subdivide().subdivide()
    slab.apply_transform(trimesh.transformations.rotation_matrix(np.radians(3), (0, 1, 0)))
    slab.export(tmp_path / "s.stl")
    out = run(capsys, "inspect", str(tmp_path / "s.stl"))[1]
    assert "level:" not in out                                                      # no thin strips
    slopes = [line for line in out.splitlines() if line.startswith("slope:")]
    assert len(slopes) == 1 and "3.0 degrees" in slopes[0] and "area 6000.0 mm2" in slopes[0]


def test_inspect_scale_and_bad_type(tmp_path, capsys):
    trimesh.creation.box(bounds=[(0, 0, 0), (0.1, 0.05, 0.002)]).export(tmp_path / "m.stl")
    code, out = run(capsys, "inspect", str(tmp_path / "m.stl"), "--scale", "1000")
    assert code == 0 and "units: looks like mm" in out and "level: z 2.00 mm, area 5000.0 mm2" in out
    (tmp_path / "x.md").write_text("hi")
    code, out = run(capsys, "inspect", str(tmp_path / "x.md"))
    assert code == 2 and out.startswith("ERROR:") and "not supported" in out


def test_inspect_lid_at_the_floor(tmp_path, capsys):
    """A lid over the base footprint but still in its print position (at the floor) is not 'over the base'."""
    path = project(tmp_path)
    raw = json.loads(open(path).read())
    raw["parts"][1]["move"] = [-100, 0, 0]
    open(path, "w").write(json.dumps(raw))
    out = run(capsys, "inspect", path)[1]
    assert "at or below the base's main floor (z 2.00)" in out and "over the base (" not in out
    assert "level: z 2.00 mm" in out                                                # a file part's own levels


def test_probe_odd_crossings_note(tmp_path, capsys):
    """Two closed bodies touching in one file: the line crosses three surfaces, so solid runs to its far side."""
    trimesh.util.concatenate([trimesh.creation.box(bounds=[(0, 0, 0), (30, 30, 2)]),
                              trimesh.creation.box(bounds=[(10, 10, 2), (20, 20, 4)])]).export(tmp_path / "t.stl")
    path = boxes(tmp_path, [{"file": "t.stl"}])
    out = run(capsys, "probe", path, "15", "15")[1]
    assert "solid z below to 4.00 (crossed an odd number of times" in out
