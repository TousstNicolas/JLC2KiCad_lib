"""
Unit tests for the arcs of the footprints (`h_ARC`).
"""

from math import cos, radians, sin
from types import SimpleNamespace

import pytest
from KicadModTree import Footprint

from JLC2KiCadLib.footprint.courtyard import Courtyard
from JLC2KiCadLib.footprint.footprint_handlers import h_ARC

F_SILK = "3"


def mm2mil(value):
    return value * 3.937


def draw(start, radius, large_arc, sweep, end, radius_y=None):
    """Return what is drawn for an arc, whose dimensions are in mm"""
    (x1, y1), (x2, y2) = (map(mm2mil, point) for point in (start, end))
    radii = f"{mm2mil(radius)} {mm2mil(radius if radius_y is None else radius_y)}"
    path = f"M {x1:.6f} {y1:.6f} A {radii} 0 {large_arc} {sweep} {x2:.6f} {y2:.6f}"

    footprint = Footprint("test")
    info = SimpleNamespace(courtyard=Courtyard())
    h_ARC([str(mm2mil(0.2)), F_SILK, "", path, "", "id"], footprint, info)
    (node,) = footprint.getNormalChilds()
    return node


def get_points(arc):
    """
    Return the start, the middle and the end of an arc. In the footprints, whose Y axis
    goes down, the angles are in the direction of the clock.
    """
    x, y = arc.start_pos.x - arc.center_pos.x, arc.start_pos.y - arc.center_pos.y
    return [
        (
            arc.center_pos.x + x * cos(angle) - y * sin(angle),
            arc.center_pos.y + x * sin(angle) + y * cos(angle),
        )
        for angle in (0, radians(arc.angle) / 2, radians(arc.angle))
    ]


def approx(*points):
    return [pytest.approx(point, abs=1e-4) for point in points]


class TestArcs:
    # From (0, 0) to (4, 0), with a radius of 2.5 : the center is at 1.5 mm of the
    # middle of the ends. The top is at 1 mm for the small arc, 4 mm for the large one.
    @pytest.mark.parametrize(
        "large_arc, sweep, top",
        [(0, 1, (2, -1)), (0, 0, (2, 1)), (1, 1, (2, -4)), (1, 0, (2, 4))],
    )
    def test_part_of_the_circle_that_is_drawn(self, large_arc, sweep, top):
        arc = draw((0, 0), 2.5, large_arc, sweep, (4, 0))
        assert get_points(arc) == approx((0, 0), top, (4, 0))

    # The notch of an IC. The radius can be a bit too small, because it is rounded
    @pytest.mark.parametrize("radius", [2, 1.9999, 2.0000001])
    @pytest.mark.parametrize("large_arc", [0, 1])
    @pytest.mark.parametrize("sweep, top", [(1, (2, -2)), (0, (2, 2))])
    def test_half_circle(self, radius, large_arc, sweep, top):
        arc = draw((0, 0), radius, large_arc, sweep, (4, 0))
        points = get_points(arc)
        assert [points[0], points[2]] == approx((0, 0), (4, 0))
        assert points[1] == pytest.approx(top, abs=0.01)

    @pytest.mark.parametrize("sweep, top", [(1, (-2, 2)), (0, (2, 2))])
    def test_vertical_half_circle(self, sweep, top):
        # with other directions, as the angles have a limit at 180 degrees
        arc = draw((0, 4), 2, 0, sweep, (0, 0))
        assert get_points(arc) == approx((0, 4), top, (0, 0))

    @pytest.mark.parametrize("sweep, side", [(0, -1), (1, 1)])
    def test_dot_of_the_first_pin(self, sweep, side):
        # EasyEDA draws the circles as arcs, whose ends are not exactly the same. Here
        # they are on the left of the circle, one is just above the other.
        gap = 0.0025
        arc = draw((0, 0), 0.2, 1, sweep, (0, side * gap))
        center = (arc.center_pos.x, arc.center_pos.y)
        assert abs(arc.angle) == pytest.approx(359.3, abs=0.1)
        assert center == pytest.approx((0.2, 0), abs=0.002)
        assert get_points(arc)[1] == pytest.approx((0.4, 0), abs=0.003)

    def test_outline_of_a_to_92(self):
        # C41464 : the arc is around the component, and its ends are at the flat side
        arc = draw((1.9812, 1.5011), 2.484, 1, 0, (-1.9812, 1.5011))
        start, top, end = get_points(arc)
        assert top == pytest.approx((0, -2.48), abs=0.01)
        assert abs(arc.angle) == pytest.approx(254.2, abs=0.1)

    def test_width_and_layer(self):
        arc = draw((0, 0), 2, 0, 1, (4, 0))
        assert arc.width == pytest.approx(0.2)
        assert arc.layer == "F.SilkS"

    def test_ellipse_is_drawn_as_a_circle(self):
        arc = draw((0, 0), 1, 0, 1, (4, 0), radius_y=4)
        assert get_points(arc)[1] == pytest.approx((2, -2), abs=0.01)

    def test_no_radius(self):
        line = draw((0, 0), 0, 0, 1, (4, 1))
        assert line.__class__.__name__ == "Line"
        assert (line.start_pos.x, line.start_pos.y) == (0, 0)
        assert (line.end_pos.x, line.end_pos.y) == pytest.approx((4, 1))
