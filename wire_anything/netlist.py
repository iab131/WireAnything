"""Which pins connect, read from files a project already has, turned into the wire list.

  KiCad netlist (.net, from the schematic: File > Export > Netlist): every net joins some (ref, pin) pairs.
  CSV wiring table: one wire per row, columns from,to and optionally colour,note; ends like U1.21 or U1.GP15.

A net that joins more than two pins becomes the shortest set of wires that links them all (a minimum spanning tree
over the pads' positions), so each pin gets one or two wires, not a star. Ground nets are black, power nets red,
the rest take a colour each.
"""
import csv
import math

from . import sexp

GROUND = ("GND", "VSS", "0V")
POWER = ("VCC", "VDD", "3V3", "3.3V", "5V", "VIN", "VBUS", "VBAT", "+")
SIGNAL = ["blue", "green", "yellow", "orange", "purple", "white", "brown", "grey"]


def colour_for(net, k):
    n = net.upper().lstrip("/")
    if any(g in n for g in GROUND):
        return "black"
    if n.startswith("+") or any(p in n for p in POWER if p != "+"):
        return "red"
    return SIGNAL[k % len(SIGNAL)]


def read_kicad(path):
    """[(net name, [(ref, pin)])] from a KiCad netlist."""
    with open(path) as f:
        root = sexp.parse(f.read())
    nets = sexp.first(root, "nets")
    if nets is None:
        raise ValueError(f"{path}: no (nets ...) section; export a KiCad netlist")
    out = []
    for net in sexp.find(nets, "net"):
        nodes = [(sexp.value(n, "ref"), sexp.value(n, "pin")) for n in sexp.find(net, "node")]
        out.append((sexp.value(net, "name", ""), [(r, p) for r, p in nodes if r and p]))
    return out


def read_csv(path):
    """Wires straight from a table with columns from,to and optionally colour, note, diameter_mm, awg."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if rows and not {"from", "to"} <= set(rows[0]):
        raise ValueError(f"{path}: needs columns 'from' and 'to'")
    keep = ("colour", "note", "diameter_mm", "awg")         # optional columns, copied when filled in
    return [{"from": r["from"].strip(), "to": r["to"].strip(), **{k: r[k].strip() for k in keep if (r.get(k) or "").strip()}}
            for r in rows if r.get("from") and r.get("to")]


def nets_to_wires(nets, pads):
    """Wires for every net, and the (net, ref.pin) nodes skipped because no pad of that name exists (the part is
    not placed in the model)."""
    wires, skipped = [], []
    k = 0
    for name, nodes in nets:
        ends = []
        for ref, pin in nodes:
            pad = f"{ref}.{pin}"
            if pad in pads:
                ends.append(pad)
            else:
                skipped.append((name, pad))
        ends = list(dict.fromkeys(ends))
        if len(ends) < 2:
            continue
        colour = colour_for(name, k)
        k += colour not in ("black", "red")
        tree = {ends[0]}
        while len(tree) < len(ends):                        # Prim: join the nearest pad not yet linked
            a, b = min(((a, b) for a in tree for b in ends if b not in tree),
                       key=lambda e: math.dist(pads[e[0]]["at"], pads[e[1]]["at"]))
            tree.add(b)
            n = sum(w["net"] == name for w in wires) + 1
            label = name.lstrip("/") or "net"
            wires.append({"id": f"{label}-{n}", "from": a, "to": b, "colour": colour, "net": name,
                          "note": f"net {label}"})
    return wires, skipped
