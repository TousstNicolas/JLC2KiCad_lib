"""
Unit tests for the fill of the footprint polygons.

EasyEDA draws the component body and its pins as filled regions, imported on
Cmts.User. They must not be filled there, as they would hide the pads, silkscreen and
texts under them.
"""

import re

import pytest
from KicadModTree import Footprint, Pad, Polygon

from JLC2KiCadLib.footprint.footprint import FootprintFileHandler, FootprintInfo
from JLC2KiCadLib.footprint.footprint_handlers import h_SOLIDREGION, mil2mm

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
def test_polygons_on_other_layers_are_untouched(easyeda_layer, region_type):
    content = solid_region(easyeda_layer, region_type)

    assert content.count("(fp_poly") == 1
    assert "fill" not in content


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
