"""
Unit tests for automatic F.CrtYd (courtyard) generation.

These tests do not perform any network calls: they exercise the `Courtyard` class and
the individual footprint shape handlers directly, and `create_footprint` with the
EasyEDA data of real components.

See https://github.com/TousstNicolas/JLC2KiCad_lib/issues/76 for background: EasyEDA
does not provide courtyard data. The courtyard is the contour of the component body and
its pads, plus a clearance (https://klc.kicad.org/footprint/f5/f5.3/).
"""

import re
from math import cos, hypot, pi, radians, sin
from unittest.mock import patch

import pytest
from KicadModTree import Circle, Footprint

from JLC2KiCadLib.footprint.courtyard import Courtyard, get_clearance
from JLC2KiCadLib.footprint.footprint import FootprintInfo, create_footprint
from JLC2KiCadLib.footprint.footprint_handlers import (
    h_ARC,
    h_CIRCLE,
    h_HOLE,
    h_PAD,
    h_RECT,
    h_SOLIDREGION,
    h_SVGNODE,
    h_TEXT,
    h_TRACK,
    svg_arc_to_points,
)

F_CU, F_SILK, F_PASTE, F_FAB, BODY, PINS, MARKING = (
    "1",
    "3",
    "5",
    "12",
    "99",
    "100",
    "101",
)


def mm2mil(value: float) -> str:
    """Convert a mm value to a mil string, as found in raw EasyEDA data."""
    return str(value * 3.937)


def new_footprint_info() -> FootprintInfo:
    return FootprintInfo(footprint_name="test_footprint")


def rectangle(min_x, min_y, max_x, max_y):
    return [(min_x, min_y), (max_x, min_y), (max_x, max_y), (min_x, max_y)]


def circle(radius, center=(0, 0)):
    return [
        (center[0] + radius * cos(i * pi / 16), center[1] + radius * sin(i * pi / 16))
        for i in range(32)
    ]


def corners(nodes, slanted=False):
    """Check that the lines make a single closed outline, and return its corners"""
    assert nodes
    for before, node in zip([nodes[-1], *nodes[:-1]], nodes):
        assert tuple(before.end_pos) == tuple(node.start_pos)
        assert node.layer == "F.CrtYd"
        assert node.width == 0.05
        # horizontal or vertical
        assert slanted or (node.start_pos.x == node.end_pos.x) != (
            node.start_pos.y == node.end_pos.y
        )
    points = [(node.end_pos.x, node.end_pos.y) for node in nodes]
    assert len(set(points)) == len(points)
    for value in (v for point in points for v in point):
        assert value == round(value, 2)  # KLC grid
    return points


def bounds(nodes):
    points = corners(nodes)
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


class TestPads:
    """The real dimensions of the pads are used, whatever their shape is."""

    @pytest.mark.parametrize(
        "rotation, half_x, half_y", [(0, 2, 1), (90, 1, 2), (180, 2, 1), (-90, 1, 2)]
    )
    @pytest.mark.parametrize("is_round", [True, False])
    def test_right_angles(self, rotation, half_x, half_y, is_round):
        courtyard = Courtyard()
        courtyard.add_pad((0, 0), (4, 2), rotation, is_round)

        expected = (-half_x - 0.25, -half_y - 0.25, half_x + 0.25, half_y + 0.25)
        assert bounds(courtyard.draw()) == expected

    def test_rotated_rect_pad(self):
        courtyard = Courtyard()
        courtyard.add_pad((0, 0), (4, 2), 30)

        half_x = 2 * cos(radians(30)) + 1 * sin(radians(30)) + 0.25
        assert bounds(courtyard.draw())[2] == pytest.approx(half_x, abs=0.005)

    def test_rotated_oval_pad(self):
        courtyard = Courtyard()
        courtyard.add_pad((0, 0), (4, 2), 45, is_round=True)

        # 2mm segment, with 1mm radius ends
        half = 1 * cos(radians(45)) + 1 + 0.25
        assert bounds(courtyard.draw())[2] == pytest.approx(half, abs=0.005)

    def test_circular_pad_rotation_is_ignored(self):
        courtyard = Courtyard()
        courtyard.add_pad((0, 0), (2, 2), 45, is_round=True)
        assert bounds(courtyard.draw()) == (-1.25, -1.25, 1.25, 1.25)


class TestOutline:
    def test_follows_the_body_and_the_pads(self):
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(-1, -3, 1, 3), BODY)
        courtyard.add_pad((2, 0), (3, 1))

        assert set(corners(courtyard.draw())) == {
            (-1.25, -3.25),
            (1.25, -3.25),
            (1.25, -0.75),
            (3.75, -0.75),
            (3.75, 0.75),
            (1.25, 0.75),
            (1.25, 3.25),
            (-1.25, 3.25),
        }

    @pytest.mark.parametrize("pitch, count", [(1.27, 8), (2.5, 8), (3.2, 12)])
    def test_only_wide_gaps_between_pads_are_kept(self, pitch, count):
        """A gap is useless if no other component fits in it"""
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(-1, -5, 1, 5), BODY)
        courtyard.add_pad((2, -pitch / 2), (3, 0.6))
        courtyard.add_pad((2, pitch / 2), (3, 0.6))

        assert len(corners(courtyard.draw())) == count

    def test_small_steps_are_removed(self):
        """The pads of a resistor are slightly larger than its body"""
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(-1, -0.6, 1, 0.6), BODY)
        courtyard.add_pad((-1, 0), (1, 1.3))
        courtyard.add_pad((1, 0), (1, 1.3))

        assert len(corners(courtyard.draw())) == 4
        assert bounds(courtyard.draw()) == (-1.75, -0.9, 1.75, 0.9)

    def test_enclosed_area_is_filled(self):
        courtyard = Courtyard()
        for x, y, size in [
            (0, -5, (11, 1)),
            (0, 5, (11, 1)),
            (-5, 0, (1, 11)),
            (5, 0, (1, 11)),
        ]:
            courtyard.add_pad((x, y), size)

        assert len(corners(courtyard.draw())) == 4

    def test_separate_parts_are_in_the_same_courtyard(self):
        courtyard = Courtyard()
        courtyard.add_pad((0, 0), (1, 1))
        courtyard.add_pad((5, 5), (1, 1))

        assert len(corners(courtyard.draw())) == 4
        assert bounds(courtyard.draw()) == (-0.75, -0.75, 5.75, 5.75)

    def test_origin(self):
        courtyard = Courtyard()
        courtyard.add_pad((1016, 762), (2, 1))
        assert bounds(courtyard.draw((1015, 760))) == (-0.25, 1.25, 2.25, 2.75)

    def test_nothing_to_draw(self):
        assert Courtyard().draw() == []


class TestBody:
    def test_l_shaped_body(self):
        courtyard = Courtyard()
        points = [(0, 0), (10, 0), (10, 3), (3, 3), (3, 10), (0, 10)]
        courtyard.add_polygon(points, BODY)

        assert set(corners(courtyard.draw())) == {
            (-0.25, -0.25),
            (10.25, -0.25),
            (10.25, 3.25),
            (3.25, 3.25),
            (3.25, 10.25),
            (-0.25, 10.25),
        }

    def test_cut_corners_do_not_make_steps(self):
        courtyard = Courtyard()
        courtyard.add_polygon([(0, 0), (6, 0), (8, 2), (8, 8), (0, 8)], BODY)
        assert len(corners(courtyard.draw())) == 4

    def test_mostly_empty_slanted_body(self):
        """The outline follows the slanted edges, without cutting them"""
        courtyard = Courtyard()
        courtyard.add_polygon([(0, 0), (10, 0), (0, 10)], BODY)

        points = corners(courtyard.draw(), slanted=True)

        assert {(-0.25, -0.25), (10.25, -0.25), (-0.25, 10.25)} <= set(points)
        assert len(points) == 5
        assert 10.5 <= min(x + y for x, y in points if min(x, y) > 0) <= 11.1

    @pytest.mark.parametrize("turned", [False, True])
    def test_curves_do_not_make_steps(self, turned):
        """
        Body of the inductor C19632966 : a circle, with a pad at the end of two corners
        """
        courtyard = Courtyard()
        angles = [radians(a) for a in range(-45, 46, 9)]
        arc = [(7.5 * sin(a), -7.5 * cos(a)) for a in angles]
        body = [(-9.3, -1.5), *arc, (9.3, -1.5)]
        body += [(-x, -y) for x, y in body]
        pads = [((-8.4, 0), (3.4, 2.9)), ((8.4, 0), (3.4, 2.9))]
        if turned:
            body = [(-y, x) for x, y in body]
            pads = [((-y, x), (height, width)) for (x, y), (width, height) in pads]
        courtyard.add_polygon(body, BODY)
        for at, size in pads:
            courtyard.add_pad(at, size)

        points = corners(courtyard.draw(), slanted=True)

        assert len(points) == 8
        xs, ys = zip(*points)
        size = (10.35, 7.75) if not turned else (7.75, 10.35)
        assert (max(xs), max(ys)) == size and (min(xs), min(ys)) == (-size[0], -size[1])
        # the clearance is kept all around the body
        for (x1, y1), (x2, y2) in zip([points[-1], *points[:-1]], points):
            length = hypot(x2 - x1, y2 - y1)
            for x, y in body:
                distance = ((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) / length
                assert distance > 0.25 - 0.005

    def test_only_the_slanted_steps_are_replaced(self):
        """The tab of a SOT-89 has cut corners, but the step next to it is a real one"""
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(0, -2.3, 2.5, 2.3), BODY)
        tab = [(-0.5, -0.4), (-0.4, -0.6), (-0.2, -0.75), (0.1, -0.85), (2, -0.85)]
        courtyard.add_polygon(tab + [(2, 0), (2, 0.85), (-0.5, 0.85)], PINS)
        assert len(corners(courtyard.draw())) == 8

        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(0, -2.3, 2.5, 2.3), BODY)
        tab = [(-1.5, -0.2), (-1.3, -0.5), (-1.0, -0.8), (-0.6, -1), (2, -1), (3, -0.2)]
        courtyard.add_polygon(tab + [(3, 0.2), (2, 1), (-1.5, 1)], PINS)
        points = corners(courtyard.draw(), slanted=True)
        assert {(-0.25, -2.55), (-0.25, -1.25)} <= set(points)

    def test_nearly_vertical_edges_are_not_slanted(self):
        """The side of the card holder C266612 is 0.1mm larger at its bottom"""
        courtyard = Courtyard()
        side = [(10, 0), (10.1, 4), (10.4, 4.3), (10.8, 4.7), (11.2, 5.2), (11.2, 9)]
        slot = [(8, 9), (8, 5), (2, 5), (2, 9)]
        courtyard.add_polygon([(0, 0), *side, *slot, (0, 9)], BODY)

        points = corners(courtyard.draw(), slanted=True)

        # long vertical edge, up to where the side is really slanted
        assert sum(10.35 <= x <= 10.45 and y in (-0.25, 3.75) for x, y in points) == 2

    @pytest.mark.parametrize(
        "size, clearance", [(1.0, 0.15), (1.4, 0.15), (1.6, 0.25), (5, 0.25)]
    )
    def test_clearance_depends_on_the_body_size(self, size, clearance):
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(0, 0, size, 0.5), BODY)
        assert bounds(courtyard.draw())[0] == -clearance

    def test_round_body(self):
        courtyard = Courtyard()
        courtyard.add_polygon(circle(5, center=(1, 2)), BODY)
        courtyard.add_pad((-1.5, 2), (2, 2), is_round=True)
        courtyard.add_pad((3.5, 2), (2, 2), is_round=True)

        (node,) = courtyard.draw()
        assert isinstance(node, Circle)
        assert tuple(node.center_pos) == (1, 2)
        assert node.radius == 5.25
        assert node.layer == "F.CrtYd"
        assert node.width == 0.05

    def test_round_body_with_pads_outside(self):
        courtyard = Courtyard()
        courtyard.add_polygon(circle(3), BODY)
        courtyard.add_pad((0, 0), (10, 1))

        assert len(corners(courtyard.draw())) == 12
        assert bounds(courtyard.draw()) == (-5.25, -3.25, 5.25, 3.25)


class TestKindOfComponent:
    """Clearances of https://klc.kicad.org/footprint/f5/f5.3/, on real names"""

    @pytest.mark.parametrize(
        "name",
        [
            "CONN-SMD_4P-P1.00_SM04B-SRSS-TB-LF-SN",
            "HDR-TH_4P-P2.54-V-M",
            "USB-C_SMD-TYPE-C-31-M-12_1",
            "USB-3.1-SMD_U262-161N-4BVC11",
            "MICRO-USB-SMD_MICROXNJ_1",
            "TF-SMD_TF-01A",
            "RJ45-TH_HR911130A",
            "FPC-SMD_8P-P1.00_FPC1.0-8P-SJ",
            "HDMI-SMD_19P-P0.50-H-F",
            "AUDIO-SMD_PJ-320D-1",
            "DC-IN-TH_DC-005-5.5-2.0",
            "RF-SMD_FRF05002-JSS103M",
            "SMA-TH_BWSMA-KE-Z001",
            "ANT-SMD_UFL-R-SMT-1-10",
            "ANT-TH_KH-BNC75-3511",
            # crystals and oscillators
            "CRYSTAL-SMD_4P-L3.2-W2.5-BL",
            "OSC-TH_L10.0-W4.5-P5.00",
            # canned capacitors
            "CAP-SMD_BD6.3-L6.6-W6.6-FD",
            "CAP-TH_BD10.0-P5.00-D1.0-FD",
        ],
    )
    def test_connectors_crystals_and_canned_capacitors(self, name):
        assert get_clearance(name, "U?") == 50

    @pytest.mark.parametrize(
        "name",
        [
            "FBGA-484_L23.0-W23.0-R22-C22-P1.00-TL",
            "UFBGA-100_L7.0-W7.0-P0.50-TL_ST_STM32",
            "BGA-64_L9.0-W9.0",
            "WLCSP-12_L1.4-W1.6",
        ],
    )
    def test_bga(self, name):
        assert get_clearance(name, "U?") == 100

    @pytest.mark.parametrize(
        "name",
        [
            "SMA_L4.3-W2.6-LS5.2-RD",  # diode, not a coaxial connector
            "LFCSP-20_L4.0-W4.0",  # has leads
            "SOT-23-3_L2.9-W1.3-P1.90-LS2.4-BR",
            "CAP-SMD_L3.2-W1.6-RD-C7171",
            "CAP-TH_L18.0-W8.5-P15.00-D0.8",
            "IND-SMD_L7.0-W7.0_SMDRS70XX",
            "SW-TH_SS-12D10L5",
            "BUZ-TH_BD12.0-P7.60-D0.6-FD",
            "C0402",
            "",
        ],
    )
    def test_other_components(self, name):
        assert get_clearance(name, "U?") is None

    @pytest.mark.parametrize(
        "prefix, clearance",
        [("TXAL?", 50), ("X?", 50), ("CN?", 50), ("U?", None), ("", None)],
    )
    def test_prefix_is_used_when_the_name_is_unknown(self, prefix, clearance):
        assert get_clearance("FC-135R_L3.2-W1.5", prefix) == clearance

    def test_kind_has_priority_over_the_size(self):
        courtyard = Courtyard(clearance=100)
        courtyard.add_polygon(rectangle(0, 0, 1, 1), BODY)
        assert bounds(courtyard.draw()) == (-1, -1, 2, 2)


class TestTextPositions:
    def positions(self, courtyard, origin=(0, 0)):
        return courtyard.text_positions(courtyard.draw(origin), origin)

    def test_texts_are_out_of_the_courtyard(self):
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(8, 17, 14, 21), BODY)

        assert self.positions(courtyard, origin=(10, 20)) == [
            (1, -3.95),
            (1, -1),
            (1, 1.95),
        ]

    def test_round_component(self):
        courtyard = Courtyard()
        courtyard.add_polygon(circle(5), BODY)
        assert self.positions(courtyard) == [(0, -5.95), (0, 0), (0, 5.95)]

    @pytest.mark.parametrize("layer", [F_SILK, F_FAB])
    def test_texts_do_not_overlap_the_drawings(self, layer):
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(-1, -1, 1, 1), BODY)
        courtyard.add_line([(0, 0), (5, 3)], 0.2, layer)
        courtyard.add_circle((-2, -2), 0.1, layer)  # pin 1 marker

        # still centered on the component
        assert self.positions(courtyard) == [(0, -2.8), (0, 0), (0, 3.8)]

    def test_texts_do_not_overlap_other_texts(self):
        info = new_footprint_info()
        text = f"L~{mm2mil(0)}~{mm2mil(-3)}~0.8~0~0~3~~4.5~ON".split("~")
        h_TEXT(text, Footprint("test"), info)
        info.courtyard.add_polygon(rectangle(-1, -1, 1, 1), BODY)

        assert self.positions(info.courtyard)[0] == (0, -4.3)

    def test_empty_footprint(self):
        assert self.positions(Courtyard()) == [(0, -0.7), (0, 0), (0, 0.7)]


class TestLayers:
    @pytest.mark.parametrize("layer", [F_FAB, F_SILK, F_PASTE, MARKING, "15"])
    def test_drawings_are_ignored(self, layer):
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(-1, -1, 1, 1), BODY)
        courtyard.add_polygon(rectangle(-3, -3, 3, 3), layer)
        courtyard.add_circle((5, 5), 1, layer)
        courtyard.add_line([(-9, 0), (9, 0)], 0.1, layer)

        assert bounds(courtyard.draw()) == (-1.25, -1.25, 1.25, 1.25)

    @pytest.mark.parametrize("layer", [F_CU, PINS, None])
    def test_part_of_the_component(self, layer):
        courtyard = Courtyard()
        courtyard.add_polygon(rectangle(-1, -1, 1, 1), BODY)
        courtyard.add_polygon(rectangle(0, 0, 3, 1), layer)

        assert bounds(courtyard.draw()) == (-1.25, -1.25, 3.25, 1.25)

    def test_body_is_guessed_from_the_drawings(self):
        courtyard = Courtyard()
        courtyard.add_pad((0, 0), (1, 1))
        silkscreen = [(-3, -2), (3, -2), (3, 2), (-3, 2), (-3, -2)]
        courtyard.add_line(silkscreen, 0.2, F_SILK)
        courtyard.add_circle((-3.5, -2.5), 0.1, F_SILK)  # pin 1 marker
        assert bounds(courtyard.draw()) == (-3.35, -2.35, 3.35, 2.35)

        # more reliable than the silkscreen
        courtyard.add_polygon(rectangle(-2.5, -1.5, 2.5, 1.5), F_FAB)
        assert bounds(courtyard.draw()) == (-2.75, -1.75, 2.75, 1.75)


class TestHandlers:
    """Tests that the shape handlers give the right dimensions to the courtyard."""

    @pytest.fixture
    def info(self):
        return new_footprint_info()

    def pad(self, shape, size, layer="1", drill=0, points="", rotation="0", offset=""):
        return [
            shape,
            mm2mil(1),
            mm2mil(1),
            mm2mil(size[0]),
            mm2mil(size[1]),
            layer,
            "",
            "1",
            mm2mil(drill),
            points,
            rotation,
            "id",
            offset and mm2mil(offset),
            "",
            "Y",
        ]

    @pytest.mark.parametrize("shape", ["RECT", "OVAL"])
    @pytest.mark.parametrize("rotation", ["0", "90"])
    def test_h_pad(self, info, shape, rotation):
        h_PAD(self.pad(shape, (2, 1), rotation=rotation), Footprint("test"), info)

        half_x, half_y = (1, 0.5) if rotation == "0" else (0.5, 1)
        assert bounds(info.courtyard.draw()) == (
            1 - half_x - 0.25,
            1 - half_y - 0.25,
            1 + half_x + 0.25,
            1 + half_y + 0.25,
        )

    def test_h_pad_polygon(self, info):
        points = " ".join(mm2mil(v) for v in [0, 0, 3, 0, 3, 2, 0, 2])
        h_PAD(self.pad("POLYGON", (0, 0), points=points), Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == (-0.25, -0.25, 3.25, 2.25)

    @pytest.mark.parametrize(
        ("shape_type", "size", "drill", "offset"),
        [
            ("OVAL", (2, 1), 0.2, 0.1),
            ("OVAL", (1, 2), 0.2, 0.3),
            ("UNKNOWN", (2, 1), 0.2, 0.1),
        ],
    )
    def test_h_pad_handles_offset_and_unknown_shapes(
        self, info, shape_type, size, drill, offset, caplog
    ):
        with caplog.at_level("ERROR"):
            h_PAD(
                self.pad(shape_type, size, drill=drill, offset=offset),
                Footprint("test"),
                info,
            )

        assert info.courtyard.draw()
        if shape_type == "UNKNOWN":
            assert "no correspondance found" in caplog.text

    def test_h_hole(self, info):
        h_HOLE([mm2mil(0), mm2mil(0), mm2mil(1)], Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == (-1.25, -1.25, 1.25, 1.25)

    def test_h_track(self, info):
        points = " ".join(mm2mil(v) for v in [0, 0, 2, 0, 2, 1])
        h_TRACK([mm2mil(0.2), F_CU, "", points, "id"], Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == (-0.35, -0.35, 2.35, 1.35)

    def test_h_track_unknown_layer_falls_back_to_silkscreen(self, info, caplog):
        points = " ".join(mm2mil(v) for v in [0, 0, 1, 1])
        with caplog.at_level("ERROR"):
            h_TRACK(["1", "15", "", points, "id"], Footprint("test"), info)

        assert "layer correspondance not found" in caplog.text
        assert info.courtyard.draw() == []

    def test_h_rect(self, info):
        data = [mm2mil(v) for v in (0, 0, 3, 2)] + [F_CU, "", "", mm2mil(0.1)]
        h_RECT(data, Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == (-0.3, -0.3, 3.3, 2.3)

    def test_filled_rect_is_emitted(self, info):
        footprint = Footprint("test")
        data = [mm2mil(v) for v in (0, 0, 2, 1)] + [F_FAB, "", "", mm2mil(0)]
        h_RECT(data, footprint, info)

        assert any(
            item.__class__.__name__ == "RectFill"
            for item in footprint.getNormalChilds()
        )

    def test_h_circle(self, info):
        data = [mm2mil(1), mm2mil(1), mm2mil(0.5), mm2mil(0.2), F_CU]
        h_CIRCLE(data, Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == (0.15, 0.15, 1.85, 1.85)

    def test_unknown_circle_layer_falls_back(self, info, caplog):
        data = [mm2mil(0), mm2mil(0), mm2mil(1), mm2mil(0.1), "15"]
        with caplog.at_level("ERROR"):
            h_CIRCLE(data, Footprint("test"), info)
        assert "layer correspondance not found" in caplog.text

    @pytest.mark.parametrize("sweep, min_x", [(1, 0), (0, -4)])
    def test_h_arc_full_circle(self, info, sweep, min_x):
        radius = mm2mil(2)
        path = f"M 0 0 A {radius} {radius} 0 1 {sweep} 0 0"
        h_ARC(["0", F_CU, "", path, "", "id"], Footprint("test"), info)

        assert bounds(info.courtyard.draw()) == pytest.approx(
            (min_x - 0.25, -2.25, min_x + 4.25, 2.25)
        )

    @pytest.mark.parametrize(
        "sweep, expected",
        [(1, (-0.25, -2.25, 4.25, 0.25)), (0, (-0.25, -0.25, 4.25, 2.25))],
    )
    def test_h_arc_only_uses_the_drawn_part(self, info, sweep, expected):
        radius = mm2mil(2)
        path = f"M 0 0 A {radius} {radius} 0 0 {sweep} {mm2mil(4)} 0"
        h_ARC(["0", F_CU, "", path, "", "id"], Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == expected

    def test_h_arc_rejects_malformed_svg(self, info, caplog):
        with caplog.at_level("ERROR"):
            h_ARC(["1", "12", "", "not-an-arc", "", "id"], Footprint("test"), info)
        assert "failed to parse ARC" in caplog.text

    @pytest.mark.parametrize(
        "path",
        [
            "M {0} {0} L {4} {0} L {4} {2} L {0} {2} Z",
            # several points after the same command
            "M {0} {0} L {4} {0} {4} {2} {0} {2} Z",
            "M {0} {0} {4} {0} {4} {2} {0} {2} Z",
            "M{0},{0} L{4},{0},{4},{2} L{0},{2}Z",
        ],
    )
    def test_h_solidregion_body(self, info, path):
        footprint = Footprint("test")
        path = path.format(*(mm2mil(v) for v in range(5)))
        h_SOLIDREGION([BODY, "", path, "solid", "id"], footprint, info)

        assert bounds(info.courtyard.draw()) == (-0.25, -0.25, 4.25, 2.25)
        (polygon,) = footprint.getNormalChilds()
        assert len(list(polygon.nodes)) == 4

    def test_h_solidregion_board_cutout(self, info):
        path = f"M 0 0 L {mm2mil(4)} 0 L {mm2mil(4)} {mm2mil(2)} L 0 {mm2mil(2)} Z"
        h_SOLIDREGION([F_SILK, "", path, "npth", "id"], Footprint("test"), info)
        assert bounds(info.courtyard.draw()) == (-0.25, -0.25, 4.25, 2.25)

    @pytest.mark.parametrize(
        "args",
        [(0, 0, 1, 1, 0, 0, 1, 0, 0), (0, 0, 0, 1, 0, 0, 1, 1, 1)],
    )
    def test_svg_arc_degenerate_cases(self, args):
        points = svg_arc_to_points(*args)
        assert points == [] or points == [(1, 1)]

    def test_svg_node_invalid_json_is_ignored(self, info, caplog):
        with caplog.at_level("ERROR"):
            result = h_SVGNODE(["not-json"], Footprint("test"), info)
        assert result == ()
        assert "failed to parse json data" in caplog.text


# Shapes of real components, as sent by EasyEDA. The origin of the footprints is 4000,
# 3000.
SOT_23 = [  # C20526
    "CIRCLE~4005.748~3004.331~0.394~0.7874~12~gge1012~0~~",
    "SOLIDREGION~99~~M 3997.4409 3005.7087 L 3997.4409 2994.2913 L 4002.5591 2994.2913 "
    "L 4002.5591 3005.7087 Z ~solid~gge999~~~~0",
    "TRACK~0.6~3~~4002.8591 2993.9913 3997.1409 2993.9913 3997.1409 2998.0528~id~0",
    "PAD~RECT~4003.937~3003.74~3.937~2.5591~1~~1~0~~0~gge1002~0~~Y~0",
    "PAD~RECT~4003.937~2996.26~3.937~2.5591~1~~2~0~~0~gge1005~0~~Y~0",
    "PAD~RECT~3996.063~3000~3.937~2.5591~1~~3~0~~0~gge1008~0~~Y~0",
]
SLIDE_SWITCH = [  # C319012
    "CIRCLE~3974.5~3013.689~0.118~0.2362~101~gge34~0~~",
    "SOLIDREGION~99~~M 3974.5 2986.311 L 4025.5 2986.311 L 4025.5 3013.689 "
    "L 3974.5 3013.689 Z~solid~gge30~~~~0",
    "RECT~3975~2986.811~50~26.378~3~gge25~0~1~none~~~",
    "PAD~OVAL~3981.496~3000~7.874~11.811~11~~1~2.5591~~0~gge5~7.874~~Y~0",
    "PAD~OVAL~4000~3000~7.874~11.811~11~~2~2.5591~~0~gge10~7.874~~Y~0",
    "PAD~OVAL~4018.504~3000~7.874~11.811~11~~3~2.5591~~0~gge15~7.874~~Y~0",
]


class TestCreateFootprint:
    """
    End-to-end (but network-free) tests of the courtyard emitted by
    `create_footprint`, by mocking `get_footprint_info`.
    """

    @pytest.fixture
    def generate(self, tmp_path):
        def run(footprint_shape, name="test_footprint", prefix="U?"):
            with patch(
                "JLC2KiCadLib.footprint.footprint.get_footprint_info"
            ) as mock_get_info:
                mock_get_info.return_value = (
                    name,
                    "http://example.com/datasheet",
                    footprint_shape,
                    (4000, 3000),
                    prefix,
                )
                create_footprint(
                    footprint_component_uuid="fake-uuid",
                    component_id="C1234",
                    footprint_lib="footprint",
                    output_dir=str(tmp_path),
                    model_base_variable="",
                    model_dir="packages3d",
                    skip_existing=False,
                    models=[],
                )
            content = (tmp_path / "footprint" / f"{name}.kicad_mod").read_text()
            run.texts = re.findall(r"\(fp_text (\w+) .* \(at (\S+) (\S+)\)", content)
            return [line for line in content.splitlines() if "F.CrtYd" in line]

        return run

    def points(self, lines):
        number = r"(-?[\d.]+)"
        found = set()
        for line in lines:
            assert "(width 0.05)" in line
            match = re.search(
                rf"\(fp_line \(start {number} {number}\) \(end {number} {number}\)",
                line,
            )
            found.add((float(match[1]), float(match[2])))
        return found

    def test_space_around_a_single_pin_is_free(self, generate):
        assert self.points(generate(SOT_23)) == {
            # pin 3
            (-0.9, -0.58),
            (-1.75, -0.58),
            (-1.75, 0.58),
            (-0.9, 0.58),
            # body
            (-0.9, 1.7),
            (0.9, 1.7),
            (0.9, -1.7),
            (-0.9, -1.7),
            # pins 1 and 2
            (0.9, 1.52),
            (1.75, 1.52),
            (1.75, -1.52),
            (0.9, -1.52),
        }

    def test_body_larger_than_the_pads(self, generate):
        assert self.points(generate(SLIDE_SWITCH)) == {
            (-6.73, -3.73),
            (6.73, -3.73),
            (6.73, 3.73),
            (-6.73, 3.73),
        }

    def test_texts_do_not_overlap_the_component(self, generate):
        generate(SLIDE_SWITCH)
        assert [(kind, float(x), float(y)) for kind, x, y in generate.texts] == [
            ("reference", 0, -4.43),
            ("value", 0, 4.43),
            ("user", 0, 0),
        ]

    @pytest.mark.parametrize(
        "name, prefix, half_x, half_y",
        [
            ("CONN-TH_3P", "U?", 6.98, 3.98),
            ("unknown", "CN?", 6.98, 3.98),
            ("BGA-3", "U?", 7.48, 4.48),
        ],
    )
    def test_clearance_depends_on_the_kind(
        self, generate, name, prefix, half_x, half_y
    ):
        points = self.points(generate(SLIDE_SWITCH, name, prefix))
        assert points == {
            (-half_x, -half_y),
            (half_x, -half_y),
            (half_x, half_y),
            (-half_x, half_y),
        }

    def test_round_component(self, generate):
        body = (
            "SOLIDREGION~99~~M 3980.315 3000 A 19.685 19.685 0 1 1 4019.685 3000 "
            "A 19.685 19.685 0 1 1 3980.315 3000 Z ~solid~gge109~~~~0"
        )
        (line,) = generate([body])
        assert "(fp_circle (center 0" in line
        assert "(end 5.25 0" in line

    def test_no_courtyard_generated_when_no_relevant_shapes(self, generate, caplog):
        text = "TEXT~L~4000~3000~0.8~0~0~3~~4.5~test~~~id~~0~pinpart"
        with caplog.at_level("WARNING"):
            assert generate([text]) == []

        assert "skipping courtyard generation" in caplog.text
