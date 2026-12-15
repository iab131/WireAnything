"""CAD export of routed wires, for editing in Fusion, SOLIDWORKS, Onshape or FreeCAD.

wires.step: one solid per wire, a tube swept along its path with a round bend at every corner, named by wire id and
coloured. wires_paths.step: the same centre lines as curves (lines and arcs) only. wires_paths.dxf: each wire's routed
corner points as a 3D polyline, on a layer named after the wire. The STEP files need OpenCascade (`pip install
cadquery-ocp`); without it they are skipped with a message. The DXF needs nothing."""
import math
import re

# Bends aim for this many wire diameters of radius, and never go below 1 diameter when the path leaves room.
BEND_DIAMETERS = 4
MIN_BEND_DIAMETERS = 1

# AutoCAD colour index for the colour names the project file uses.
ACI = {"red": 1, "yellow": 2, "green": 3, "blue": 5, "purple": 6, "white": 7, "black": 250, "orange": 30,
       "brown": 34, "grey": 8, "gray": 8}


def _sub(a, b):
    return [a[k] - b[k] for k in range(3)]


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v]


def corners(path, tol=1e-6):
    """The path without repeated points or points in the middle of a straight run."""
    pts = [list(path[0])]
    for q in path[1:]:
        if math.dist(q, pts[-1]) > 1e-4:
            pts.append(list(q))
    out = [pts[0]]
    for k in range(1, len(pts) - 1):
        u, v = _unit(_sub(pts[k], out[-1])), _unit(_sub(pts[k + 1], pts[k]))
        if 1 - sum(a * b for a, b in zip(u, v)) > tol:
            out.append(pts[k])
    if len(pts) > 1:
        out.append(pts[-1])
    return out


def fillet(path, diameter):
    """The path as ("line", a, b) and ("arc", start, middle, end) pieces, with a round bend at each corner. A bend aims
    for BEND_DIAMETERS x the wire diameter; where corners sit close together, neighbouring bends share the straight
    between them, so a bend gets smaller only where the path has no room. Returns (pieces, smallest bend radius)."""
    p = corners(path)
    n = len(p)
    if n < 2:
        return [], None
    want = BEND_DIAMETERS * diameter
    turn = [0.0] * n                                            # turn angle at each corner
    for k in range(1, n - 1):
        u, v = _unit(_sub(p[k], p[k - 1])), _unit(_sub(p[k + 1], p[k]))
        turn[k] = math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(u, v)))))
    tan = [math.tan(a / 2) for a in turn]
    r = [want] * n                                              # each bend's radius
    for k in range(n - 1):                                      # two bends on one straight may not overlap: where
        room = math.dist(p[k], p[k + 1]) * 0.999                # they would, both get the same radius that fits
        if (tan[k] + tan[k + 1]) * want > room:
            for j in (k, k + 1):
                r[j] = min(r[j], room / (tan[k] + tan[k + 1]))
    t = [r[k] * tan[k] for k in range(n)]
    pieces, start, smallest = [], p[0], None
    for k in range(1, n - 1):
        if t[k] < 1e-6 or turn[k] > math.pi - 1e-3:            # a U-turn back on itself cannot be rounded
            pieces.append(("line", start, p[k]))
            start = p[k]
            continue
        u, v = _unit(_sub(p[k], p[k - 1])), _unit(_sub(p[k + 1], p[k]))
        a = [p[k][i] - u[i] * t[k] for i in range(3)]
        b = [p[k][i] + v[i] * t[k] for i in range(3)]
        bis = _unit([v[i] - u[i] for i in range(3)])            # from the corner towards the bend's centre
        centre = [p[k][i] + bis[i] * r[k] / math.cos(turn[k] / 2) for i in range(3)]
        mid = _unit([p[k][i] - centre[i] for i in range(3)])
        m = [centre[i] + mid[i] * r[k] for i in range(3)]
        if math.dist(start, a) > 1e-6:
            pieces.append(("line", start, a))
        pieces.append(("arc", a, m, b))
        start = b
        smallest = r[k] if smallest is None else min(smallest, r[k])
    pieces.append(("line", start, p[-1]))
    return pieces, smallest


def length(pieces):
    """Length of a filleted path."""
    total = 0.0
    for pc in pieces:
        if pc[0] == "line":
            total += math.dist(pc[1], pc[2])
        else:
            a, m, b = pc[1:]
            chord = math.dist(a, b)
            h = math.dist(m, [(a[i] + b[i]) / 2 for i in range(3)])     # sagitta
            r = (chord * chord / 4 + h * h) / (2 * h)
            total += 2 * r * math.asin(min(1.0, chord / (2 * r)))
    return total


def rgb(hexc):
    hexc = hexc.lstrip("#")
    if len(hexc) == 3:
        hexc = "".join(c * 2 for c in hexc)
    return [int(hexc[i:i + 2], 16) / 255 for i in (0, 2, 4)]


def write_dxf(report, path):
    """Each wire's routed corner points as a 3D polyline (DXF R12), on a layer named after the wire, in its colour.
    The corners stay sharp here, as editable points: the CAD program rounds them when it sweeps a tube."""
    def layer(w):
        return re.sub(r'[<>/\\":;?*|=`,\s]', "_", str(w["id"]))

    o = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
         "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", str(len(report["wires"]) + 1),
         "0", "LAYER", "2", "0", "70", "0", "62", "7", "6", "CONTINUOUS"]
    for w in report["wires"]:
        o += ["0", "LAYER", "2", layer(w), "70", "0", "62", str(ACI.get(w.get("colour", ""), 7)), "6", "CONTINUOUS"]
    o += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for w in report["wires"]:
        o += ["0", "POLYLINE", "8", layer(w), "66", "1", "10", "0", "20", "0", "30", "0", "70", "8"]
        for q in corners(w["path"]):
            o += ["0", "VERTEX", "8", layer(w), "10", f"{q[0]:.4f}", "20", f"{q[1]:.4f}", "30", f"{q[2]:.4f}",
                  "70", "32"]
        o += ["0", "SEQEND", "8", layer(w)]
    o += ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w") as f:
        f.write("\n".join(o) + "\n")


def have_occ():
    try:
        import OCP  # noqa: F401
        return True
    except ImportError:
        return False


def write_step(report, colours, solids_path, paths_path, log=print):
    """wires.step (a solid tube per wire) and wires_paths.step (centre lines only), both with wire ids as names
    and the wire colours. Needs OCP (pip install cadquery-ocp). Returns the smallest bend radius per wire."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe
    from OCP.GC import GC_MakeArcOfCircle, GC_MakeSegment
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Message import Message
    from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_ColorCurv, XCAFDoc_ColorGen, XCAFDoc_DocumentTool

    def pnt(q):
        return gp_Pnt(*map(float, q))

    def doc():
        d = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
        return d, XCAFDoc_DocumentTool.ShapeTool_s(d.Main()), XCAFDoc_DocumentTool.ColorTool_s(d.Main())

    def add(tools, shape, name, colour, kind):
        label = tools[1].AddShape(shape, False)
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
        tools[2].SetColor(label, Quantity_Color(*colour, Quantity_TOC_sRGB), kind)

    def save(tools, path):
        Message.DefaultMessenger_s().ChangePrinters().Clear()   # OpenCascade prints a banner per shape otherwise
        writer = STEPCAFControl_Writer()
        writer.SetNameMode(True)
        writer.SetColorMode(True)
        writer.Transfer(tools[0], STEPControl_AsIs)
        if writer.Write(path) != IFSelect_RetDone:
            raise OSError(f"could not write {path}")

    solids, paths, bends = doc(), doc(), {}
    for w in report["wires"]:
        pieces, smallest = fillet(w["path"], w["diameter_mm"])
        if not pieces:
            continue
        bends[w["id"]] = smallest
        mw = BRepBuilderAPI_MakeWire()
        for pc in pieces:
            curve = (GC_MakeSegment(pnt(pc[1]), pnt(pc[2])) if pc[0] == "line"
                     else GC_MakeArcOfCircle(pnt(pc[1]), pnt(pc[2]), pnt(pc[3]))).Value()
            mw.Add(BRepBuilderAPI_MakeEdge(curve).Edge())
        spine = mw.Wire()
        colour = rgb(colours.get(w.get("colour", ""), "#888"))
        add(paths, spine, str(w["id"]), colour, XCAFDoc_ColorCurv)
        a, b = pieces[0][1], pieces[0][2]
        circle = gp_Circ(gp_Ax2(pnt(a), gp_Dir(*_sub(b, a))), w["diameter_mm"] / 2)
        disc = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire()).Face()
        pipe = BRepOffsetAPI_MakePipe(spine, disc)
        pipe.Build()
        if not pipe.IsDone():
            log(f"STEP: could not sweep wire {w['id']}, left out of {solids_path}")
            continue
        add(solids, pipe.Shape(), str(w["id"]), colour, XCAFDoc_ColorGen)
    save(solids, solids_path)
    save(paths, paths_path)
    return bends
