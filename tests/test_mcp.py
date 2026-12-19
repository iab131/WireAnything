"""The MCP server's tools, called as plain functions, then once over stdio. Run: pytest -q"""
import asyncio
import json
import os
import sys

import pytest
import trimesh

from wire_anything import mcp as tools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_build_and_route_a_project_with_the_tools(tmp_path):
    assert any(b["key"] == "rpi-pico" and b["pins"] == 40 for b in tools.list_boards())

    folder = str(tmp_path / "box")
    info = tools.new_project(folder, wire_diameter_mm=0.8)
    assert info["project"] == os.path.join(folder, "project.json") and info["parts"] == []
    with open(info["project"]) as f:
        assert json.load(f)["wire_diameter_mm"] == 0.8
    with pytest.raises(ValueError, match="already exists"):
        tools.new_project(folder)
    with pytest.raises(ValueError, match="mode must be"):
        tools.new_project(str(tmp_path / "other"), mode="spaghetti")
    with pytest.raises(ValueError, match="no project at"):
        tools.list_pins(str(tmp_path / "missing"))

    stl = tmp_path / "Base.stl"
    stl.write_bytes(trimesh.creation.box(bounds=[(0, 0, 0), (60, 40, 2)]).export(file_type="stl"))
    assert tools.add_part(folder, str(stl))["parts"] == ["parts/Base.stl"]
    tools.add_board(folder, "U1", "rpi-pico", [30, 20, 2], rotate=90)
    with pytest.raises(ValueError, match="already a board"):
        tools.add_board(folder, "U1", "rpi-pico", [30, 20, 2])
    info = tools.add_pad(folder, "sensor.SDA", [5, 5, 2.3])
    assert info["custom_pins"] == {"sensor.SDA": {"at": [5, 5, 2.3]}} and info["pins"] == 41

    pins = {p["pin"]: p for p in tools.list_pins(folder)}
    assert pins["U1.6"]["label"] == "GP4" and pins["sensor.SDA"]["part"] == "sensor"
    assert any("usb" in line.lower() for line in tools.describe_board("rpi-pico"))
    with pytest.raises(ValueError, match="list_boards"):
        tools.describe_board("no-such-board")
    assert tools.check_project(folder)["ok"]

    with pytest.raises(ValueError) as e:                     # every wrong name at once, with a guess
        tools.set_wires(folder, [{"from": "U1.GP4", "to": "sensor.SDAA", "colour": "blue"},
                                 {"from": "U9.1", "to": "U1.GP5", "colour": "red"}])
    assert "'sensor.SDAA'" in str(e.value) and "did you mean sensor.SDA" in str(e.value) and "'U9.1'" in str(e.value)
    with pytest.raises(ValueError, match="colour must be"):
        tools.set_wires(folder, [{"from": "U1.GP4", "to": "sensor.SDA", "colour": "pink"}])
    assert tools.set_wires(folder, [{"from": "U1.GP4", "to": "sensor.SDA", "colour": "blue", "awg": 26},
                                    {"from": "U1.GP0", "to": "U1.GP2", "colour": "yellow"}])["wires"][0]["from"] == "U1.6"
    wires = tools.set_wires(folder, [{"from": "U1.GP4", "to": "sensor.SDA", "colour": "green"}])["wires"]
    assert len(wires) == 1 and wires[0]["colour"] == "green"  # replaced, not added to

    res = tools.route(folder)
    assert res["out"] == os.path.join(folder, "out") and os.path.exists(os.path.join(folder, "out", "report.txt"))
    assert res["summary"].startswith(("PASSED", "FAILED")) and isinstance(res["problems"], list)
    assert res["cut_list"].splitlines()[0].startswith("step,id,colour") and len(res["cut_list"].splitlines()) == 2
    assert "3d routing" in res["summary"]
    with pytest.raises(ValueError, match="routing must be"):
        tools.route(folder, routing="flat")
    assert "2d routing" in tools.route(folder, routing="2d")["summary"]
    with open(info["project"]) as f:
        assert json.load(f)["settings"] == {"routing": "2d"}   # kept for the next route


def test_route_says_why_a_wire_failed(tmp_path):
    folder = str(tmp_path)
    tools.new_project(folder)
    with pytest.raises(ValueError, match="nothing to route on"):
        tools.route(folder)
    stl = tmp_path / "b.stl"
    stl.write_bytes(trimesh.creation.box(bounds=[(0, 0, 0), (60, 40, 2)]).export(file_type="stl"))
    tools.add_part(folder, str(stl))
    tools.add_pad(folder, "a.x", [5, 5, 2.3])
    tools.add_pad(folder, "b.x", [500, 500, 2.3])            # far outside the box: no route
    tools.add_pad(folder, "c.x", [50, 30, 2.3])
    # shortcut: one wire must route, because writing the files fails when no wire has a route at all
    tools.set_wires(folder, [{"from": "a.x", "to": "b.x", "colour": "red"}, {"from": "a.x", "to": "c.x", "colour": "blue"}])
    res = tools.route(folder)
    assert not res["passed"] and res["problems"][0].startswith("FAILED U1 (a.x -> b.x): no route. ")


def test_missing_sdk_says_how_to_install(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp", None)
    assert tools.main() == 1 and "pip install mcp" in capsys.readouterr().err


def test_stdio_round_trip(tmp_path):
    pytest.importorskip("mcp")
    from mcp import Client, StdioServerParameters

    async def talk():
        params = StdioServerParameters(command=sys.executable, args=["-m", "wire_anything", "mcp"], cwd=ROOT)
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            made = await c.call_tool("new_project", {"folder": str(tmp_path / "p")})
            bad = await c.call_tool("add_board", {"project": str(tmp_path / "p"), "ref": "U1", "part": "nope",
                                                  "at": [0, 0, 0]})
            return names, made, bad

    names, made, bad = asyncio.run(talk())
    assert names == {f.__name__ for f in tools.TOOLS}
    assert not made.is_error and (tmp_path / "p" / "project.json").exists()
    assert bad.is_error and "no part 'nope' in the library" in bad.content[0].text
