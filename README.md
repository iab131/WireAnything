<p align="center">
  <img src="docs/logo.svg" width="220" alt="Wire Anything logo: WIRE in blue pixel letters, ANYTHING under it, three routed wires">
</p>

<h1 align="center">Wire Anything</h1>

<p align="center"><b>Tell your coding agent to wire up your build. It finds a path for every wire.</b></p>

<p align="center">
Give your agent the 3D model of your enclosure and the pins you use. Wire Anything finds a path for every wire,
checks that the lid still closes, and gives you a cut list in build order and the wires as 3D files.
</p>

<p align="center">
  <a href="LICENSE.md"><img src="https://img.shields.io/badge/licence-free%20for%20non--commercial%20use-f2b705" alt="Licence: free for non-commercial use"></a>
  <a href="#give-the-skill-to-your-agent"><img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin"></a>
  <a href="#give-the-skill-to-your-agent"><img src="https://img.shields.io/badge/Agent%20Skill-any%20agent-1f8fff" alt="Agent Skill for any agent"></a>
  <a href="#give-the-skill-to-your-agent"><img src="https://img.shields.io/badge/MCP-server-21a35a" alt="MCP server"></a>
</p>

<p align="center">
  <img src="docs/rewire.gif" width="720" alt="46 tangled wires float out of a desk pet's head and drop one by one into routed paths">
</p>

<p align="center"><i>The 46 wires in a desk pet's head, routed by Wire Anything.</i></p>

## Install

1. Install the router. You need [uv](https://docs.astral.sh/uv/).

   ```bash
   uv tool install "wire-anything[step,mcp] @ git+https://github.com/iab131/WireAnything"
   ```

   `step` reads STEP models, `mcp` runs the MCP server, and `cad` writes the wires as STEP.

2. Give the skill to your agent. Pick the one you use.

## Give the skill to your agent

**Claude Code.** Add it as a plugin, in a Claude Code session:

```
/plugin marketplace add iab131/WireAnything
/plugin install wire-anything@wire-anything
```

**Codex, Cursor, Gemini CLI, OpenCode and other agents.** The skill follows the open [Agent Skills](https://github.com/vercel-labs/skills) format, so one command installs it for the agents it finds on your machine (add `-g` for every project):

```bash
npx skills add iab131/WireAnything
```

**Apps that use MCP** (Claude Desktop, Cursor, Windsurf and others). Add this server to the app's MCP settings:

```json
{
  "mcpServers": {
    "wire-anything": { "command": "wire-anything", "args": ["mcp"] }
  }
}
```

**Any other agent.** Copy `skills/wire-anything` into the folder your agent reads skills from, or point it at `skills/wire-anything/SKILL.md`. It is plain markdown.

Then ask your agent something like *"wire up my project"* in the folder with your model and firmware.

## What goes in, what comes out

- **In:** the enclosure as STL, STEP, 3MF, OBJ or GLB (or a flat breadboard), the boards from the built-in library or your own pads, and which pins connect: from a KiCad netlist, a Fritzing sketch, your firmware's pin numbers or a pin table.
- **Out:** a path for every wire, a report of anything that doesn't fit, cut lengths and a cut list in build order, the wires as STL, GLB, STEP or DXF, and a base to print with a groove under each wire.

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

<p align="center">
  <img src="docs/grow.gif" width="720" alt="Each routed wire grows out from its pin along its path, one after another">
</p>

It runs an A* search in 3D: across a grid, and up or down along the base's normal in layers one wire thick. A wire keeps one height and goes straight up or down only where that pays: to reach a pin at another height, or to pass over a part or another wire. The cost counts length, bends, height changes, running high and crossings, and gives a small discount for running beside another wire. By default it routes one wire at a time, then rips up and reroutes every wire a few times. With `"settings": {"together": true}` it routes every wire at once and lets them negotiate for room over several rounds (negotiated congestion, as chip routers do): neater bundles, much slower. With `"settings": {"routing": "2d"}` each wire instead lies as low as it can and rises only to pass over a wire or a part, or to reach a pin: lower and flatter, with about 20% more wire. 3D is the default. It doesn't use a trained model.

## Working on it

- **Tests:** `.venv/bin/python -m pytest -q` (about 10 minutes; most of that is routing).
- **Judge a routing change** on many cases: `python -m wire_anything.bench`. Tune on the `tune` split, then confirm on `test`.
- **The optional compiled core** (`core/`, Rust) makes the search many times faster: `cd core && maturin build --release`, then install the wheel. Everything works without it, but a big project in plain Python can take many minutes. The core and `search()` in route.py are the same search step for step; `tests/test_core.py` checks they find the same paths.

## Licence

Free for non-commercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): personal projects, study, research, hobby builds, schools and charities. Commercial use needs a separate licence from the author. This makes the code source-available, not "open source" in the official sense, because it limits who may use it.
