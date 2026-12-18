# Wire Anything

Wire Anything finds a path for every wire in a hobby electronics build, inside a 3D-printed enclosure or on a breadboard. It then checks that the wires fit and the lid closes, and writes a cut list and the wires in 3D.

It is made for AI coding agents. The skill in `skills/wire-anything/` teaches an agent the whole job: read the person's model, firmware and schematic, write the project, route it, and fix what the report says.

## Install

```bash
uv tool install "wire-anything[step,mcp] @ git+https://github.com/iab131/wire-anything"
```

- `step` reads STEP models.
- `mcp` runs the MCP server for AI apps.
- `cad` writes the wires as STEP.

## Give the skill to your agent

- **Claude Code:** copy `skills/wire-anything` into `~/.claude/skills/` (every project) or `.claude/skills/` (one project).
- **Other agents:** point them at `skills/wire-anything/SKILL.md`. It is plain markdown.
- **MCP tools** (Claude Desktop, Cursor and others): add a server that runs `wire-anything mcp`.

## Commands

```
wire-anything project.json [out] [--formats stl,glb,step,dxf,grooves]   route, check, write the results
wire-anything check project.json          everything wrong that can be found without routing
wire-anything pins project.json           every pin a wire can use
wire-anything boards [--show KEY]         the parts library, or one board in detail
wire-anything inspect FILE|project.json   units, bodies, flat levels, whether the lid sits over the base
wire-anything split FILE OUT_DIR          one STL per body of an assembly
wire-anything probe project.json X Y      what lies along a vertical line, and the height for a pin there
wire-anything fritzing SKETCH.fzz OUT     a breadboard project from a Fritzing sketch (--list: its connections)
wire-anything animate project.json [OUT]  after routing: animate.html, every wire growing in 3D
wire-anything mcp                         the same as MCP tools, over stdio
```

## How it routes

It runs an A* search in 3D: across a grid, and up or down along the base's normal in layers one wire thick. A wire keeps one height and goes straight up or down only where that pays: to reach a pin at another height, or to pass over a part or another wire. The cost counts length, bends, height changes, running high and crossings, and gives a small discount for running beside another wire. By default it routes one wire at a time, then rips up and reroutes every wire a few times. With `"settings": {"together": true}` it routes every wire at once and lets them negotiate for room over several rounds (negotiated congestion, as chip routers do): neater bundles, much slower. It doesn't use a trained model.

## Working on it

- **Tests:** `.venv/bin/python -m pytest -q` (about 10 minutes; most of that is routing).
- **Judge a routing change** on many cases: `python -m wire_anything.bench`. Tune on the `tune` split, then confirm on `test`.
- **The optional compiled core** (`core/`, Rust) makes the search many times faster: `cd core && maturin build --release`, then install the wheel. Everything works without it, but a big project in plain Python can take many minutes. The core and `search()` in route.py are the same search step for step; `tests/test_core.py` checks they find the same paths.

## Licence

Free for non-commercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): personal projects, study, research, hobby builds, schools and charities. Commercial use needs a separate licence from the author. This makes the code source-available, not "open source" in the official sense, because it limits who may use it.
