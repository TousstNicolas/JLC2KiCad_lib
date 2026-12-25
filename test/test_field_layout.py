"""
Unit tests for the placement of the symbol fields, see
JLC2KiCadLib/symbol/field_layout.py.

The fields used to be at fixed coordinates, on top of the symbol drawing and of
each other.
"""

import json
import re
from types import SimpleNamespace

import pytest

from JLC2KiCadLib.symbol import symbol as symbol_module
from JLC2KiCadLib.symbol.field_layout import (
    FIELD_CLEARANCE,
    FIELD_SIZE,
    Box,
    Pin,
    layout_fields,
    text_width,
)
from JLC2KiCadLib.symbol.symbol_handlers import handlers

HIDDEN_FIELDS = ["LCSC", "Footprint", "Datasheet"]

# Real shapes of the MMBT3904 (C20526), with a pin going up and another going down
NPN_SHAPES = [
    "P~show~0~3~10~-20~90~gge2~0^^10~-20^^M 10 -20 v 10~#880000^^0~13~-7~270~C~end"
    "~~~#0000FF^^0~9~-16~270~3~start~~~#0000FF^^0~10~-13^^0~M 7 -10 L 10 -7 L 13 -10",
    "P~show~0~1~-10~0~180~gge9~0^^-10~0^^M -10 0 h 10~#880000^^0~3~3~0~B~start"
    "~~~#0000FF^^0~-6~-1~0~1~end~~~#0000FF^^0~-3~0^^0~M 0 3 L 3 0 L 0 -3",
    "P~show~0~2~10~20~270~gge18~0^^10~20^^M 10 20 v -10~#880000^^0~13~7~270~E~start"
    "~~~#0000FF^^0~9~16~270~2~end~~~#0000FF^^0~10~13^^0~M 13 10 L 10 7 L 7 10",
    "PL~10 -10 0 -3~#880000~1~0~none~gge25~0",
    "PL~0 3 10 10~#880000~1~0~none~gge26~0",
    "PL~0 -9 0 9~#880000~1~0~none~gge27~0",
    "PG~10 10 7 5 4 9~#880000~1~0~#880000~gge28~0",
]


def make_symbol(graphics=(), pins=(), show_names=False, show_numbers=False):
    return SimpleNamespace(
        drawing="",
        graphics=list(graphics),
        pins=list(pins),
        pinNamesHide="" if show_names else "(pin_names hide)",
        pinNumbersHide="" if show_numbers else "(pin_numbers hide)",
    )


def make_pin(x, y, rotation, length=2.54):
    return Pin(x, y, rotation, length, "NAME", 1, "12", 1)


def field_box(position, text):
    width = text_width(text, FIELD_SIZE)
    x1 = position.x - (width if position.justify == "right" else width / 2)
    half_height = FIELD_SIZE / 2
    return Box(x1, position.y - half_height, x1 + width, position.y + half_height)


def gap(a, b):
    """Distance between two boxes, negative if they overlap"""
    return max(a.x1 - b.x2, b.x1 - a.x2, a.y1 - b.y2, b.y1 - a.y2)


def test_fields_are_centered_around_a_body_without_vertical_pins():
    body = Box(-5.08, -7.62, 5.08, 7.62)
    pins = [make_pin(-7.62, 0, 0), make_pin(7.62, 0, 180)]

    positions = layout_fields(make_symbol([body], pins), "U", "LM358", HIDDEN_FIELDS)

    assert positions["Reference"] == (0, pytest.approx(8.89), None)
    assert positions["Value"] == (0, pytest.approx(-8.89), None)


def test_visible_fields_are_moved_to_the_left_of_vertical_pins():
    body = Box(0, -2.54, 2.54, 2.54)
    pins = [make_pin(2.54, 5.08, 270), make_pin(2.54, -5.08, 90)]

    positions = layout_fields(make_symbol([body], pins), "U", "MMBT3904", HIDDEN_FIELDS)

    for name, text in (("Reference", "U100"), ("Value", "MMBT3904")):
        assert positions[name].justify == "right"
        box = field_box(positions[name], text)
        assert box.x2 <= 2.54 - FIELD_CLEARANCE
        assert gap(box, body) >= FIELD_CLEARANCE


def test_visible_pin_numbers_are_avoided():
    body = Box(-5.08, -2.54, 5.08, 2.54)
    pins = [make_pin(0, 5.08, 270)]

    hidden = layout_fields(make_symbol([body], pins), "U", "X", [])
    shown = layout_fields(make_symbol([body], pins, show_numbers=True), "U", "X", [])

    # the number of a vertical pin is drawn on its left
    assert shown["Reference"].x < hidden["Reference"].x


def test_vertical_pins_out_of_the_way_do_not_move_the_fields():
    body = Box(-12.7, -2.54, 12.7, 2.54)
    pins = [make_pin(-10.16, 5.08, 270), make_pin(10.16, 5.08, 270)]

    positions = layout_fields(make_symbol([body], pins), "U", "X", [])

    assert positions["Reference"].x == 0
    assert positions["Reference"].justify is None


def test_hidden_fields_are_stacked_in_a_centered_column_under_the_symbol():
    body = Box(0, -2.54, 5.08, 2.54)
    pins = [make_pin(2.54, -7.62, 90, 5.08)]
    names = HIDDEN_FIELDS + ["Resistance"]

    positions = layout_fields(make_symbol([body], pins), "R", "10k", names)

    column = [positions[name] for name in names]
    assert {(p.x, p.justify) for p in column} == {(2.54, None)}
    assert column[0].y + FIELD_SIZE / 2 <= -7.62 - FIELD_CLEARANCE
    for upper, lower in zip(column, column[1:]):
        assert upper.y - lower.y == pytest.approx(2.54)


def test_symbol_without_drawing():
    positions = layout_fields(make_symbol(), "U", "X", HIDDEN_FIELDS)

    rows = [positions[name].y for name in ["Reference", "Value", *HIDDEN_FIELDS]]
    assert rows == sorted(rows, reverse=True)
    assert len(set(rows)) == len(rows)


@pytest.mark.parametrize(
    "line, expected",
    [
        ("R~-10~-20~~~20~40~#880000~1~0~none~id~0", (-2.54, -5.08, 2.54, 5.08)),
        ("E~0~0~10~10~#880000~1~0~none~id~0", (-2.54, -2.54, 2.54, 2.54)),
        ("PL~0 0 10 20~#880000~1~0~none~id~0", (0, -5.08, 2.54, 0)),
        ("PG~0 0 10 0 10 20~#880000~1~0~none~id~0", (0, -5.08, 2.54, 0)),
        ("PT~M 0 0 L 10 0 L 10 20 Z~#880000~1~0~none~id~0", (0, -5.08, 2.54, 0)),
        ("AR~part~0~0~id~0~M 0 0 L 10 0 L 10 20 Z~#880000", (0, -5.08, 2.54, 0)),
        # half circle, bulging upwards
        ("A~M -10 0 A 10 10 0 0 1 10 0~~#880000~1~0~none~id~0", (-2.54, 0, 2.54, 2.54)),
        # over 180° KiCad may draw either part of the circle : both are kept
        (
            "A~M 0 -10 A 10 10 0 1 1 -10 0~~#880000~1~0~none~id~0",
            (-2.54, -2.54, 2.54, 2.54),
        ),
    ],
)
def test_handlers_record_the_extent_of_their_drawing(line, expected):
    kicad_symbol = make_symbol()
    model, *data = line.split("~")

    handlers[model](data=data, translation=(0, 0), kicad_symbol=kicad_symbol)

    assert kicad_symbol.graphics == [pytest.approx(expected, abs=0.01)]


def test_text_handler_records_an_extent():
    kicad_symbol = make_symbol()
    line = "T~L~0~0~0~#880000~~7pt~~~~comment~ON~1~start~id~0"
    model, *data = line.split("~")

    handlers[model](data=data, translation=(0, 0), kicad_symbol=kicad_symbol)

    (box,) = kicad_symbol.graphics
    assert box.y2 - box.y1 >= text_width("ON", 7 / 3.937)


def create_npn_symbol(monkeypatch, tmp_path, c_para):
    data = {
        "result": {
            "title": "MMBT3904",
            "packageDetail": {"dataStr": {"head": {"c_para": {"pre": "U?"}}}},
            "dataStr": {
                "head": {"x": 0, "y": 0, "c_para": c_para},
                "shape": NPN_SHAPES,
            },
        }
    }
    monkeypatch.setattr(
        symbol_module.requests,
        "get",
        lambda *args, **kwargs: SimpleNamespace(
            status_code=200, content=json.dumps(data).encode()
        ),
    )
    symbol_module.create_symbol(
        symbol_component_uuid=["uuid"],
        footprint_name="footprint:SOT-23",
        datasheet_link="https://example.com",
        library_name="lib",
        symbol_path="symbol",
        output_dir=str(tmp_path),
        component_id="C20526",
        skip_existing=False,
    )
    content = (tmp_path / "symbol" / "lib.kicad_sym").read_text()
    assert '(property "Reference" "Q" ' in content
    return {
        name: (float(x), float(y), effects)
        for name, x, y, effects in re.findall(
            r'\(property "([^"]+)" "[^"]*" \(id \d+\) \(at (\S+) (\S+) 0\)\n(.*)\n',
            content,
        )
    }


def test_create_symbol_writes_the_layout(monkeypatch, tmp_path):
    c_para = {"pre": "Q?", "Resistance": "10k"}
    fields = create_npn_symbol(monkeypatch, tmp_path, c_para)

    assert fields["Reference"][:2] == (1.27, 3.81)
    assert fields["Value"][:2] == (1.27, -3.81)
    for name in ("Reference", "Value"):
        assert "(justify right)" in fields[name][2]
        assert "hide" not in fields[name][2]

    for row, name in enumerate(["LCSC", "Footprint", "Datasheet", "Resistance"]):
        assert fields[name][:2] == (0, pytest.approx(-6.35 - 2.54 * row))
        assert "justify" not in fields[name][2]
        assert "hide" in fields[name][2]
