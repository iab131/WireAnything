"""python -m wire_anything project.json [out_dir] [--formats stl,glb,step,dxf,grooves]: route, check, and write the results
(default: out/ beside the project). --formats picks the wire files (default stl,glb): step writes wires.step (a solid
per wire) and wires_paths.step (centre lines), dxf writes wires_paths.dxf (a 3D polyline per wire, one layer each), grooves
writes base_grooved.stl (the printed base with a channel under each wire that lies on its floor).
python -m wire_anything pins project.json: every pin a wire can use (name, label, part, position), as CSV, so a person or
an agent can write a wiring table with names that exist.
python -m wire_anything boards: the boards in the built-in parts library; boards --show KEY [--notes]: one board's size,
pin 1, USB end, body blocks, how rotate turns it, and every pin's position; --notes adds its notes (sources, caveats).
python -m wire_anything inspect|split|probe|fritzing|check ...: helpers before routing; run one with --help.
python -m wire_anything animate project.json [out_dir]: after routing, animate.html with every wire growing in 3D.
python -m wire_anything mcp: the same as tools for AI apps (Model Context Protocol, over stdio); needs `pip install mcp`."""
import csv
import importlib
import os
import sys

from . import FORMATS, run

# command -> the module whose main(argv) runs it, so each helper lives in its own file
HELPERS = {"inspect": "geometry", "split": "geometry", "probe": "geometry", "fritzing": "fritzing", "check": "precheck",
           "animate": "animate"}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    if argv[0] in HELPERS:
        return importlib.import_module(f".{HELPERS[argv[0]]}", __package__).main(argv)
    if argv[0] == "mcp" and len(argv) == 1:
        from .mcp import main as mcp_main
        return mcp_main()
    if argv[0] == "pins" and len(argv) == 2:
        from .mcp import list_pins
        w = csv.writer(sys.stdout)
        w.writerow(["pin", "label", "part", "x", "y", "z"])
        for p in list_pins(argv[1]):
            w.writerow([p["pin"], p["label"], p["part"], *p["at"]])
        return 0
    if argv[0] == "boards" and len(argv) == 1:
        from .mcp import list_boards
        for b in list_boards():
            print(f"{b['key']:20s} {b['pins']:3d} pins  {b['name']}")
        return 0
    if argv[0] == "boards" and len(argv) in (3, 4) and argv[1] == "--show" and argv[3:] in ([], ["--notes"]):
        from .parts import Library, describe
        try:
            print("\n".join(describe(Library().get(argv[2]), notes=len(argv) == 4)))
        except ValueError as e:
            print(e)
            return 2
        return 0
    args, formats = list(argv), ["stl", "glb"]
    if "--formats" in args:
        k = args.index("--formats")
        formats = [f.strip().lower() for f in (args[k + 1] if k + 1 < len(args) else "").split(",") if f.strip()]
        del args[k:k + 2]
        if not formats or set(formats) - set(FORMATS):
            print(f"--formats takes a comma-separated list of: {', '.join(FORMATS)}")
            return 2
    if not args or len(args) > 2:
        print(__doc__)
        return 2
    project = args[0]
    out = args[1] if len(args) > 1 else os.path.join(os.path.dirname(os.path.abspath(project)), "out")
    report = run(project, out, formats=formats)
    print(f"wrote {out}/report.txt, result.json, cutlist.csv, wiring.wireviz.yml, top.svg and wires as {','.join(formats)}")
    if not report["passed"]:
        print("FAILED: see problems in result.json")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
