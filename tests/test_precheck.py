"""check (problems found without routing), boards --show, and the report's pile and lid clearance lines."""
import json
import math

import trimesh

import wire_anything
from wire_anything import parts, precheck
from wire_anything.__main__ import main

BOARD = {"key": "test-board", "name": "4x2 test board", "size_mm": [12.0, 8.0, 1.6], "usb_end": "-x",
         "pins": [{"number": str(k + 1), "name": n, "x": -3.81 + 2.54 * (k % 4), "y": 2.54 if k < 4 else -2.54}
                  for k, n in enumerate(["3V3", "GND", "SDA", "SCL", "A0", "A1", "GND", "5V"])]}


def project(tmp, **extra):
    (tmp / "lib").mkdir(exist_ok=True)
    (tmp / "lib" / "test-board.json").write_text(json.dumps(BOARD))
    trimesh.creation.box(bounds=[(0, 0, 0), (60, 40, 2)]).export(tmp / "base.stl")
    p = {"parts": [{"file": "base.stl", "side": "base"}], "library": ["lib"],
         "boards": [{"ref": "U1", "part": "test-board", "at": [15, 20, 2]},
                    {"ref": "U2", "part": "test-board", "at": [45, 20, 2]}], **extra}
    (tmp / "project.json").write_text(json.dumps(p))
    return str(tmp / "project.json")


def test_clean_project_passes(tmp_path, capsys):
    path = project(tmp_path, wires=[{"id": "W1", "from": "U1.SDA", "to": "U2.SDA"}])
    assert main(["check", path]) == 0
    assert capsys.readouterr().out.strip().endswith("ready to route")
    assert [f.name for f in tmp_path.iterdir() if f.name.startswith(".check-")] == []   # its temporary copy is gone


def test_every_bad_wire_end_at_once(tmp_path, capsys):
    path = project(tmp_path, wires=[{"id": "W1", "from": "U1.SDAA", "to": "U2.SCL"},
                                    {"id": "W2", "from": "U1.GND", "to": "U2.9"},
                                    {"id": "W3", "from": "U1.3", "to": "U1.SDA"},
                                    {"id": "W4", "from": "U1.SCL", "to": "U2.SCL"},
                                    {"id": "W5", "from": "U2.4", "to": "U1.4"}])
    assert main(["check", path]) == 1
    out = capsys.readouterr().out
    assert "ERROR wire W1 from U1.SDAA: no such pin; close: U1.SDA" in out
    assert "ERROR wire W2 from U1.GND: 2 pins have this label (U1.2, U1.7)" in out
    assert "ERROR wire W2 to U2.9: no such pin" in out
    assert "ERROR wire W3: both ends are U1.3" in out
    assert "WARN wire W5: U2.4 -> U1.4 is wired already by W4" in out


def test_csv_wiring_is_checked_too(tmp_path):
    (tmp_path / "wiring.csv").write_text("from,to\nU1.SDA,U2.SDA\nU1.XX,U2.SCL\n")
    lines = precheck.check_project(project(tmp_path, netlist="wiring.csv"))
    assert len(lines) == 1 and lines[0].startswith("ERROR wire W2 from U1.XX: no such pin")


def test_parts_in_metres_missing_or_open(tmp_path):
    trimesh.creation.box(bounds=[(0, 0, 0), (0.06, 0.04, 0.002)]).export(tmp_path / "metres.stl")
    open_mesh = trimesh.creation.box(bounds=[(10, 10, 2), (20, 20, 8)])
    open_mesh.update_faces(list(range(len(open_mesh.faces) - 2)))          # a hole in its top
    open_mesh.export(tmp_path / "open.stl")
    path = project(tmp_path)
    p = json.loads(open(path).read())
    p["parts"] += [{"file": "metres.stl"}, {"file": "gone.stl"}]
    (tmp_path / "project.json").write_text(json.dumps(p))
    out = "\n".join(precheck.check_project(path))
    assert 'ERROR part metres: largest size is 0.06 mm' in out and '"scale": 1000' in out
    assert "ERROR part gone: no file at" in out
    p["parts"] = p["parts"][:1] + [{"file": "open.stl"}]
    (tmp_path / "project.json").write_text(json.dumps(p))
    out = precheck.check_project(path)
    assert any(line.startswith("WARN part open: not watertight") and "far below up to its top" in line for line in out)


def test_pads_off_inside_and_floating(tmp_path):
    path = project(tmp_path, pads={"off.1": {"at": [100, 100, 2.3]}, "in.1": {"at": [5, 5, 1]},
                                   "high.1": {"at": [5, 30, 9]}, "ok.1": {"at": [5, 15, 2.3]},
                                   "tip.1": {"at": [5, 25, 9], "exit": [1, 0, 0]}, "edge.1": {"at": [61, 20, 2.3]}},
                   wires=[{"id": "W1", "from": "off.1", "to": "ok.1"}, {"id": "W2", "from": "in.1", "to": "high.1"},
                          {"id": "W3", "from": "tip.1", "to": "ok.1"}, {"id": "W4", "from": "edge.1", "to": "U2.SDA"}])
    out = precheck.check_project(path)
    assert any(line.startswith("ERROR pad off.1") and "no part below it" in line for line in out)
    assert any(line.startswith("WARN pad in.1") and "inside a part" in line and "(5.0, 5.0, 2.3)" in line for line in out)
    assert any(line.startswith("WARN pad high.1") and "7.0 mm above" in line and "(5.0, 30.0, 2.3)" in line for line in out)
    assert not any("ok.1" in line or "tip.1" in line for line in out)       # a standing pin with an exit is meant
    assert not any("edge.1" in line for line in out)                       # just off the edge: the joint reaches it


def test_lid_beside_the_base(tmp_path):
    path = project(tmp_path)
    p = json.loads(open(path).read())
    p["parts"].append({"name": "lid", "box": [[0, 0, 15], [60, 40, 17]], "side": "lid"})
    (tmp_path / "project.json").write_text(json.dumps(p))
    assert precheck.check_project(path) == []
    p["parts"][-1]["box"] = [[100, 0, 0], [160, 40, 2]]                    # laid out for printing
    (tmp_path / "project.json").write_text(json.dumps(p))
    assert any(line.startswith("ERROR part lid: this lid part sits over no base part") for line in precheck.check_project(path))


def test_bad_usage_and_unreadable_project(tmp_path, capsys):
    assert main(["check"]) == 2
    assert main(["check", "--help"]) == 0
    assert main(["check", str(tmp_path / "none.json")]) == 1
    assert "ERROR project: can't read" in capsys.readouterr().out


def test_boards_show_and_rotate_direction(capsys):
    assert main(["boards", "--show", "sparkfun-pro-micro"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "board: sparkfun-pro-micro" and "1,TXO,-12.7,-7.62" in out
    assert "usb_end: -x at rotate 0; -y at rotate 90, +x at rotate 180, +y at rotate 270" in out
    assert main(["boards", "--show", "nope"]) == 2
    # what --show says about rotate, checked against where place() really puts a pin: +x end goes to +y at 90
    _, pads, _ = parts.place({**BOARD, "pins": [{"number": "1", "x": 5.0, "y": 0.0}]},
                             {"ref": "U", "at": [0, 0, 0], "rotate": 90})
    x, y, _ = pads["U.1"]["at"]
    assert math.isclose(x, 0, abs_tol=1e-6) and math.isclose(y, 5)
    assert parts.end_after("+x", 90) == "+y" and parts.end_after("-x", 90) == "-y"


def test_pile_line_names_wires_and_pad():
    rep = {"problems": {"unrouted": [], "piles_too_tall": [
        {"at": [1, 2], "wires": 2, "ids": ["W1", "W3"], "pad": "U1.2", "thickness_mm": 3.2, "gap_mm": 2.5}]}, "wires": []}
    assert wire_anything.failures(rep) == ["PROBLEM pile at (1.0, 2.0) at pad U1.2: wires W1, W3 lie on each other, "
                                           "3.2 mm thick together, where the gap is 2.5 mm"]


def test_lid_clearance_line(tmp_path):
    path = project(tmp_path, wires=[{"id": "W1", "from": "U1.SDA", "to": "U2.SDA"}])
    p = json.loads(open(path).read())
    p["parts"].append({"name": "lid", "box": [[0, 0, 15], [60, 40, 17]], "side": "lid"})
    (tmp_path / "project.json").write_text(json.dumps(p))
    rep = wire_anything.run(path, str(tmp_path / "out"), log=lambda *_: None)
    c = rep["lid_clearance"]
    assert c["lowest_lid_over_wires"] == 15 and c["tightest_mm"] > 5 and "spare_mm" not in c
    text = (tmp_path / "out" / "report.txt").read_text()
    assert text.splitlines()[0].startswith("PASSED") and "lid clearance: least room between a wire and the lid" in text
    p["parts"].pop()                                                        # no lid: no line
    (tmp_path / "project.json").write_text(json.dumps(p))
    rep = wire_anything.run(path, str(tmp_path / "out"), log=lambda *_: None)
    assert rep["lid_clearance"] is None and "lid clearance" not in (tmp_path / "out" / "report.txt").read_text()


def test_bad_wire_size(tmp_path):
    lines = precheck.check_project(project(tmp_path, wires=[{"id": "W1", "from": "U1.SDA", "to": "U2.SDA", "awg": 30}]))
    assert len(lines) == 1 and lines[0].startswith("ERROR wire W1: no standard size for AWG 30")



def test_parts_sharing_a_name_both_count(tmp_path):
    for d, x in (("a", 0), ("b", 60)):
        (tmp_path / d).mkdir()
        trimesh.creation.box(bounds=[(x, 0, 0), (x + 40, 20, 2)]).export(tmp_path / d / "case.stl")
    (tmp_path / "project.json").write_text(json.dumps({
        "parts": [{"file": "a/case.stl"}, {"file": "b/case.stl"}],
        "pads": {"A.1": {"at": [5, 10, 2.3]}, "B.1": {"at": [70, 10, 2.3]}}, "wires": [{"id": "W1", "from": "A.1", "to": "B.1"}]}))
    assert precheck.check_project(str(tmp_path / "project.json")) == []


def test_wire_without_id(tmp_path):
    lines = precheck.check_project(project(tmp_path, wires=[{"from": "U1.SDA", "to": "U2.SDA"}]))
    assert lines == ['ERROR wire #1 (U1.SDA -> U2.SDA): needs an "id" (like "W1"); the router won\'t load a wire without one']


def test_pad_in_an_open_lid_says_go_below_it(tmp_path):
    lid = trimesh.Trimesh([[0, 0, 10], [60, 0, 10], [60, 40, 10], [0, 40, 10]], [[0, 1, 2], [0, 2, 3]])  # a plane
    lid.export(tmp_path / "lid.stl")
    path = project(tmp_path, pads={"A.1": {"at": [5, 10, 12]}}, wires=[{"id": "W1", "from": "A.1", "to": "U1.SDA"}])
    p = json.loads(open(path).read())
    p["parts"].append({"file": "lid.stl", "side": "lid"})
    (tmp_path / "project.json").write_text(json.dumps(p))
    line = next(x for x in precheck.check_project(path) if x.startswith("WARN pad A.1"))
    assert "in or above lid part 'lid' (solid from 10.00" in line and "below it, at (5.0, 10.0, 2.3)" in line
    assert "inf" not in line


def test_pad_under_a_lid_part_names_that_part_not_a_touching_base_part(tmp_path):
    path = project(tmp_path, pads={"A.1": {"at": [5, 10, 7]}, "B.1": {"at": [5, 30, 4]}},
                   wires=[{"id": "W1", "from": "A.1", "to": "U1.SDA"}, {"id": "W2", "from": "B.1", "to": "U1.SCL"}])
    p = json.loads(open(path).read())
    p["parts"] += [{"name": "battery", "box": [[0, 0, 2], [10, 40, 5]]},              # touches the lid part above it
                   {"name": "ceiling", "box": [[0, 0, 5], [60, 40, 8]], "side": "lid"},
                   {"name": "shelf", "box": [[0, 25, 2], [10, 35, 4.8]]}]           # leaves no room under the lid
    (tmp_path / "project.json").write_text(json.dumps(p))
    out = precheck.check_project(path)
    a = next(x for x in out if x.startswith("WARN pad A.1"))
    assert "lid part 'ceiling' (solid from 5.00" in a and "No room here: move the pad sideways" in a
    b = next(x for x in out if x.startswith("WARN pad B.1"))
    assert "inside a part" in b                                                     # in the shelf, not in the lid


def test_many_alike_warnings_are_one_line(tmp_path):
    pads = {f"K{k}.1": {"at": [5 + 3 * k, 30, 2 + 3.5 + k]} for k in range(5)}
    wires = [{"id": f"W{k}", "from": f"K{k}.1", "to": "U1.SDA" if k % 2 else "U2.SDA"} for k in range(5)]
    out = precheck.check_project(project(tmp_path, pads=pads, wires=wires))
    assert out[0].startswith("WARN 5 pads (K0.1, K1.1, K2.1, ...) sit 3.5 to 7.5 mm above the surface below them")
    assert out[1].startswith("  first: pad K0.1 at (5.0, 30.0, 5.5): 3.5 mm above") and len(out) == 2


def test_check_errors_fail_the_route_and_warnings_are_listed(tmp_path):
    trimesh.creation.box(bounds=[(50, 30, 0), (50.06, 30.04, 0.002)]).export(tmp_path / "metres.stl")
    path = project(tmp_path, pads={"H.1": {"at": [5, 30, 9]}},
                   wires=[{"id": "W1", "from": "U1.SDA", "to": "U2.SDA"}, {"id": "W2", "from": "H.1", "to": "U2.SCL"}])
    p = json.loads(open(path).read())
    p["parts"].append({"file": "metres.stl"})
    (tmp_path / "project.json").write_text(json.dumps(p))
    rep = wire_anything.run(path, str(tmp_path / "out"), log=lambda *_: None)
    assert not rep["passed"] and not rep["problems"]["unrouted"]                    # routed all the same
    assert rep["problems"]["check"][0].startswith("part metres: largest size is 0.06 mm")
    assert [f["code"] for f in rep["failures"]] == ["check_error"] * len(rep["problems"]["check"])
    text = (tmp_path / "out" / "report.txt").read_text().splitlines()
    assert text[0].startswith("FAILED") and text[2].startswith("PROBLEM check: part metres: largest size")
    assert wire_anything.failures(rep) == [f"PROBLEM check: {x}" for x in rep["problems"]["check"]]
    assert "check:" in text and any(x.startswith("  WARN pad H.1") and "7.0 mm above" in x for x in text)
    assert json.loads((tmp_path / "out" / "result.json").read_text())["problems"]["check"] == rep["problems"]["check"]


def test_a_lid_post_resting_on_the_base_does_not_fail_the_route(tmp_path):
    path = project(tmp_path, wires=[{"id": "W1", "from": "U1.SDA", "to": "U2.SDA"}])
    p = json.loads(open(path).read())
    p["parts"] += [{"name": "lid", "box": [[0, 0, 10], [60, 40, 12]], "side": "lid"},
                   {"name": "post", "box": [[10.2, 30.2, 1.5], [13.2, 33.2, 10]], "side": "lid"}]   # sunk into the base
    (tmp_path / "project.json").write_text(json.dumps(p))
    assert [x[:15] for x in precheck.check_project(path)] == ["WARN part post:"]
    assert wire_anything.run(path, log=lambda *_: None)["passed"]
    p["parts"] = [q for q in p["parts"] if q.get("name") != "lid"]                   # the post alone: no room anywhere
    (tmp_path / "project.json").write_text(json.dumps(p))
    assert precheck.check_project(path)[0].startswith("ERROR part post: this lid part is level with or under")


def test_lid_room_skips_a_wires_own_joints():
    from types import SimpleNamespace
    import numpy as np
    from wire_anything import check
    ceil = np.full((20, 3), 5.0)
    ceil[:2] = 1.1                                                                  # a low lid right over the pad
    sp = SimpleNamespace(has_lid=True, r=0.25, nx=20, ny=3, raw_ceil=ceil, cell=lambda x, y: (int(x), int(y)))
    paths = {"W1": [(0.2, 1, 1.0), (10, 1, 1.0)]}
    assert check.lid_room(sp, paths, {})[2][0] < 0                                 # at the joint: into the lid
    least = check.lid_room(sp, paths, {}, {"W1": [(0.2, 1, 1.0), (10, 1, 1.0)]}, 2.0)[2][0]
    assert math.isclose(least, 3.75)                                                # as clearance() counts it


def test_pad_just_off_a_stand_names_the_stand(tmp_path):
    path = project(tmp_path, pads={"S.1": {"at": [30, 5, 12.3]}}, wires=[{"id": "W1", "from": "S.1", "to": "U1.SDA"}])
    p = json.loads(open(path).read())
    p["parts"].append({"name": "stand", "box": [[25, 6, 2], [35, 12, 12]]})
    (tmp_path / "project.json").write_text(json.dumps(p))
    line = next(x for x in precheck.check_project(path) if x.startswith("WARN pad S.1"))
    assert "part stand's top is at the pad's level 1.0 mm away, at (30.0, 6.0, 12.3)" in line


def test_close_pins_ignore_case():
    assert precheck.close_pins("U1.gp15", ["U1.15", "U1.5", "U1.1", "U1.GP15", "U1.GP16"])[0] == "U1.GP15"


def test_stepped_lid_clearance_line_leads_with_least_room():
    rep = {"passed": True, "mode": "enclosure", "problems": {"unrouted": [], "piles_too_tall": []}, "wires": [],
           "neatness": {"crossings": 0, "bends_per_wire": 0, "height_reversals_per_wire": 0, "total_cut_mm": 0},
           "lid_clearance": {"highest_wire_top": 15.55, "lowest_lid_over_wires": 5.0, "tightest_mm": 0.25,
                             "tightest_wire": "W1", "tightest_at": [10.5, 10.0, 4.5]}}
    line = wire_anything.text_report(rep).splitlines()[-1]
    assert line.startswith("lid clearance: least room between a wire and the lid above it 0.25 mm, on W1")
    assert "spare" not in line


def test_describe_one_pin_row():
    out = parts.describe({**BOARD, "size_mm": [30.0, 8.0, 1.6], "pins": BOARD["pins"][:4]})
    assert "bodies: 0 (none given, and the pins aren't in two rows: no block, so wires may lie on the board's top)" in out
    assert "pin 1: 3V3 at (-3.81, 2.54), by the +y edge, 1.46 mm in" in out
    assert any(x.startswith("axes: x and y in these lines are the board's own") for x in out)
