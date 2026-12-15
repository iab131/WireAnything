"""Wires of different sizes in one project. Run: pytest -q"""
import json

import pytest
import trimesh

import wire_anything


def tunnel(tmp, wires):
    """A box with a 1 mm high tunnel across its middle: thin wire fits under it, thick wire doesn't."""
    box = lambda lo, hi: trimesh.creation.box(bounds=[lo, hi])
    lid = trimesh.boolean.difference([box((-1, -1, 2), (61, 31, 10)), box((0, 0, 1.9), (60, 30, 8))])
    parts = {"base": (box((0, 0, 0), (60, 30, 2)), "base"), "lid": (lid, "lid"),
             "low": (box((25, -1, 3.0), (35, 31, 8.5)), "lid")}
    for n, (m, _) in parts.items():
        m.export(tmp / f"{n}.stl")
    p = {"parts": [{"file": f"{n}.stl", "side": s} for n, (_, s) in parts.items()], "wire_diameter_mm": 0.5,
         "pads": {"a.1": {"at": [5, 10, 2.3]}, "b.1": {"at": [55, 10, 2.3]}, "a.2": {"at": [5, 20, 2.3]},
                  "b.2": {"at": [55, 20, 2.3]}},
         "wires": wires}
    (tmp / "project.json").write_text(json.dumps(p))
    return str(tmp / "project.json")


def test_thin_wire_fits_where_a_thick_one_cannot(tmp_path):
    path = tunnel(tmp_path, [{"id": "THIN", "from": "a.1", "to": "b.1"},
                             {"id": "THICK", "from": "a.2", "to": "b.2", "awg": 22}])
    p = wire_anything.load_project(path)
    assert [w.get("diameter_mm") for w in p["wires"]] == [None, 1.6]
    rep = wire_anything.run(p, str(tmp_path / "out"), log=lambda *_: None)
    assert [w["id"] for w in rep["wires"]] == ["THIN"] and rep["wires"][0]["diameter_mm"] == 0.5
    [u] = rep["problems"]["unrouted"]
    assert u["wire"] == "THICK" and "close off every way" in u["why"]
    head = (tmp_path / "out" / "cutlist.csv").read_text().splitlines()[0]
    assert head.startswith("step,id,colour,diameter_mm,awg")


def test_unknown_gauge_asks_for_a_diameter(tmp_path):
    path = tunnel(tmp_path, [{"id": "W", "from": "a.1", "to": "b.1", "awg": 30}])
    with pytest.raises(ValueError, match="diameter_mm"):
        wire_anything.load_project(path)


def test_two_thin_wires_share_the_tunnel(tmp_path):
    path = tunnel(tmp_path, [{"id": f"W{k}", "from": f"a.{k}", "to": f"b.{k}", "diameter_mm": 0.6} for k in (1, 2)])
    rep = wire_anything.run(path, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]
