"""A WireViz file (https://github.com/wireviz/WireViz) for the routed wires: run `wireviz wiring.wireviz.yml` to get
a harness diagram and a parts list. Each board or part becomes a connector with the pins wires use; each wire
becomes a one-wire cable with its colour and cut length. Written as JSON, which YAML readers accept as it is.
WireViz is a separate program (GPL-3.0): Wire Anything only writes its input file."""
import json
import re

CODES = {"red": "RD", "black": "BK", "blue": "BU", "green": "GN", "yellow": "YE", "orange": "OG", "purple": "VT",
         "white": "WH", "brown": "BN", "grey": "GY", "gray": "GY", "pink": "PK"}


def name(s):
    """WireViz reads '.' as a template marker and reserves names starting with '__': keep letters, digits, - _."""
    s = re.sub(r"[^A-Za-z0-9_-]", "_", s)
    return ("X" + s) if s.startswith("__") or not s else s


def pin_id(pin):
    """WireViz matches numeric pins as numbers."""
    return int(pin) if pin.isdigit() else pin


def to_wireviz(report):
    connectors, cables, connections = {}, {}, []
    for w in report["wires"]:
        ends = []
        for end in (w["from"], w["to"]):
            part, _, pin = end.partition(".")
            c = connectors.setdefault(name(part), {"pins": [], "pinlabels": [], "notes": part})
            pin = pin_id(pin or end)
            if pin not in c["pins"]:
                c["pins"].append(pin)
                c["pinlabels"].append(w.get(f"{'from' if end == w['from'] else 'to'}_label", "") or str(pin))
            ends.append((name(part), pin))
        cable = name(w["id"])
        gauge = {"gauge": f"{w['awg']} AWG"} if w.get("awg") else {}
        cables[cable] = {"wirecount": 1, "colors": [CODES.get(w.get("colour", ""), "GY")], **gauge,
                         "length": round(w["cut_mm"] / 1000, 3), **({"notes": w["note"]} if w.get("note") else {})}
        connections.append([{ends[0][0]: ends[0][1]}, {cable: 1}, {ends[1][0]: ends[1][1]}])
    for c in connectors.values():
        if all(not label for label in c["pinlabels"]):
            del c["pinlabels"]
    return json.dumps({"connectors": connectors, "cables": cables, "connections": connections}, indent=1) + "\n"
