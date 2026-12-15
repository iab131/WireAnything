"""Boards from the parts library, wires from a KiCad netlist or a CSV table. Run: pytest -q"""
import json

import trimesh

import wire_anything
from wire_anything import parts

BOARD = {"key": "test-board", "name": "4x2 test board", "size_mm": [12.0, 8.0, 1.6],
         "pins": [{"number": str(k + 1), "name": n, "x": -3.81 + 2.54 * (k % 4), "y": 2.54 if k < 4 else -2.54}
                  for k, n in enumerate(["3V3", "GND", "SDA", "SCL", "A0", "A1", "GND", "5V"])]}
NET = """(export (version "E")
  (components (comp (ref "U1")) (comp (ref "U2")) (comp (ref "J9")))
  (nets
    (net (code "1") (name "GND") (node (ref "U1") (pin "2")) (node (ref "U2") (pin "2")) (node (ref "U2") (pin "7")))
    (net (code "2") (name "/SDA") (node (ref "U1") (pin "3")) (node (ref "U2") (pin "3")))
    (net (code "3") (name "+3V3") (node (ref "U1") (pin "1")) (node (ref "U2") (pin "1")) (node (ref "J9") (pin "1")))))
"""


def setup(tmp, wiring):
    (tmp / "lib").mkdir()
    (tmp / "lib" / "test-board.json").write_text(json.dumps(BOARD))
    trimesh.creation.box(bounds=[(0, 0, 0), (60, 40, 2)]).export(tmp / "base.stl")
    p = {"parts": [{"file": "base.stl", "side": "base"}], "library": ["lib"],
         "boards": [{"ref": "U1", "part": "test-board", "at": [15, 20, 2]},
                    {"ref": "U2", "part": "test-board", "at": [45, 20, 2], "rotate": 90}], **wiring}
    (tmp / "project.json").write_text(json.dumps(p))
    return str(tmp / "project.json")


def test_kicad_netlist_to_wires(tmp_path):
    (tmp_path / "board.net").write_text(NET)
    p = wire_anything.load_project(setup(tmp_path, {"netlist": "board.net"}))
    gnd = [w for w in p["wires"] if w["net"] == "GND"]
    assert len(gnd) == 2 and all(w["colour"] == "black" for w in gnd)      # 3 pins: a tree of 2 wires, not 3
    assert [w["colour"] for w in p["wires"] if w["net"] == "+3V3"] == ["red"]
    assert "+3V3: J9.1" in p["skipped_pins"]                                 # J9 is not placed: reported, not fatal
    rep = wire_anything.run(p, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]


def test_csv_with_pin_names(tmp_path):
    (tmp_path / "wiring.csv").write_text("from,to,colour\nU1.SDA,U2.SDA,blue\nU1.SCL,U2.4,yellow\n")
    p = wire_anything.load_project(setup(tmp_path, {"netlist": "wiring.csv"}))
    assert [(w["from"], w["to"]) for w in p["wires"]] == [("U1.3", "U2.3"), ("U1.4", "U2.4")]
    rot = p["pads"]["U2.1"]["exit"]                                          # U2 turned 90 degrees: pin 1 row faces -x
    assert abs(rot[0] + 1) < 1e-6 and abs(rot[1]) < 1e-6
    rep = wire_anything.run(p, None, log=lambda *_: None)
    assert rep["passed"], rep["problems"]


def test_kicad_footprint_entry(tmp_path):
    fp = tmp_path / "x.kicad_mod"
    fp.write_text('(footprint "Test_2x1" (layer "F.Cu")\n (fp_rect (start -2 -1) (end 4 1) (layer "F.Fab"))\n'
                  ' (pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (layers "*.Cu"))\n'
                  ' (pad "2" thru_hole circle (at 2.54 0.5) (size 1.7 1.7) (layers "*.Cu"))\n'
                  ' (pad "" np_thru_hole circle (at 3 0) (size 1 1)))\n')
    e = parts.from_kicad(str(fp), "t")
    assert e["size_mm"][:2] == [6.0, 2.0] and [p["number"] for p in e["pins"]] == ["1", "2"]
    assert e["pins"][0]["x"] == -1.0 and e["pins"][1]["y"] == -0.5                     # centred, y turned up


def test_pins_command_lists_real_pins(capsys):
    from wire_anything.__main__ import main
    assert main(["pins", "wire_anything/examples/esp32-pico/project.json"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "pin,label,part,x,y,z" and any(line.startswith("ESP.21,IO23,ESP,") for line in out)
