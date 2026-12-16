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
wire-anything mcp                         the same as MCP tools, over stdio
```

## How it routes

It runs an A* search on a grid of height maps, one wire at a time, then rips up and reroutes every wire a few times. The cost counts length, bends, climbing onto parts, crossings and wires lying on each other, and gives a small discount for running beside another wire. It doesn't use a trained model.

## Working on it

- **Tests:** `.venv/bin/python -m pytest -q` (about 10 minutes; most of that is routing).
- **Judge a routing change** on many cases: `python -m wire_anything.bench`. Tune on the `tune` split, then confirm on `test`.
- **The optional compiled core** (`core/`, Rust) makes the search about 15 times faster: `cd core && maturin build --release`, then install the wheel. Everything works without it.

## Licence

Free for non-commercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): personal projects, study, research, hobby builds, schools and charities. Commercial use needs a separate licence from the author. This makes the code source-available, not "open source" in the official sense, because it limits who may use it.
