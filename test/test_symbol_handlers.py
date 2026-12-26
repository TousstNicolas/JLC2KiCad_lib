"""
Unit tests for JLC2KiCadLib/symbol/symbol_handlers.py's pin and arc handlers, and for
the origin of the symbols.

Regression coverage for https://github.com/TousstNicolas/JLC2KiCad_lib/issues/98:
on some EasyEDA symbols (e.g. connectors), the "pin number" field is a
duplicate of the pin name, while the rendered number is stored separately.
"""

import math
import re

import pytest

from JLC2KiCadLib.symbol.symbol import get_symbol_origin
from JLC2KiCadLib.symbol.symbol_handlers import h_A, h_P, mil2mm


class FakeKicadSymbol:
    drawing = ""
    pinNamesHide = "(pin_names hide)"
    pinNumbersHide = "(pin_numbers hide)"

    def __init__(self):
        self.graphics = []
        self.pins = []


# Real "P" line data for a HR911130A (C54408) MDI0+ pin, split on "~" with
# the leading "P" element removed. data[2] ("MDI0+") duplicates the pin
# name instead of holding a real number ; data[21] ("P2") is the pin number
# actually rendered on the schematic.
CONNECTOR_PIN_DATA = [
    "show",
    "0",
    "MDI0+",
    "280",
    "355",
    "180",
    "gge123",
    "0^^280",
    "355^^M 280 355 h 30",
    "#880000^^1",
    "306",
    "349",
    "0",
    "MDI0+",
    "start",
    "",
    "",
    "#0000FF^^1",
    "294",
    "354",
    "0",
    "P2",
    "end",
    "",
    "",
    "#0000FF^^0",
    "307",
    "355^^0",
    "M 310 358 L 313 355 L 310 352",
]

# Real "P" line data for a STM32F103C8T6 (C8734) VBAT pin, where data[2]
# and data[21] both hold the actual pin number "1".
IC_PIN_DATA = [
    "show",
    "0",
    "1",
    "315",
    "185",
    "180",
    "gge41",
    "0^^315",
    "185^^M315,185h10",
    "#880000^^1",
    "328.7",
    "189",
    "0",
    "VBAT",
    "start",
    "",
    "",
    "#0000FF^^1",
    "324.5",
    "184",
    "0",
    "1",
    "end",
    "",
    "",
    "#0000FF^^0",
    "322",
    "185^^0",
    "M 325 188 L 328 185 L 325 182",
]


def test_connector_pin_uses_rendered_number_instead_of_duplicated_name():
    kicad_symbol = FakeKicadSymbol()

    h_P(CONNECTOR_PIN_DATA, translation=(0, 0), kicad_symbol=kicad_symbol)

    assert 'name "MDI0+"' in kicad_symbol.drawing
    assert 'number "P2"' in kicad_symbol.drawing
    assert 'number "MDI0+"' not in kicad_symbol.drawing


def test_ic_pin_number_and_name_are_unaffected():
    kicad_symbol = FakeKicadSymbol()

    h_P(IC_PIN_DATA, translation=(0, 0), kicad_symbol=kicad_symbol)

    assert 'name "VBAT"' in kicad_symbol.drawing
    assert 'number "1"' in kicad_symbol.drawing


def test_falls_back_to_data_2_when_rendered_number_is_missing():
    data = list(IC_PIN_DATA)
    data[21] = ""  # no rendered number available

    kicad_symbol = FakeKicadSymbol()
    h_P(data, translation=(0, 0), kicad_symbol=kicad_symbol)

    assert 'number "1"' in kicad_symbol.drawing


@pytest.mark.parametrize(
    "point, easyeda_rotation, line, expected",
    [
        # usual pins, on the left (C8734) and on the right of the symbol
        ((315, 185), "180", "M315,185h10", 0),
        ((450, 310), "0", "M 450 310 h -10", 180),
        # the line starts at the body of the symbol (C14663 and C390130)
        ((-20, 0), "180", "M -10 0 h -10", 0),
        ((20, 0), "0", "M 10 0 h 10", 180),
        ((390, 300), "90", "M 390 310 v -10", 270),
        ((390, 340), "270", "M 390 330 v 10", 90),
        # EasyEDA gives the opposite rotation (C89358 and C336466)
        ((350, 290), "0", "M 350 290 h 20", 0),
        ((450, 310), "180", "M 450 310 h -20", 180),
        ((400, 320), "90", "M 400 320 v -19", 90),
        ((400, 280), "270", "M 400 280 v 17", 270),
        # no direction in the line : the rotation is used
        ((315, 185), "180", "M 315 185 h 0", 0),
        ((315, 185), "", "M 315 185 h 0", 180),
    ],
)
def test_pin_points_to_the_body(point, easyeda_rotation, line, expected):
    data = list(IC_PIN_DATA)
    data[3], data[4] = (str(coord) for coord in point)
    data[5] = easyeda_rotation
    data[8] = f"{data[4]}^^{line}"

    kicad_symbol = FakeKicadSymbol()
    h_P(data, translation=(0, 0), kicad_symbol=kicad_symbol)

    # the direction goes from the connection point to the body, 90 being upwards
    assert kicad_symbol.pins[0].rotation == expected
    assert re.search(rf"\(at \S+ \S+ {expected}\)", kicad_symbol.drawing)


def draw_arcs(path):
    """Return the (start, mid, end) points of the arcs drawn for an EasyEDA path"""
    kicad_symbol = FakeKicadSymbol()
    h_A([path], translation=(0, 0), kicad_symbol=kicad_symbol)
    found = re.findall(r"\((?:start|mid|end) (\S+) (\S+)\)", kicad_symbol.drawing)
    points = [(float(x), float(y)) for x, y in found]
    return [tuple(points[i : i + 3]) for i in range(0, len(points), 3)]


def arc_angle(start, mid, end):
    """Angle covered by an arc, in degrees, from the inscribed angle at its middle"""
    a, b = (math.atan2(p[1] - mid[1], p[0] - mid[0]) for p in (start, end))
    inscribed = abs((a - b + math.pi) % (2 * math.pi) - math.pi)
    return 360 - 2 * math.degrees(inscribed)


@pytest.mark.parametrize(
    "path, bump",
    [
        # turn of the coil of an inductor (C167753), slightly over 180°, bumping upwards
        ("M -4 0.07 A 4 3.9 0 1 1 3.965 0.074", 1),
        # the same one, drawn from right to left
        ("M 3.965 0.074 A 4 3.9 0 1 0 -4 0.07", 1),
        # exactly 180°, upwards and downwards
        ("M -5 0 A 5 5 0 0 1 5 0", 1),
        ("M -5 0 A 5 5 0 0 0 5 0", -1),
        # 270°
        ("M -5 5 A 7.0710678 7.0710678 0 1 1 5 5", 1),
    ],
)
def test_wide_arcs_are_split(path, bump):
    # KiCad turns the arcs over 180° to the other side with the file version we use
    first, second = draw_arcs(path)

    assert first[2] == second[0]
    assert first[2][0] == pytest.approx(0, abs=0.01)
    assert first[2][1] * bump > 0
    for arc in (first, second):
        assert arc_angle(*arc) < 175


def test_small_arcs_are_kept_in_one_piece():
    ((start, mid, end),) = draw_arcs("M -10 0 A 10 10 0 0 1 0 -10")

    assert start == pytest.approx((-2.54, 0), abs=1e-3)
    assert mid == pytest.approx((-2.54 / math.sqrt(2), 2.54 / math.sqrt(2)), abs=1e-3)
    assert end == pytest.approx((0, 2.54), abs=1e-3)


def make_symbol_data(origin, pins):
    shape = [f"P~show~0~{i}~{x}~{y}~0~id{i}~0" for i, (x, y) in enumerate(pins, 1)]
    return {"head": {"x": origin[0], "y": origin[1]}, "shape": shape + ["E~0~0~1~1"]}


@pytest.mark.parametrize(
    "origin, pins",
    [
        ((400, 300), [(380, 300), (420, 300)]),
        ((400, 300), [(365, 285), (365, 315)]),  # all the pins on one side (AP12N20-HV)
        ((0, 0), [(-20, 0), (20, 0)]),
        ((400, 300), []),
    ],
)
def test_easyeda_origin_is_used(origin, pins):
    assert get_symbol_origin(make_symbol_data(origin, pins)) == origin


@pytest.mark.parametrize(
    "pins, expected",
    [
        ([(-5, 0), (35, 0)], (15, 0)),  # C46550402
        ([(-20, 0), (20, 0)], (0, 0)),  # C3019067
        ([(-20, 0), (20, 0), (0, 13)], (0, 5)),  # the first pin stays on the grid
    ],
)
def test_origin_far_from_the_pins_is_replaced(pins, expected):
    origin = get_symbol_origin(make_symbol_data((400, 300), pins))

    assert origin == expected
    for step in (pins[0][0] - origin[0], pins[0][1] - origin[1]):
        steps = mil2mm(step) / 1.27
        assert steps == pytest.approx(round(steps), abs=1e-2)
