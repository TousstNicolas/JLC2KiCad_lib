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


def spline(points, degree, multiplicities, knots, weights=None):
    """Spline #30, with the control points #70, #71..."""

    def numbers(values):
        return "( " + ", ".join(str(value) for value in values) + " )"

    points = {f"#{70 + i}": point for i, point in enumerate(points)}
    knots = f"{numbers(multiplicities)}, {numbers(knots)}, .UNSPECIFIED."
    curve = f"{degree}, {numbers(points)}, .UNSPECIFIED., .F., .F."
    if weights:
        curve = (
            f"( BOUNDED_CURVE ( ) B_SPLINE_CURVE ( {curve} )"
            f" B_SPLINE_CURVE_WITH_KNOTS ( {knots} ) CURVE ( )"
            " GEOMETRIC_REPRESENTATION_ITEM ( )"
            f" RATIONAL_B_SPLINE_CURVE ( {numbers(weights)} )"
            " REPRESENTATION_ITEM ( '' ) )"
        )
    else:
        curve = f"B_SPLINE_CURVE_WITH_KNOTS ( 'NONE', {curve}, {knots} )"
    return "\n".join(
        [f"#30 = {curve} ;"]
        + [
            f"{reference} = CARTESIAN_POINT ( 'NONE', {numbers(point)} ) ;"
            for reference, point in points.items()
        ]
    )


class TestSplines:
    # The curve is a cubic, y = 4 * 3 * t * (1 - t) : its top is at y = 3
    CUBIC = ((0, 0, 1), (0, 4, 1), (6, 4, 1), (6, 0, 1))

    def test_control_points_that_are_not_on_the_curve(self):
        model = step((0, 0, 1), (6, 0, 1), spline(self.CUBIC, 3, (4, 4), (0, 1)))
        assert bounds(model) == approx((0, 0, 1), (6, 3, 1))

    def test_position_of_the_knots(self):
        # only the differences between the knots have an effect on the shape
        curve = spline(self.CUBIC, 3, (4, 4), ("-2.5E-1", "1.25E0"))
        assert bounds(step((0, 0, 1), (6, 0, 1), curve)) == approx((0, 0, 1), (6, 3, 1))

    def test_several_parts(self):
        # Two parabolas, that are the two sides of the middle point
        points = ((0, 0, 0), (1, 2, 0), (2, 0, 0), (3, -2, 0), (4, 0, 0))
        curve = spline(points, 2, (3, 2, 3), (0, 1, 2))
        assert bounds(step((0, 0, 0), (4, 0, 0), curve)) == approx(
            (0, -1, 0), (4, 1, 0)
        )

    def test_parts_that_share_control_points(self):
        # The curve goes through the middle of the two points of the center, y = 2
        points = ((0, 0, 0), (1, 2, 0), (3, 2, 0), (4, 0, 0))
        curve = spline(points, 2, (3, 1, 3), (0, 1, 2))
        assert bounds(step((0, 0, 0), (4, 0, 0), curve)) == approx((0, 0, 0), (4, 2, 0))

    def test_polyline(self):
        points = ((0, 0, 0), (1, 5, 0), (2, -3, 1))
        curve = spline(points, 1, (2, 1, 2), (0, 1, 2))
        assert bounds(step((0, 0, 0), (2, -3, 1), curve)) == ([0, -3, 0], [2, 5, 1])

    def test_quarter_of_circle(self):
        points = ((2, 0, 0), (2, 2, 0), (0, 2, 0))
        curve = spline(points, 2, (3, 3), (0, 1), weights=(1, sqrt(2) / 2, 1))
        model = step((2, 0, 0), (0, 2, 0), curve)
        radii = [sqrt(x**2 + y**2) for x, y, _ in get_step_points(model)]
        assert radii == pytest.approx([2] * len(radii))

    def test_half_circle(self):
        # e.g. the round side of a TO-92 : its control points are twice too far
        points = ((-2, 0, 0), (-2, -4, 0), (2, -4, 0), (2, 0, 0))
        curve = spline(points, 3, (4, 4), (0, 1), weights=(1, 1 / 3, 1 / 3, 1))
        model = step((-2, 0, 0), (2, 0, 0), curve)
        assert bounds(model) == approx((-2, -2, 0), (2, 0, 0))

    @pytest.mark.parametrize(
        "definition",
        [
            {"multiplicities": (3, 3)},
            {"multiplicities": (4,)},
            {"knots": (1, 0)},
            {"weights": (1, 1, 1)},
            {"weights": (1, 0, 0, 1)},
        ],
        ids=str,
    )
    def test_invalid_definition(self, definition):
        # the curve is always between its control points
        definition = {"multiplicities": (4, 4), "knots": (0, 1), **definition}
        model = step((0, 0, 1), (6, 0, 1), spline(self.CUBIC, 3, **definition))
        assert bounds(model) == ([0, 0, 1], [6, 4, 1])

    def test_no_knots(self):
        curve = spline(self.CUBIC, 3, (), ())
        assert bounds(step((0, 0, 1), (6, 0, 1), curve)) == ([0, 0, 1], [6, 4, 1])

    def test_missing_control_point(self):
        model = step((0, 0, 1), (6, 0, 1), spline(self.CUBIC, 3, (4, 4), (0, 1)))
        assert get_step_points(model.replace("#72 =", "#999 =")) == []


class TestSpheres:
    # The part of a sphere that is above the circle of `step`
    DOME = """
#50 = ADVANCED_FACE ( 'NONE', ( #51 ), #45, .T. ) ;
#51 = FACE_OUTER_BOUND ( 'NONE', #52, .T. ) ;
#52 = EDGE_LOOP ( 'NONE', ( #53 ) ) ;
#53 = ORIENTED_EDGE ( 'NONE', *, *, #25, .T. ) ;
#46 = AXIS2_PLACEMENT_3D ( 'NONE', #47, #42, #43 ) ;
"""

    def dome(self, z=30.0, radius=2.0, curve=CIRCLE, sense=".T."):
        """The center of the circle is at z = 30"""
        sphere = f"""
#45 = SPHERICAL_SURFACE ( 'NONE', #46, {radius} ) ;
#47 = CARTESIAN_POINT ( 'NONE',  ( 10.0, 20.0, {z} ) ) ;
"""
        edge = (12, 20, 30)
        return step(edge, edge, curve + self.DOME + sphere, sense)

    def test_half_sphere(self):
        assert bounds(self.dome()) == approx((8, 18, 30), (12, 22, 32))

    @pytest.mark.parametrize(
        "reversed_entity",
        [
            "#50 = ADVANCED_FACE ( 'NONE', ( #51 ), #45, .F. )",
            "#51 = FACE_OUTER_BOUND ( 'NONE', #52, .F. )",
            "#53 = ORIENTED_EDGE ( 'NONE', *, *, #25, .F. )",
        ],
    )
    def test_other_side_of_the_circle(self, reversed_entity):
        entity = reversed_entity.replace(".F.", ".T.")
        model = self.dome().replace(entity, reversed_entity)
        assert bounds(model) == approx((8, 18, 28), (12, 22, 30))

    def test_edge_in_the_opposite_direction_of_the_circle(self):
        assert bounds(self.dome(sense=".F.")) == approx((8, 18, 28), (12, 22, 30))

    def test_two_reversed_entities(self):
        model = self.dome(sense=".F.").replace("#45, .T.", "#45, .F.")
        assert bounds(model) == approx((8, 18, 30), (12, 22, 32))

    def test_less_than_a_half_sphere(self):
        # the sphere is wider than the circle, but not above it
        model = self.dome(z=29.0, radius=sqrt(5))
        assert bounds(model) == approx((8, 18, 30), (12, 22, 29 + sqrt(5)))

    def test_more_than_a_half_sphere(self):
        r = sqrt(5)
        model = self.dome(z=31.0, radius=r)
        assert bounds(model) == approx((10 - r, 20 - r, 30), (10 + r, 20 + r, 31 + r))

    def test_sphere_that_is_cut_on_two_sides(self):
        # the part below the circle z = 31 is also removed, with a radius of sqrt(3)
        second_circle = """
#61 = FACE_BOUND ( 'NONE', #62, .T. ) ;
#62 = EDGE_LOOP ( 'NONE', ( #63 ) ) ;
#63 = ORIENTED_EDGE ( 'NONE', *, *, #65, .F. ) ;
#65 = EDGE_CURVE ( 'NONE', #66, #66, #67, .T. ) ;
#66 = VERTEX_POINT ( 'NONE', #68 ) ;
#67 = CIRCLE ( 'NONE', #69, 1.7320508 ) ;
#68 = CARTESIAN_POINT ( 'NONE',  ( 11.7320508, 20.0, 31.0 ) ) ;
#69 = AXIS2_PLACEMENT_3D ( 'NONE', #70, #42, #43 ) ;
#70 = CARTESIAN_POINT ( 'NONE',  ( 10.0, 20.0, 31.0 ) ) ;
"""
        model = self.dome().replace("( #51 )", "( #51, #61 )") + second_circle
        assert bounds(model) == approx((8, 18, 30), (12, 22, 31))

    def test_whole_sphere(self):
        # its loop is a single point
        model = self.dome().replace("EDGE_LOOP", "VERTEX_LOOP")
        assert bounds(model) == approx((8, 18, 28), (12, 22, 32))

    def test_circle_on_a_surface(self):
        curve = "#30 = SURFACE_CURVE ( '', #31, ( #98, #99 ), .PCURVE_S1. ) ;" + (
            CIRCLE.replace("#30", "#31")
        )
        assert bounds(self.dome(curve=curve)) == approx((8, 18, 30), (12, 22, 32))

    def test_only_the_edges_are_read_if_the_side_is_unknown(self):
        ellipse = "#30 = ELLIPSE ( 'NONE', #40, 2.0, 2.0 ) ;"
        assert bounds(self.dome(curve=ellipse)) == approx((8, 18, 30), (12, 22, 30))

    def test_other_surfaces_are_not_read(self):
        model = self.dome().replace("SPHERICAL_SURFACE", "CYLINDRICAL_SURFACE")
        assert bounds(model) == approx((8, 18, 30), (12, 22, 30))

    def test_the_points_of_the_face_are_the_ones_of_its_edges(self):
        (face,) = get_step_faces(self.dome())
        assert {z for _, _, z in face} == {30}

    @pytest.mark.parametrize("missing", ["#46 =", "#47 =", "#51 =", "#53 ="])
    def test_missing_entity(self, missing):
        assert get_step_points(self.dome().replace(missing, "#999 =")) == []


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
