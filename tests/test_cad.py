import math
import re

import pytest

import wire_anything
from wire_anything import cad
from wire_anything.__main__ import main

EXAMPLE = "wire_anything/examples/esp32-pico/project.json"


def joined(pieces):
    """Each piece starts where the one before it ends."""
    ends = [pc[-1] for pc in pieces[:-1]]
    return all(math.dist(e, pc[1]) < 1e-9 for e, pc in zip(ends, pieces[1:]))


def test_fillet_rounds_a_corner_with_the_wanted_radius():
    pieces, r = cad.fillet([[0, 0, 0], [10, 0, 0], [10, 10, 0]], 0.5)
    assert [pc[0] for pc in pieces] == ["line", "arc", "line"]
    assert joined(pieces)
    assert r == pytest.approx(cad.BEND_DIAMETERS * 0.5)
    assert cad.length(pieces) == pytest.approx(20 - 2 * r + math.pi / 2 * r)


def test_close_corners_share_the_straight_between_them():
    pieces, r = cad.fillet([[0, 0, 0], [10, 0, 0], [10, 1, 0], [20, 1, 0]], 0.5)
    assert joined(pieces)
    assert r == pytest.approx(0.5 * 0.999, rel=1e-6)          # two 90 degree bends on a 1 mm straight
    assert pieces[0][0] == "line" and pieces[-1][0] == "line"


def test_straight_runs_and_repeated_points_are_not_corners():
    assert cad.corners([[0, 0, 0], [1, 0, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0]]) == [[0, 0, 0], [2, 0, 0], [2, 1, 0]]


def test_dxf_has_a_3d_polyline_per_wire_on_its_own_layer(tmp_path):
    report = {"wires": [{"id": "W1", "colour": "red", "path": [[0, 0, 0], [5, 0, 0], [5, 5, 2]]},
                        {"id": "GND/2", "path": [[0, 1, 0], [3, 1, 1]]}]}
    out = tmp_path / "w.dxf"
    cad.write_dxf(report, out)
    codes = out.read_text().split("\n")
    pairs = list(zip(codes[::2], codes[1::2]))
    assert pairs.count(("0", "POLYLINE")) == 2 and pairs.count(("0", "VERTEX")) == 5
    assert ("2", "W1") in pairs and ("2", "GND_2") in pairs          # layer names without characters DXF forbids
    assert pairs[-1] == ("0", "EOF")


def test_formats_flag_rejects_unknown_names():
    assert main([EXAMPLE, "--formats", "pdf"]) == 2


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    pytest.importorskip("OCP")
    out = tmp_path_factory.mktemp("cad")
    report = wire_anything.run(EXAMPLE, str(out), log=lambda *_: None, formats=("step", "dxf"))
    return report, out


def test_step_round_trip(exported):
    """Read wires.step back: one named solid per wire, as long as the routed wire (a bit shorter, from the bends)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    report, out = exported
    reader = STEPControl_Reader()
    reader.ReadFile(str(out / "wires.step"))
    reader.TransferRoots()
    names = re.findall(r"PRODUCT\('([^']*)'", (out / "wires.step").read_text())     # one product per wire, in order
    wires = {w["id"]: w for w in report["wires"]}
    assert sorted(names) == sorted(wires) and reader.NbShapes() == len(wires)
    for k, wid in enumerate(names):
        shape = reader.Shape(k + 1)
        ex, n = TopExp_Explorer(shape, TopAbs_SOLID), 0
        while ex.More():
            n += 1
            ex.Next()
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props)
        w = wires[wid]
        swept = props.Mass() / (math.pi * (w["diameter_mm"] / 2) ** 2)
        assert n == 1
        assert 0.95 * w["length_mm"] < swept <= w["length_mm"] * 1.001, wid


def test_step_paths_hold_the_centre_lines(exported):
    from OCP.GProp import GProp_GProps
    from OCP.BRepGProp import BRepGProp
    from OCP.STEPControl import STEPControl_Reader

    report, out = exported
    reader = STEPControl_Reader()
    reader.ReadFile(str(out / "wires_paths.step"))
    reader.TransferRoots()
    props = GProp_GProps()
    BRepGProp.LinearProperties_s(reader.OneShape(), props)
    routed = sum(w["length_mm"] for w in report["wires"])
    assert 0.95 * routed < props.Mass() <= routed * 1.001
    assert (out / "wires_paths.dxf").exists() and not (out / "wires.stl").exists()
