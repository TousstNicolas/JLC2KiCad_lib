"""
Placement of the symbol fields (Reference, Value, LCSC, Footprint, Datasheet...)

The fields are placed from the actual extent of the symbol, so that they never
overlap its drawing:
 - Reference is above the body and Value is below it. They are centered, unless
   a vertical pin is in the way, in which case they are moved to its left.
 - hidden fields are centered in a column under everything else.

All the coordinates are in mm, with the Y axis pointing up as in KiCad symbols.
"""

import math
from collections import namedtuple

FIELD_SIZE = 1.27  # font size of the fields
FIELD_GRID = 1.27
FIELD_CLEARANCE = 0.5  # minimal gap between a field and the drawing
HIDDEN_FIELD_PITCH = 2.54
PIN_NAME_OFFSET = 0.508  # KiCad default gap between a pin and its name

# Room kept for the reference, as "U" becomes "U100" once annotated
MIN_REFERENCE_LENGTH = 4

Box = namedtuple("Box", ["x1", "y1", "x2", "y2"])
Pin = namedtuple(
    "Pin",
    ["x", "y", "rotation", "length", "name", "name_size", "number", "number_size"],
)
FieldPosition = namedtuple("FieldPosition", ["x", "y", "justify"])

PIN_DIRECTIONS = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}


def bounding_box(points):
    """Return the Box containing all the (x, y) points"""
    xs, ys = zip(*points)
    return Box(min(xs), min(ys), max(xs), max(ys))


def text_width(text, size):
    """Upper estimate of the width of a text drawn with the KiCad font"""
    return len(text) * size


def _merge(boxes):
    return bounding_box(
        [(box.x1, box.y1) for box in boxes] + [(box.x2, box.y2) for box in boxes]
    )


def _snap(value, rounding=round):
    # value is first rounded to get rid of the noise from the mil to mm conversion
    return rounding(round(value / FIELD_GRID, 3)) * FIELD_GRID


def _pin_box(pin, show_name, show_number):
    """Return the Box of a pin, including its name and number if they are visible"""
    dx, dy = PIN_DIRECTIONS.get(pin.rotation, (0, 0))

    length = pin.length
    if show_name:
        length += PIN_NAME_OFFSET + text_width(pin.name, pin.name_size)
    points = [(pin.x, pin.y), (pin.x + dx * length, pin.y + dy * length)]

    if show_number:
        # the number is centered along the pin, above it (on its left if vertical)
        middle = pin.length / 2
        half_width = text_width(pin.number, pin.number_size) / 2
        height = 1.5 * pin.number_size
        for along in (middle - half_width, middle + half_width):
            points.append(
                (
                    pin.x + dx * along - abs(dy) * height,
                    pin.y + dy * along + abs(dx) * height,
                )
            )

    return bounding_box(points)


def _place_outside(width, edge, side, center_x, vertical_pins):
    """
    Place a field of the given width next to the edge of the body,
    above it if side is 1 and below it if side is -1
    """
    y = _snap(
        edge + side * (FIELD_CLEARANCE + FIELD_SIZE / 2),
        math.ceil if side > 0 else math.floor,
    )

    reach_y = FIELD_SIZE / 2 + FIELD_CLEARANCE
    pins_in_row = [
        pin for pin in vertical_pins if pin.y1 < y + reach_y and pin.y2 > y - reach_y
    ]

    reach_x = width / 2 + FIELD_CLEARANCE
    if any(
        pin.x1 < center_x + reach_x and pin.x2 > center_x - reach_x
        for pin in pins_in_row
    ):
        left_pin_x = min(pin.x1 for pin in pins_in_row)
        # right justified, so that the gap does not depend on the text width
        return FieldPosition(
            _snap(left_pin_x - FIELD_CLEARANCE, math.floor), y, "right"
        )

    return FieldPosition(center_x, y, None)


def layout_fields(kicad_symbol, reference, value, hidden_fields):
    """
    Return a dict with the FieldPosition of "Reference", "Value" and each of the
    hidden_fields names, the latter being placed from top to bottom.
    """
    show_names = not kicad_symbol.pinNamesHide
    show_numbers = not kicad_symbol.pinNumbersHide

    body_boxes = list(kicad_symbol.graphics)
    vertical_pins = []
    for pin in kicad_symbol.pins:
        box = _pin_box(pin, show_names, show_numbers)
        if pin.rotation in (90, 270):
            vertical_pins.append(box)
        else:
            body_boxes.append(box)

    body = _merge(body_boxes or vertical_pins or [Box(0, 0, 0, 0)])
    symbol = _merge([body] + vertical_pins)
    center_x = _snap((symbol.x1 + symbol.x2) / 2)

    positions = {
        "Reference": _place_outside(
            width=text_width(reference.ljust(MIN_REFERENCE_LENGTH), FIELD_SIZE),
            edge=body.y2,
            side=1,
            center_x=center_x,
            vertical_pins=vertical_pins,
        ),
        "Value": _place_outside(
            width=text_width(value, FIELD_SIZE),
            edge=body.y1,
            side=-1,
            center_x=center_x,
            vertical_pins=vertical_pins,
        ),
    }

    bottom = min(symbol.y1, positions["Value"].y - FIELD_SIZE / 2)
    first_row = _snap(bottom - FIELD_CLEARANCE - FIELD_SIZE / 2, math.floor)
    for row, name in enumerate(hidden_fields):
        positions[name] = FieldPosition(
            center_x, first_row - row * HIDDEN_FIELD_PITCH, None
        )

    return positions


def format_at(position):
    """Return the content of the KiCad "at" token of a field"""
    # adding 0.0 turns -0.0 into 0.0
    return f"{round(position.x, 3) + 0.0:g} {round(position.y, 3) + 0.0:g} 0"


def format_justify(position):
    """Return the KiCad "justify" token of a field, empty if it is centered"""
    return f" (justify {position.justify})" if position.justify else ""
