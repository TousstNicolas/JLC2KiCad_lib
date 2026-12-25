"""
Unit tests for the STEP reader (`JLC2KiCadLib.footprint.step_reader`).
"""

from math import sqrt

import pytest

from JLC2KiCadLib.footprint.step_reader import get_step_faces, get_step_points

UNIT = "#1 = ( LENGTH_UNIT ( ) NAMED_UNIT ( * ) SI_UNIT ( .MILLI., .METRE. ) ) ;"

# Plane of the curves : centered on (10, 20, 30), with the X axis along X
PLACEMENT = """
#40 = AXIS2_PLACEMENT_3D ( 'NONE', #41, #42, #43 ) ;
#41 = CARTESIAN_POINT ( 'NONE',  ( 10.0, 20.0, 30.0 ) ) ;
#42 = DIRECTION ( 'NONE',  ( 0.0, 0.0, 1.0 ) ) ;
#43 = DIRECTION ( 'NONE',  ( 1.0, 0.0, 0.0 ) ) ;
"""


def step(start, end, curve="", sense=".T.", unit=UNIT):
    """STEP model with a single edge, that follows the curve #30"""

    def point(coords):
        return "( " + ", ".join(str(coord) for coord in coords) + " )"

    return f"""ISO-10303-21;
{unit}
#10 = CARTESIAN_POINT ( 'NONE',  {point(start)} ) ;
#11 = CARTESIAN_POINT ( 'NONE',  {point(end)} ) ;
#20 = VERTEX_POINT ( 'NONE', #10 ) ;
#21 = VERTEX_POINT ( 'NONE', #11 ) ;
#25 = EDGE_CURVE ( 'NONE', #20, #21, #30, {sense} ) ;
{curve}
{PLACEMENT}
END-ISO-10303-21;
"""


def bounds(step_model):
    points = get_step_points(step_model)
    low = [min(coords) for coords in zip(*points)]
    high = [max(coords) for coords in zip(*points)]
    return low, high


def approx(*corners):
    # the arcs are made of small segments
    return tuple(pytest.approx(corner, abs=0.01) for corner in corners)


CIRCLE = "#30 = CIRCLE ( 'NONE', #40, 2.0 ) ;"


class TestEdges:
    def test_line(self):
        line = "#30 = LINE ( 'NONE', #41, #31 ) ;"
        model = step((0, -1.5, 2), (1e-1, 3, -4.0e0), line)
        assert get_step_points(model) == [(0, -1.5, 2), (0.1, 3, -4)]

    def test_points_that_are_not_on_the_model_are_ignored(self):
        # center of the arc, and position of the model
        assert (10, 20, 30) not in get_step_points(step((12, 20, 30), (12, 20, 30)))

    def test_full_circle(self):
        model = step((12, 20, 30), (12, 20, 30), CIRCLE)
        assert bounds(model) == approx((8, 18, 30), (12, 22, 30))

    def test_only_the_used_part_of_a_circle_is_read(self):
        model = step((12, 20, 30), (10, 22, 30), CIRCLE)
        assert bounds(model) == approx((10, 20, 30), (12, 22, 30))

    def test_edge_in_the_opposite_direction_of_the_circle(self):
        model = step((12, 20, 30), (10, 22, 30), CIRCLE, sense=".F.")
        assert bounds(model) == approx((8, 18, 30), (12, 22, 30))

    def test_ellipse(self):
        model = step((13, 20, 30), (13, 20, 30), "#30=ELLIPSE('',#40,3.,1.);")
        assert bounds(model) == approx((7, 19, 30), (13, 21, 30))

    def test_tilted_circle(self):
        # in the plane y = z
        model = step((12, 20, 30), (12, 20, 30), CIRCLE).replace(
            "( 0.0, 0.0, 1.0 )", "( 0.0, -1.0, 1.0 )"
        )
        height = 2 / sqrt(2)
        assert bounds(model) == approx(
            (8, 20 - height, 30 - height), (12, 20 + height, 30 + height)
        )

    @pytest.mark.parametrize("wrapper", ["SURFACE_CURVE", "SEAM_CURVE"])
    def test_curve_on_a_surface(self, wrapper):
        curve = f"#30 = {wrapper} ( '', #31, ( #98, #99 ), .PCURVE_S1. ) ;" + (
            CIRCLE.replace("#30", "#31")
        )
        model = step((12, 20, 30), (12, 20, 30), curve)
        assert bounds(model) == approx((8, 18, 30), (12, 22, 30))

    @pytest.mark.parametrize(
        "spline",
        [
            "#30 = B_SPLINE_CURVE_WITH_KNOTS ( 'NONE', 3, ( #41, #44 ),"
            " .UNSPECIFIED., .F., .F., ( 4, 4 ), ( 0.0, 1.0 ), .UNSPECIFIED. ) ;",
            "#30 = ( BOUNDED_CURVE ( ) B_SPLINE_CURVE ( 2, ( #41, #44 ),"
            " .UNSPECIFIED., .F., .F. ) B_SPLINE_CURVE_WITH_KNOTS ( ( 3, 3 ),"
            " ( 0.0, 1.0 ), .UNSPECIFIED. ) CURVE ( ) RATIONAL_B_SPLINE_CURVE"
            " ( ( 1.0, 0.7, 1.0 ) ) ) ;",
        ],
        ids=["spline", "rational spline"],
    )
    def test_spline(self, spline):
        spline += "\n#44 = CARTESIAN_POINT ( 'NONE',  ( 5.0, 25.0, 31.0 ) ) ;"
        model = step((0, 20, 30), (1, 20, 30), spline)
        assert bounds(model) == ([0, 20, 30], [10, 25, 31])


class TestFile:
    def test_entity_on_several_lines(self):
        circle = "#30 = CIRCLE ( 'NONE',\n  #40,\n 2.0 )\n ;"
        model = step((12, 20, 30), (12, 20, 30), circle)
        assert bounds(model) == approx((8, 18, 30), (12, 22, 30))

    def test_special_characters_in_the_names(self):
        circle = CIRCLE.replace("NONE", "a;b #12 (3.5")
        model = step((12, 20, 30), (12, 20, 30), circle)
        assert bounds(model) == approx((8, 18, 30), (12, 22, 30))

    @pytest.mark.parametrize("content", ["", "step", "ISO-10303-21;", UNIT])
    def test_no_geometry(self, content):
        assert get_step_points(content) == []

    def test_unit_that_is_not_supported(self):
        meter = UNIT.replace(".MILLI.", "$")
        assert get_step_points(step((0, 0, 0), (1, 1, 1), unit=meter)) == []

    def test_assembly_is_not_supported(self):
        assembly = "#90 = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION ( #91, #92 ) ;"
        assert get_step_points(step((0, 0, 0), (1, 1, 1), assembly)) == []

    @pytest.mark.parametrize("missing", ["#11 =", "#20 =", "#41 =", "#42 ="])
    def test_missing_entity(self, missing):
        model = step((12, 20, 30), (12, 20, 30), CIRCLE)
        assert get_step_points(model.replace(missing, "#999 =")) == []

    def test_wrong_direction(self):
        model = step((12, 20, 30), (12, 20, 30), CIRCLE)
        assert get_step_points(model.replace("( 0.0, 0.0, 1.0 )", "( 0, 0, 0 )")) == []


class TestFaces:
    # A face with a hole, whose edges are the one of `step`
    FACE = """
#50 = ADVANCED_FACE ( 'NONE', ( #51, #61 ), #99, .F. ) ;
#51 = FACE_OUTER_BOUND ( 'NONE', #52, .T. ) ;
#52 = EDGE_LOOP ( 'NONE', ( #53, #54 ) ) ;
#53 = ORIENTED_EDGE ( 'NONE', *, *, #25, .T. ) ;
#54 = ORIENTED_EDGE ( 'NONE', *, *, #55, .F. ) ;
#55 = EDGE_CURVE ( 'NONE', #21, #20, #98, .T. ) ;
#61 = FACE_BOUND ( 'NONE', #62, .T. ) ;
#62 = EDGE_LOOP ( 'NONE', ( #63 ) ) ;
#63 = ORIENTED_EDGE ( 'NONE', *, *, #65, .T. ) ;
#65 = EDGE_CURVE ( 'NONE', #66, #66, #98, .T. ) ;
#66 = VERTEX_POINT ( 'NONE', #41 ) ;
"""

    def test_points_of_the_face(self):
        a, b, hole = (0, 1, 2), (3, 4, 5), (10, 20, 30)
        model = step(a, b, self.FACE)
        assert get_step_faces(model) == [[a, b, b, a, hole, hole]]
        # an edge that is not used by a face is still a part of the model
        assert get_step_points(model) == [a, b, b, a, hole, hole]

    def test_several_faces(self):
        sphere = """
#70 = ADVANCED_FACE ( 'NONE', ( #71 ), #99, .F. ) ;
#71 = FACE_BOUND ( 'NONE', #72, .T. ) ;
#72 = VERTEX_LOOP ( 'NONE', #20 ) ;
#80 = ADVANCED_FACE ( 'NONE', ( #61 ), #99, .F. ) ;
"""
        # the first one does not have any edge
        faces = get_step_faces(step((0, 1, 2), (3, 4, 5), self.FACE + sphere))
        assert [len(face) for face in faces] == [6, 2]

    @pytest.mark.parametrize("missing", ["#51 =", "#54 =", "#55 =", "#66 ="])
    def test_missing_entity(self, missing):
        model = step((0, 1, 2), (3, 4, 5), self.FACE).replace(missing, "#999 =")
        assert get_step_faces(model) == []

    @pytest.mark.parametrize("content", ["", "step", UNIT])
    def test_no_geometry(self, content):
        assert get_step_faces(content) == []
