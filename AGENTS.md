# Notes for coding agents

This repo is Wire Anything, an automatic wire router for 3D-printed enclosures and breadboards.

**To wire someone's project:** follow `skills/wire-anything/SKILL.md`.

**To work on Wire Anything itself:**

- **Run the tests:** `.venv/bin/python -m pytest -q`.
- **Judge any routing change** on many cases with `python -m wire_anything.bench`. Tune on the `tune` split, then confirm on `test`. Never tune on one model.
- **Keep the pure-Python path working,** even when the compiled core is installed.
- **Commands an agent reads:** plain text, one fact per line, with units, and every warning says what it means for routing and what to do.
- **When a command or file format changes,** update the skill's reference files too. They quote real output.
