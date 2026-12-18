"""The compiled search (core/) must find exactly the paths the Python search finds. Every path() call in these runs
does both and compares them. Skipped when the core is not built. Run: pytest -q tests/test_core.py
The generated kinds include levelled ones (stacked, divider, harness). Also the git-ignored real models: WIRE_ANYTHING_REAL=test pytest -q tests/test_core.py (slow: Python speed)."""
import glob
import inspect
import os

import pytest

import wire_anything
from wire_anything import gen, route

import test_cleanup
import test_import
import test_router
import test_sizes

core = pytest.importorskip("wire_anything_core")


@pytest.fixture
def both(monkeypatch):
    real, calls = route.Router.path, []

    def one(self, w, free_exits, c):
        monkeypatch.setattr(route, "CORE", c)
        try:
            return real(self, w, free_exits)
        except route.NoRoute:
            return None

    def checked(self, w, free_exits=False):
        py, rs = one(self, w, free_exits, None), one(self, w, free_exits, core)
        assert py == rs, f"wire {w['id']}: Python {py} != compiled {rs}"
        calls.append(w["id"])
        if py is None:
            raise route.NoRoute(f"wire {w['id']}")
        return py

    monkeypatch.setattr(route.Router, "path", checked)
    return calls


EXISTING = [f for m in (test_router, test_import, test_cleanup, test_sizes) for n in dir(m) if n.startswith("test_")
            for f in [getattr(m, n)] if set(inspect.signature(f).parameters) <= {"tmp_path"}]   # ones that only need a folder


@pytest.mark.parametrize("test", EXISTING, ids=lambda f: f.__name__)
def test_same_paths_on_tests(test, both, tmp_path):
    test(*[tmp_path] * len(inspect.signature(test).parameters))


@pytest.mark.parametrize("kind", ["breadboard", "enclosure", "stacked", "divider", "harness"])
@pytest.mark.parametrize("seed", [1, 2])
def test_same_paths_on_generated(kind, seed, both, tmp_path):
    wire_anything.run(gen.make(kind, seed, str(tmp_path / "case")), None, log=lambda *_: None)
    assert both


REAL = sorted(glob.glob(os.path.join(os.environ.get("WIRE_ANYTHING_REAL", "-"), "*", "project.json")))


@pytest.mark.parametrize("project", REAL, ids=lambda p: os.path.basename(os.path.dirname(p)))
def test_same_paths_on_real(project, both):
    wire_anything.run(project, None, log=lambda *_: None)
    assert both
