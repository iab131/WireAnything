"""python -m wire_anything mcp: Wire Anything as tools for AI apps that speak the Model Context Protocol (Claude Desktop,
Claude Code, Cursor...), over stdio. Needs `pip install mcp`.

Each tool is a plain function here, so tests call them directly. Edits go through edit.Project, which writes
the whole file or nothing. A project is a project.json path or the folder that holds it."""
import difflib
import functools
import os
import sys
import threading

from . import failures, load_project, run, text_report
from . import precheck
from .parts import Library, describe
from .route import MODES, ROUTING
from .edit import NEW_PROJECT, Project, labels, number

INSTALL = "The Wire Anything MCP server needs the MCP Python SDK: run `pip install mcp` in the Python that runs Wire Anything."
INSTRUCTIONS = """Wire Anything routes wires inside a 3D-printed enclosure or on a breadboard.
Typical order: new_project (or use an existing project.json), add_part for the enclosure model, add_board for each
board from list_boards (describe_board shows its pins and which way it faces), add_pad for loose pins, list_pins,
set_wires with names from list_pins, check_project, then route.
If route reports FAILED or PROBLEM lines, read the reason, change the wiring or placement, and route again.
Give full paths: the server may not run in the project's folder."""

_apps = {}                                  # one Project per file: its locks then guard every call on that file
_apps_lock = threading.Lock()


def _path(project):
    project = os.path.abspath(os.path.expanduser(project))
    return project if project.lower().endswith(".json") and not os.path.isdir(project) \
        else os.path.join(project, "project.json")


def _app(project, create=False):
    """The Project for a path, loaded fresh from disk (a person or another tool may have changed the file)."""
    path = _path(project)
    if not create and not os.path.exists(path):
        raise ValueError(f"no project at {path}: make one with new_project, or give the path to its project.json")
    with _apps_lock:
        app = _apps.get(path)
        if app is None:
            app = _apps[path] = Project(path)
            return app
    with app.edit_lock:
        app.reload()
    return app


def _summary(app):
    """What a project holds after an edit, small enough for an AI to read every time."""
    p, raw = app.project, app.raw
    return {"project": app.path, "parts": [q.get("file") or q.get("box") for q in raw.get("parts", [])],
            "boards": raw.get("boards", []), "custom_pins": raw.get("pads", {}), "pins": len(p["pads"]),
            "wires": raw.get("wires", []), "netlist": raw.get("netlist")}


def list_boards():
    """The boards in Wire Anything's parts library: key (use it as add_board's part), name and pin count."""
    return [{"key": k, "name": e.get("name", k), "pins": len(e["pins"])} for k, e in sorted(Library().entries.items())]


def describe_board(key: str):
    """One library board: its size, every pin with its label and position at rotate 0, which end its USB port faces,
    where pin 1 is, and how rotate turns it. Read it before placing a board."""
    lib = Library()
    if key not in lib.entries:
        raise ValueError(f"no board {key!r}: list_boards gives every key")
    return describe(lib.get(key))


def check_project(project: str):
    """Everything wrong with a project that can be found without routing, as ERROR and WARN lines: unknown or
    ambiguous pin names (all at once, with close matches), models in metres, parts that are not watertight, pins
    that float or sit inside a part, a lid beside the base. Run it before route; fix every ERROR."""
    lines = precheck.check_project(_path(project))
    return {"ok": not any(line.startswith("ERROR") for line in lines), "lines": lines}


def list_pins(project: str):
    """Every pin a wire can use in a project: name (use it in set_wires), printed label, part and position in mm.
    Works before any wiring exists, and even when the wiring file has mistakes."""
    path = _path(project)
    if not os.path.exists(path):
        raise ValueError(f"no project at {path}")
    try:
        pads = load_project(path, netlist_file=False)["pads"]
    except ValueError as e:
        if not str(e).endswith(": no parts or boards"):
            raise
        pads = _app(path).project["pads"]           # nothing to route on yet: only its custom pins
    return [{"pin": n, "label": d.get("label", ""), "part": n.split(".")[0], "at": [round(v, 2) for v in d["at"]]}
            for n, d in sorted(pads.items())]


def new_project(folder: str, mode: str = "enclosure", wire_diameter_mm: float = NEW_PROJECT["wire_diameter_mm"]):
    """Make an empty project.json in a folder (made if missing). mode: enclosure (wires inside a printed box) or
    breadboard. wire_diameter_mm: the default wire's outer diameter. Refuses to overwrite an existing project."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(sorted(MODES))}")
    number(wire_diameter_mm, "wire_diameter_mm", 0.1, 10)
    if os.path.exists(_path(folder)):
        raise ValueError(f"{_path(folder)} already exists: use it, or pick another folder")
    app = _app(folder, create=True)
    app.setup(mode, wire_diameter_mm)          # also the grid that suits the mode
    return _summary(app)


def add_part(project: str, file: str, side: str = "base"):
    """Add a 3D model (STL, OBJ, 3MF, GLB, or STEP with cascadio) to the project: base (the box wires lie in) or lid.
    The file is copied into parts/ beside the project."""
    app = _app(project)
    app.add_part(os.path.expanduser(file), side)
    return _summary(app)


def add_board(project: str, ref: str, part: str, at: list[float], rotate: int = 0):
    """Place a library board (part: a key from list_boards) named ref (like U1) at [x, y, z] mm, turned by rotate
    degrees (a multiple of 90). Its pins become ref.pin, like U1.21, and can also be named by label, like U1.GP15."""
    app = _app(project)
    app.add_board(ref, part, at, rotate)
    return _summary(app)


def add_pad(project: str, name: str, at: list[float]):
    """Add one loose pin, named part.pin (like sensor.SDA), at [x, y, z] mm: for parts that are not in the library."""
    app = _app(project)
    app.add_pad(name, at)
    return _summary(app)


def set_wires(project: str, wires: list[dict]):
    """Replace the wires in project.json with this list. Each wire: {"from": pin, "to": pin, "colour": one of
    red, black, blue, green, yellow, orange, purple, white, and optionally "awg" (18-26) or "diameter_mm", and
    "note"}. Pins are names from list_pins (U1.21) or a board pin's label (U1.GP15). Nothing is written if any wire
    is wrong; every unknown pin is reported at once. Wires from a wiring file (the project's netlist) stay."""
    app = _app(project)
    pads = app.project["pads"]
    by_label = labels(pads)
    bad = []
    for k, w in enumerate(wires, 1):
        for end in ("from", "to"):
            v = w.get(end) if isinstance(w, dict) else None
            if not isinstance(v, str) or (v not in pads and not by_label.get(v)):
                close = difflib.get_close_matches(str(v), list(pads) + [n for n, p in by_label.items() if p], 3)
                bad.append(f"wire {k} {end} {v!r} is not a pin" + (f" (did you mean {', '.join(close)}?)" if close else ""))
    if bad:
        raise ValueError("nothing was saved: " + "; ".join(bad) + ". list_pins gives every pin name.")
    if wires or app.own:
        # shortcut: new wires get fresh ids (U1, U2... after the old ones), so ids grow if this is called often
        app.edit_wires(add=wires, remove=[i for i in app.own if i])
    return _summary(app)


def route(project: str, out: str | None = None, routing: str | None = None):
    """Route every wire, check the result, and write the files (report.txt, cutlist.csv, wires.stl, wires.glb,
    top.svg...) to out (default: out/ beside the project). Returns whether it passed, one plain line per failed or
    problem wire with the reason, and the cut list. Can take a minute or more on a big project. routing: "3d" (the
    default: each wire takes whatever height pays, climbing over parts and wires) or "2d" (each wire lies as low as it
    can and rises only to pass a wire or part or reach a pin: lower, flatter, a little longer). Given, it is saved in
    the project's settings, so later routes use it too."""
    app = _app(project)
    if routing is not None:
        if routing not in ROUTING:
            raise ValueError(f"routing must be one of {', '.join(sorted(ROUTING))}")
        app.edit(lambda raw: raw.setdefault("settings", {}).update(routing=routing))
    out = os.path.abspath(os.path.expanduser(out)) if out else os.path.join(app.here, "out")
    if not app.project["parts"]:
        raise ValueError("add a part or a board first: there is nothing to route on yet")
    if not app.lock.acquire(blocking=False):
        raise ValueError("a route of this project is already running")
    try:
        report = run(app.path, out, log=lambda *a: print(*a, file=sys.stderr))
    finally:
        app.lock.release()
    with open(os.path.join(out, "cutlist.csv")) as f:
        cut = f.read()
    return {"passed": report["passed"], "summary": text_report(report).splitlines()[0], "problems": failures(report),
            "skipped_pins": app.project.get("skipped_pins", []), "neatness": report["neatness"], "cut_list": cut,
            "out": out}


TOOLS = (list_boards, describe_board, list_pins, check_project, new_project, add_part, add_board, add_pad, set_wires, route)


def server():
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    def tool(fn):
        @functools.wraps(fn)
        def call(*a, **k):
            try:
                return fn(*a, **k)
            except (ValueError, OSError) as e:   # the SDK hides other errors' text; these are the AI's to fix
                raise ToolError(str(e)) from e
        return call

    srv = MCPServer("wire-anything", instructions=INSTRUCTIONS)
    for fn in TOOLS:
        srv.add_tool(tool(fn))
    return srv


def main():
    try:
        srv = server()
    except ImportError as e:
        if (e.name or "").split(".")[0] != "mcp":
            raise
        print(INSTALL, file=sys.stderr)
        return 1
    srv.run("stdio")
    return 0
