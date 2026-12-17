"""The cleanup pass, reasons for failed wires, and the WireViz export. Run: pytest -q"""
import json

import trimesh

import wire_anything
from wire_anything.model import Space
from wire_anything.route import Router
from wire_anything.wireviz import to_wireviz


def test_straighten_removes_a_zigzag():
    base = trimesh.creation.box(bounds=[(0, 0, 0), (40, 20, 2)])
    sp = Space([("b", base, "base")], step=0.5)
    pads = {"a.1": {"at": [5, 10, 2.3]}, "b.1": {"at": [35, 10, 2.3]}}
    r = Router(sp, pads, [{"id": "W", "from": "a.1", "to": "b.1"}])
    w = r.wires[0]
    _, _, sa, sb, _, _ = r.rules(w)
    zig = [sa]                                             # east, with a one-spot jog up and back down every 8 spots
    while zig[-1][1] < sb[1]:                               # spots are (level, i, j)
        _, i, j = zig[-1]
        zig.append((0, i + 1, j + (1 if (i // 8) % 2 == 0 and i % 8 == 3 else -1 if (i // 8) % 2 == 0 and i % 8 == 5 else 0)))
    zig[-1] = sb
    clean = r.straighten(w, zig)
    bends = lambda c: sum((c[k][1] - c[k - 1][1], c[k][2] - c[k - 1][2]) != (c[k + 1][1] - c[k][1], c[k + 1][2] - c[k][2])
                          for k in range(1, len(c) - 1))
    assert clean[0] == zig[0] and clean[-1] == zig[-1]
    assert bends(clean) < bends(zig) and bends(clean) == 0


def test_unroutable_wire_gets_a_reason_and_the_rest_still_route(tmp_path):
    base = trimesh.creation.box(bounds=[(0, 0, 0), (40, 30, 2)])
    ring = trimesh.boolean.difference([trimesh.creation.box(bounds=[(25, 10, 2), (35, 20, 8)]),
                                       trimesh.creation.box(bounds=[(27, 12, 1.9), (33, 18, 9)])])
    lid = trimesh.boolean.difference([trimesh.creation.box(bounds=[(-1, -1, 2), (41, 31, 6)]),
                                      trimesh.creation.box(bounds=[(0, 0, 1.9), (40, 30, 4)])])   # walls reach it
    for n, m in (("base", base), ("ring", ring), ("lid", lid)):
        m.export(tmp_path / f"{n}.stl")
    p = {"parts": [{"file": "base.stl", "side": "base"}, {"file": "ring.stl", "side": "base"}, {"file": "lid.stl", "side": "lid"}],
         "pads": {"a.1": {"at": [5, 15, 2.3]}, "a.2": {"at": [5, 5, 2.3]}, "box.1": {"at": [30, 15, 2.3]}, "c.1": {"at": [20, 5, 2.3]}},
         "wires": [{"id": "IN", "from": "a.1", "to": "box.1"}, {"id": "OK", "from": "a.2", "to": "c.1"}]}
    (tmp_path / "project.json").write_text(json.dumps(p))
    rep = wire_anything.run(str(tmp_path / "project.json"), str(tmp_path / "out"), log=lambda *_: None)
    assert not rep["passed"]
    [u] = rep["problems"]["unrouted"]
    assert u["wire"] == "IN" and "close off every way" in u["why"] and u["code"] == "sealed"
    assert rep["failures"] == [{"code": "sealed", "wire": "IN", "wires": ["IN"], "at": None, "detail": u["why"]}]
    assert [w["id"] for w in rep["wires"]] == ["OK"] and rep["wires"][0]["status"] == "ok"
    text = (tmp_path / "out" / "report.txt").read_text()
    assert "FAILED IN" in text and "OK" in text
    p["wires"] = p["wires"][:1]                              # only the boxed-in wire: nothing routes, and it still writes
    (tmp_path / "project.json").write_text(json.dumps(p))
    rep = wire_anything.run(str(tmp_path / "project.json"), str(tmp_path / "out"), log=lambda *_: None)
    assert not rep["wires"] and not (tmp_path / "out" / "wires.glb").exists()


def test_wireviz_export_uses_numbers_and_labels():
    rep = {"wires": [{"id": "+3V3-1", "from": "ESP.1", "to": "PICO.36", "colour": "red", "cut_mm": 60.0,
                      "from_label": "3V3", "to_label": "3V3", "note": "power"}]}
    wv = json.loads(to_wireviz(rep))
    assert wv["connectors"]["ESP"] == {"pins": [1], "pinlabels": ["3V3"], "notes": "ESP"}
    assert wv["cables"]["_3V3-1"]["colors"] == ["RD"] and wv["cables"]["_3V3-1"]["length"] == 0.06
    assert wv["connections"] == [[{"ESP": 1}, {"_3V3-1": 1}, {"PICO": 36}]]
