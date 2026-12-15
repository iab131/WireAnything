"""The Fritzing reader on a tiny synthetic sketch (no real .fzz: those are CC BY-SA). Run: pytest -q tests/test_fritzing.py"""
import csv
import io
import json
import zipfile

import wire_anything
from wire_anything import fritzing

BB = "13f88e58b86d08d73d112f0fb05e6968"           # Fritzing's Half_breadboard really has a bare hash id
FZP = """<module moduleId="testmod"><connectors>
 <connector id="connector0" name="VCC"/><connector id="connector1" name="GND"/>
 <connector id="connector2" name="GND2"/><connector id="connector3" name="SIG"/>
 <connector id="connector4" name="NO"/><connector id="connector5" name="NO"/></connectors>
 <buses><bus id="g"><nodeMember connectorId="connector1"/><nodeMember connectorId="connector2"/></bus></buses></module>"""


def hole(c):
    """Where Fritzing would draw a breadboard hole like pin1E, in px: columns 9 px apart, A..E climbing up."""
    col, row = int(c[3:-1]), c[-1]
    y = {**{r: 100 - 9 * k for k, r in enumerate("ABCDE")}, **{r: 40 - 9 * k for k, r in enumerate("FGHIJ")},
         "X": 141, "W": 150}[row]
    return 9 * col, y


def connectors(view, links):
    """links: {my connectorId: [(other modelIndex, other connectorId)]}"""
    cs = "".join(f'<connector connectorId="{c}"><connects>'
                 + "".join(f'<connect connectorId="{oc}" modelIndex="{om}"/>' for om, oc in to)
                 + "</connects></connector>" for c, to in links.items())
    return f"<connectors>{cs}</connectors>"


def part(mi, mref, title, bb=None, sch=None, path=""):
    views = f'<breadboardView layer="breadboard"><geometry x="0" y="0"/>{connectors("bb", bb or {})}</breadboardView>'
    if sch:
        views += f'<schematicView layer="schematic"><geometry x="0" y="0"/>{connectors("s", sch)}</schematicView>'
    return f'<instance moduleIdRef="{mref}" modelIndex="{mi}" path="{path}"><title>{title}</title><views>{views}</views></instance>'


def wire(mi, title, a, b, to_a, to_b, colour="#cc1414"):
    x1, y1 = a
    x2, y2 = b
    return (f'<instance moduleIdRef="WireModuleID" modelIndex="{mi}"><title>{title}</title><views>'
            f'<breadboardView layer="breadboardWire"><geometry x="{x1}" y="{y1}" x1="0" y1="0" x2="{x2 - x1}" '
            f'y2="{y2 - y1}" wireFlags="64"/><wireExtras color="{colour}"/>'
            f'{connectors("bb", {"connector0": [to_a], "connector1": [to_b]})}</breadboardView></views></instance>')


def make_fzz(path, with_fzp=True, tricky=False):
    """R1 from 1A to 5F, LED1 from 5J to 3W, C1 in 5E (other half of column 5), U1 off the board.
    Wire1: 1E -> U1.VCC; Wire2: U1.GND -> 20W. Two ground symbols join C1.connector1 and U1.SIG.
    tricky: a power board whose id contains 'Breadboard' (a real part, not a breadboard) on 10A, two headers both
    titled J1, a title with a comma and dot, and U1's two pins named NO wired to them."""
    B, U = "10", "20"
    body = [
        part(B, BB, "Breadboard1", path="/Applications/Fritzing.app/fritzing-parts/core/Half_breadboard.fzp"),
        part("11", "ResistorModuleID", "R1", {"connector0": [(B, "pin1A")], "connector1": [(B, "pin5F")]}),
        part("12", "LEDModuleID", "LED1", {"connector0": [(B, "pin5J")], "connector1": [(B, "pin3W")]}),
        part("13", "CapacitorModuleID", "C1", {"connector0": [(B, "pin5E")]}, sch={"connector1": [("40", "connector0")]}),
        part(U, "testmod", "U1", sch={"connector3": [("41", "connector0")]}),
        part("40", "GroundModuleID", "GND1"),
        part("41", "GroundModuleID", "GND2"),
        wire("30", "Wire1", hole("pin1E"), (200, 50), (B, "pin1E"), (U, "connector0")),
        wire("31", "Wire2", (200, 59), hole("pin20W"), (U, "connector1"), (B, "pin20W"), "#404040"),
    ]
    if tricky:
        body += [
            part("50", "Breadboard Power Supply - SMD v12", "PSU", {"connector0": [(B, "pin10A")]},
                 path=":/pdb/user/Breadboard Power Supply - SMD v13.fzp"),
            part("51", "SwitchModuleID", "S1", {"connector0": [(B, "pin10B")]}),
            part("52", "HeaderModuleID", "J1", sch={"connector0": [(U, "connector4")]}),
            part("53", "HeaderModuleID", "J1", sch={"connector0": [(U, "connector5")]}),
            part("54", "ButtonModuleID", "Ja, aber.", sch={"connector0": [("55", "connector0")]}),
            part("55", "ButtonModuleID", "#2"),
        ]
    fz = f'<?xml version="1.0"?><module><instances>{"".join(body)}</instances></module>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("sketch.fz", fz)
        if with_fzp:
            z.writestr("part.testmod.fzp", FZP)
    return str(path)


def test_list_merges_wires_strips_rails_buses_and_symbols(tmp_path, capsys):
    f = make_fzz(tmp_path / "s.fzz")
    assert fritzing.main(["fritzing", f, "--list"]) == 0
    out, err = capsys.readouterr()
    rows = out.strip().splitlines()
    assert rows[0] == "from,to,net"
    pairs = {tuple(r.split(",")[:2]) for r in rows[1:]}
    assert pairs == {("R1.connector0", "U1.VCC"),                # strip 1A-1E, then Wire1
                     ("LED1.connector0", "R1.connector1"),       # strip 5F-5J
                     ("LED1.connector1", "U1.GND"), ("U1.GND", "U1.GND2"),   # rail W, Wire2, the .fzp's bus: a chain
                     ("C1.connector1", "U1.SIG")}                # two ground symbols
    assert len({r.split(",")[2] for r in rows[1:]}) == 4         # the 3-pin chain shares one net
    assert "C1.connector0" not in out                            # 5E is not 5F: the two halves stay apart
    assert "# U1,testmod,found" in err and "# R1,ResistorModuleID,unknown" in err
    assert "pin names unknown for C1, LED1, R1" in err
    assert "Breadboard1" not in out and "Breadboard1" not in err      # a hash-id breadboard is still a breadboard


def test_list_survives_real_world_titles_and_pin_names(tmp_path, capsys):
    f = make_fzz(tmp_path / "s.fzz", tricky=True)
    assert fritzing.main(["fritzing", f, "--list"]) == 0
    out, err = capsys.readouterr()
    rows = list(csv.reader(io.StringIO(out)))
    assert all(len(r) == 3 for r in rows)
    pairs = {tuple(r[:2]) for r in rows[1:]}
    assert ("PSU.connector0", "S1.connector0") in pairs           # a part named like a breadboard is still a part
    assert ("J1.connector0", "U1.NO@connector4") in pairs and ("J1_2.connector0", "U1.NO@connector5") in pairs
    assert ("2.connector0", "Ja_aber.connector0") in pairs or ("Ja_aber.connector0", "2.connector0") in pairs
    assert not any(line.startswith("#") for line in out.splitlines())
    assert "# PSU,Breadboard Power Supply - SMD v12,unknown" in err
    assert "part 'J1' is called J1_2 here" in err and "part 'Ja, aber.' is called Ja_aber" in err
    assert "U1: its .fzp gives several pins the same name (NO)" in err


def test_bad_xml_and_errors_go_to_stderr(tmp_path, capsys):
    bad = tmp_path / "bad.fzz"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("a.fz", "<module><instances>")
    assert fritzing.main(["fritzing", str(bad), "--list"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "a.fz is not valid XML" in err


def test_list_without_fzp_keeps_connector_ids(tmp_path, capsys):
    f = make_fzz(tmp_path / "s.fzz", with_fzp=False)
    assert fritzing.main(["fritzing", f, "--list"]) == 0
    out, err = capsys.readouterr()
    assert "R1.connector0,U1.connector0" in out and "VCC" not in out
    assert "# U1,testmod,unknown" in err
    assert "Rename only when writing your own wiring table" in err and "before routing" not in err


def test_convert_writes_a_project_and_never_overwrites(tmp_path, capsys):
    f = make_fzz(tmp_path / "s.fzz")
    out = tmp_path / "out"
    assert fritzing.main(["fritzing", f, str(out)]) == 0
    printed = capsys.readouterr().out
    assert "2 wires" in printed and "off the breadboard" not in printed     # notes go to the file, not the screen
    assert f"(guesses and skipped items), one per line in {out / 'convert_notes.txt'}" in printed
    assert f"next: wire-anything check {out / 'project.json'}, then wire-anything {out / 'project.json'} {out / 'out'}" \
        in printed
    for name in ("project.json", "wiring.csv", "human.json", "convert_notes.txt", "parts/base.stl"):
        assert (out / name).exists(), name
    assert "U1 (testmod): off the breadboard" in (out / "convert_notes.txt").read_text()
    p = wire_anything.load_project(str(out / "project.json"))
    assert p["mode"] == "breadboard"
    assert {(w["from"], w["to"], w["colour"]) for w in p["wires"]} == {("1E", "U1.connector0", "red"),
                                                                     ("U1.connector1", "20W", "black")}
    assert [w["id"] for w in json.loads((out / "human.json").read_text())["wires"]] == ["W1", "W2"]
    (out / "wiring.csv").write_text("mine\n")
    assert fritzing.main(["fritzing", f, str(out)]) == 2             # refuses: the file stays the user's
    assert (out / "wiring.csv").read_text() == "mine\n"
    assert fritzing.main(["fritzing", f, str(out), "--force"]) == 0
    assert (out / "wiring.csv").read_text().startswith("from,to,colour,note")
    spaced = tmp_path / "my box"
    assert fritzing.main(["fritzing", f, str(spaced)]) == 0           # the next hint stays one path per argument
    assert f"next: wire-anything check '{spaced / 'project.json'}', then" in capsys.readouterr().out


def test_bad_input_is_usage_error(tmp_path, capsys):
    junk = tmp_path / "x.fzz"
    junk.write_text("not a zip")
    assert fritzing.main(["fritzing", str(junk), "--list"]) == 2
    assert fritzing.main(["fritzing", str(junk)]) == 2                       # neither OUT_DIR nor --list
    assert fritzing.main(["fritzing", "--help"]) == 0
