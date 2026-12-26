"""
Unit tests for the fill and the line of the footprint polygons.

EasyEDA draws the component body and its pins as filled regions, imported on
Cmts.User. They must not be filled there, as they would hide the pads, silkscreen and
texts under them.

The filled regions of EasyEDA have no line. The ones on the copper, paste and mask
layers must not get one, as it would make them larger.

The points of the polygon pads are already turned in EasyEDA, but KiCad turns them again.
"""

import re
from math import cos, radians, sin

import pytest
from KicadModTree import Footprint, Pad, Polygon

from JLC2KiCadLib.footprint.footprint import FootprintFileHandler, FootprintInfo
from JLC2KiCadLib.footprint.footprint_handlers import (
    h_PAD,
    h_RECT,
    h_SOLIDREGION,
    mil2mm,
)

SQUARE = [(0, 0), (1, 0), (1, 1), (0, 1)]


def serialize(kicad_mod):
    # long polygons are split on several lines
    return re.sub(r"\s+", " ", FootprintFileHandler(kicad_mod).serialize())


def solid_region(layer, region_type="solid"):
    """Serialize a footprint with a region of the given EasyEDA layer"""
    kicad_mod = Footprint("test")
    data = [layer, "", "M 0 0 L 10 0 L 10 10 L 0 10 Z", region_type, "gge1"]
    h_SOLIDREGION(data, kicad_mod, FootprintInfo())
    return serialize(kicad_mod)


@pytest.mark.parametrize("easyeda_layer", ["99", "100", "101"])
def test_component_shape_is_not_filled(easyeda_layer):
    content = solid_region(easyeda_layer)

    assert content.count("(fp_poly") == 1
    assert "(layer Cmts.User) (width 0.15) (fill none))" in content


@pytest.mark.parametrize(
    "easyeda_layer, region_type",
    [("1", "solid"), ("3", "solid"), ("5", "solid"), ("7", "solid"), ("1", "npth")],
)
def test_polygons_on_other_layers_are_filled(easyeda_layer, region_type):
    content = solid_region(easyeda_layer, region_type)

    assert content.count("(fp_poly") == 1
    assert "fill" not in content


@pytest.mark.parametrize(
    "easyeda_layer, layer",
    [
        ("1", "F.Cu"),
        ("2", "B.Cu"),
        ("5", "F.Paste"),
        ("6", "B.Paste"),
        ("7", "F.Mask"),
        ("8", "B.Mask"),
    ],
)
def test_regions_have_no_line_on_the_exact_layers(easyeda_layer, layer):
    assert f"(layer {layer}) (width 0))" in solid_region(easyeda_layer)


@pytest.mark.parametrize(
    "easyeda_layer, region_type, end",
    [
        ("3", "solid", "(layer F.SilkS) (width 0.12))"),
        ("12", "solid", "(layer F.Fab) (width 0.1))"),
        ("1", "npth", "(layer Edge.Cuts) (width 0.15))"),
    ],
)
def test_regions_keep_their_line_on_the_other_layers(easyeda_layer, region_type, end):
    assert end in solid_region(easyeda_layer, region_type)


def rectangle(layer, width):
    """Serialize a footprint with a rectangle of 2 x 1 mm on the given EasyEDA layer"""
    kicad_mod = Footprint("test")
    data = ["0", "0", "7.874", "3.937", layer, "gge1", "0", width]
    h_RECT(data, kicad_mod, FootprintInfo())
    return serialize(kicad_mod)


def test_filled_rectangle_has_its_exact_size_on_the_paste_layer():
    content = rectangle("5", "0")

    assert content.count("(fp_poly") == 1
    assert "(xy 0 0) (xy 2 0) (xy 2 1) (xy 0 1)" in content
    assert "(layer F.Paste) (width 0))" in content
    assert "fp_line" not in content


@pytest.mark.parametrize("layer, width", [("3", "0"), ("5", "0.3937")])
def test_other_rectangles_are_drawn_with_lines(layer, width):
    content = rectangle(layer, width)

    assert "fp_line" in content
    assert "fp_poly" not in content


def test_polygon_with_many_points_is_not_filled():
    points = [(mil2mm(x), mil2mm(x * x)) for x in range(10)]
    kicad_mod = Footprint("test")
    kicad_mod.append(Polygon(nodes=points, layer="Cmts.User"))

    content = serialize(kicad_mod)

    assert content.count("(xy ") == len(points)
    assert content.count("(fill none)") == 1


def test_custom_pad_is_untouched():
    kicad_mod = Footprint("test")
    kicad_mod.append(
        Pad(
            number=1,
            type=Pad.TYPE_SMT,
            shape=Pad.SHAPE_CUSTOM,
            at=(0, 0),
            size=(1, 1),
            layers=Pad.LAYERS_SMT,
            primitives=[Polygon(nodes=SQUARE)],
        )
    )

    content = serialize(kicad_mod)

    assert "(gr_poly" in content
    assert "fill" not in content

@pytest.mark.parametrize("rotation", [0, 45, 90, 180, 270])
def test_polygon_pad_is_turned_only_once(rotation):
    """The copper drawn by KiCad must be at the points given by EasyEDA"""
    points = [(4020, 2996), (4040, 2998), (4040, 3002), (4020, 3004)]
    nodes = " ".join(f"{x} {y}" for x, y in points)
    kicad_mod = Footprint("test")
    data = ["POLYGON", "4024", "3000", "8", "20", "1", "", "2", "0", nodes]
    h_PAD([*data, str(rotation), "gge1", "0"], kicad_mod, FootprintInfo())

    (pad,) = kicad_mod.getNormalChilds()
    assert pad.rotation == rotation
    # KiCad turns the points counterclockwise, with the Y axis downwards
    cos_rot, sin_rot = cos(radians(rotation)), sin(radians(rotation))
    (polygon,) = pad.primitives
    copper = [
        (
            pad.at.x + node.x * cos_rot + node.y * sin_rot,
            pad.at.y - node.x * sin_rot + node.y * cos_rot,
        )
        for node in polygon.nodes
    ]
    for drawn, point in zip(copper, points, strict=True):
        assert drawn == pytest.approx([mil2mm(v) for v in point], abs=1e-5)
