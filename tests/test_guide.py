"""The build guide's wiring order. Run: pytest -q"""
from wire_anything import build_order


def test_build_order_puts_wires_under_first_and_keeps_boards_together():
    # laid in this order: A flat; C (other boards); B crosses over A; D flat, far off; E meets A only at A's pin
    paths = {"A": [(0, 0, 1), (10, 0, 1)],
             "C": [(0, 30, 1), (10, 30, 1)],
             "B": [(5, -5, 1), (5, 0, 2.2), (5, 5, 1)],
             "D": [(0, 60, 1), (10, 60, 1)],
             "E": [(10, 0, 1), (10.3, 0, 2.2), (10, 5, 1)]}
    ends = {k: (p[0], p[-1]) for k, p in paths.items()}
    order = [{"id": "A", "from": "ESP.1", "to": "PICO.1"}, {"id": "C", "from": "ESP.2", "to": "OLED.1"},
             {"id": "B", "from": "ESP.3", "to": "PICO.2"}, {"id": "D", "from": "ESP.4", "to": "PICO.3"},
             {"id": "E", "from": "PICO.1", "to": "PICO.9"}]
    steps = build_order(order, paths, {k: 0.5 for k in paths}, ends, joint=2.0)
    assert steps["B"][1] == ["A"]                            # B goes over A
    assert steps["E"][1] == []                               # twisted in at A's pin: not on it
    assert [x for _, x in sorted((s, x) for x, (s, _) in steps.items())] == ["A", "B", "D", "C", "E"]
