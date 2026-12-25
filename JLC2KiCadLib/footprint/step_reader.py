"""
Read the dimensions and the faces of a STEP model.

Only the edges of the model are read : their ends, the circles, the ellipses and the
splines, and the spheres, as the top of a dome is not on an edge. This is enough to know
the extent of a component, without depending on a CAD library.
"""

import re
from math import atan2, ceil, cos, dist, pi, sin, sqrt

# "#12 = CIRCLE ( 'NONE', #34, 0.5 ) ;" The strings may contain any character
ENTITY = re.compile(r"#(\d+)\s*=\s*((?:[^;']|'[^']*')*);")
STRING = re.compile(r"'[^']*'")
REFERENCE = re.compile(r"#(\d+)")
NUMBER = re.compile(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?")
NUMBER_LIST = re.compile(r"\(([^()#]*\d[^()#]*)\)")
MILLIMETER = re.compile(r"SI_UNIT\s*\(\s*\.MILLI\.\s*,\s*\.METRE\.\s*\)")

# Curves that are only a reference to another curve, that comes first
CURVE_WRAPPERS = ("SURFACE_CURVE", "SEAM_CURVE", "TRIMMED_CURVE")
EDGE_ENTITIES = {
    "CARTESIAN_POINT",
    "DIRECTION",
    "AXIS2_PLACEMENT_3D",
    "VERTEX_POINT",
    "EDGE_CURVE",
    "CIRCLE",
    "ELLIPSE",
    "B_SPLINE_CURVE_WITH_KNOTS",
    *CURVE_WRAPPERS,
}
FACE_ENTITIES = {
    "ADVANCED_FACE",
    "FACE_OUTER_BOUND",
    "FACE_BOUND",
    "EDGE_LOOP",
    "ORIENTED_EDGE",
}
# The parts of an assembly are moved, their coordinates can not be used directly
ASSEMBLY_ENTITIES = ("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION", "MAPPED_ITEM")

POINTS_PER_TURN = 48
# Distance (mm) between the top of a spline and the closest one of its points
SPLINE_TOLERANCE = 0.01


def get_step_points(step_model):
    """
    Return points (x, y, z), in mm, that have the same bounding box as the STEP model.

    The list is empty if the model can not be read.
    """
    entities = _get_entities(
        step_model, EDGE_ENTITIES | FACE_ENTITIES | {"SPHERICAL_SURFACE"}
    )
    points = []
    try:
        for name, arguments in entities.values():
            if name == "EDGE_CURVE":
                points += _get_edge_points(entities, arguments)
            elif name == "ADVANCED_FACE":
                points += _get_sphere_points(entities, arguments)
    except (KeyError, IndexError, ValueError):
        # reference to something that is missing, or that is not what is expected
        return []
    return points


def get_step_faces(step_model):
    """
    Return the faces of the STEP model, as the list of the points (x, y, z) of their
    edges, in mm.

    The list is empty if the model can not be read.
    """
    entities = _get_entities(step_model, EDGE_ENTITIES | FACE_ENTITIES)
    faces = []
    try:
        for name, arguments in entities.values():
            if name == "ADVANCED_FACE":
                # The last reference is the surface
                bounds = REFERENCE.findall(arguments)[:-1]
                points = []
                for edge, _ in _get_edges(entities, bounds):
                    points += _get_edge_points(entities, edge)
                if points:
                    faces.append(points)
    except (KeyError, IndexError, ValueError):
        return []
    return faces


def _get_edges(entities, bounds):
    """
    Return the arguments of the edges of the bounds of a face, and if they are used in
    their opposite direction
    """
    for bound in bounds:
        bound_arguments = entities[bound][1]
        loop = REFERENCE.search(bound_arguments)[1]
        # The loop of a sphere can be a single point, that is not in the entities
        for oriented_edge in REFERENCE.findall(entities.get(loop, ("", ""))[1]):
            edge_arguments = entities[oriented_edge][1]
            edge = REFERENCE.findall(edge_arguments)[-1]
            is_reversed = (".F." in bound_arguments) != (".F." in edge_arguments)
            yield entities[edge][1], is_reversed


def _get_entities(step_model, names):
    """Return the name and the arguments of the entities, by number"""
    if not MILLIMETER.search(step_model) or any(
        entity in step_model for entity in ASSEMBLY_ENTITIES
    ):
        return {}

    entities = {}
    for number, content in ENTITY.findall(step_model):
        name, _, arguments = content.partition("(")
        name = name.strip()
        # The rational splines have no name : they are a list of several entities
        if not name and "B_SPLINE_CURVE" in arguments:
            name = "B_SPLINE_CURVE_WITH_KNOTS"
        if name in names:
            entities[number] = (name, STRING.sub("", arguments))
    return entities


def _get_edge_points(entities, arguments):
    start, end, curve = REFERENCE.findall(arguments)[:3]
    start, end = (
        _get_vector(entities, REFERENCE.search(entities[vertex][1])[1])
        for vertex in (start, end)
    )

    name, curve_arguments = _get_curve(entities, curve)
    if name in ("CIRCLE", "ELLIPSE"):
        # .F. : the edge goes in the opposite direction of the curve
        ends = (end, start) if ".F." in arguments else (start, end)
        return [start, end, *_get_arc_points(entities, curve_arguments, *ends)]

    if name == "B_SPLINE_CURVE_WITH_KNOTS":
        return [start, end, *_get_spline_points(entities, curve_arguments)]

    return [start, end]


def _get_curve(entities, curve):
    """Return the name and the arguments of a curve"""
    name, arguments = entities.get(curve, ("", ""))
    while name in CURVE_WRAPPERS:
        curve = REFERENCE.search(arguments)[1]
        name, arguments = entities.get(curve, ("", ""))
    return name, arguments


def _get_placement(entities, arguments):
    """Return the center and the directions of a curve or a surface, and its radii"""
    placement = REFERENCE.search(arguments)
    radii = [float(radius) for radius in NUMBER.findall(arguments[placement.end() :])]
    vectors = [
        _get_vector(entities, reference)
        for reference in REFERENCE.findall(entities[placement[1]][1])[:3]
    ]
    return vectors, radii


def _get_sphere_points(entities, arguments):
    """
    Return the ends, along each axis, of the sphere that a face is a part of. Only the
    ones that are on the face are returned, and none if the face is not on a sphere.
    """
    *bounds, surface = REFERENCE.findall(arguments)
    name, surface_arguments = entities.get(surface, ("", ""))
    if name != "SPHERICAL_SURFACE":
        return []

    (center, *_), (radius, *_) = _get_placement(entities, surface_arguments)
    points = [
        tuple(c + offset * (i == axis) for i, c in enumerate(center))
        for axis in range(3)
        for offset in (-radius, radius)
    ]
    for edge, is_reversed in _get_edges(entities, bounds):
        name, curve_arguments = _get_curve(entities, REFERENCE.findall(edge)[2])
        if name != "CIRCLE":
            # Unusual on a sphere : the side of the face is not known
            return []

        # The circle cuts the sphere in two parts. The face is on the left of its edges,
        # so it is on the side of the axis of the circle, unless something is reversed.
        (circle_center, axis, *_), _ = _get_placement(entities, curve_arguments)
        for sense in (edge, arguments):
            is_reversed ^= ".F." in sense
        side = -1 if is_reversed else 1
        points = [
            point
            for point in points
            if side * _dot([p - c for p, c in zip(point, circle_center)], axis) > 0
        ]
    return points


def _get_arc_points(entities, arguments, start, end):
    """Return the points of a circle or an ellipse that are between start and end"""
    (center, axis, direction), radii = _get_placement(entities, arguments)

    # u and v are the axes of the plane of the curve
    axis = _normalize(axis)
    along_axis = _dot(direction, axis)
    u = _normalize([d - along_axis * a for d, a in zip(direction, axis)])
    v = (
        axis[1] * u[2] - axis[2] * u[1],
        axis[2] * u[0] - axis[0] * u[2],
        axis[0] * u[1] - axis[1] * u[0],
    )
    radius_u, radius_v = radii[0], radii[-1]

    def get_angle(point):
        offset = [p - c for p, c in zip(point, center)]
        return atan2(_dot(offset, v) / radius_v, _dot(offset, u) / radius_u)

    start_angle, turn = get_angle(start), 2 * pi
    if dist(start, end) > 1e-6:
        turn = (get_angle(end) - start_angle) % (2 * pi)

    count = ceil(turn / (2 * pi) * POINTS_PER_TURN)
    angles = [start_angle + turn * i / count for i in range(1, count)]
    return [
        tuple(
            c + radius_u * cos(angle) * u_axis + radius_v * sin(angle) * v_axis
            for c, u_axis, v_axis in zip(center, u, v)
        )
        for angle in angles
    ]


def _get_spline_points(entities, arguments):
    """
    Return points of a B-spline curve.

    Its control points can be far from the curve : for a half circle, they are twice as
    far as its top. They are only returned if the definition of the curve is not valid.
    """
    control_points = [
        _get_vector(entities, reference) for reference in REFERENCE.findall(arguments)
    ]
    lists = [
        [float(number) for number in NUMBER.findall(numbers)]
        for numbers in NUMBER_LIST.findall(arguments)
    ]
    if len(lists) < 2:
        return control_points

    # The weights are only there for the rational splines
    multiplicities, knots, *weights = lists
    weights = weights[0] if weights else [1.0] * len(control_points)
    knots = [knot for knot, m in zip(knots, multiplicities) for _ in range(int(m))]
    degree = int(NUMBER.search(arguments)[0])
    if (
        len(knots) != len(control_points) + degree + 1
        or knots != sorted(knots)
        or len(weights) != len(control_points)
        or min(weights) <= 0
    ):
        return control_points

    weighted_points = [
        (x * weight, y * weight, z * weight, weight)
        for (x, y, z), weight in zip(control_points, weights)
    ]
    points = []
    for first in range(len(control_points) - degree):
        # The part of the curve between two knots only depends on degree + 1 points
        start, end = knots[first + degree], knots[first + degree + 1]
        if start == end:
            continue
        part = slice(first, first + degree + 1)
        size = max(max(axis) - min(axis) for axis in zip(*control_points[part]))
        # The distance to the top is divided by 4 when there are twice as many points
        count = max(1, ceil(sqrt(size / SPLINE_TOLERANCE)))
        for i in range(count + 1):
            position = start + (end - start) * i / count
            # De Boor's algorithm
            values = weighted_points[part]
            for step in range(1, degree + 1):
                for j in range(degree, step - 1, -1):
                    low, high = knots[first + j], knots[first + j + degree + 1 - step]
                    ratio = (position - low) / (high - low)
                    values[j] = [
                        a + ratio * (b - a) for a, b in zip(values[j - 1], values[j])
                    ]
            x, y, z, weight = values[degree]
            points.append((x / weight, y / weight, z / weight))
    return points


def _get_vector(entities, reference):
    x, y, z = NUMBER.findall(entities[reference][1])
    return float(x), float(y), float(z)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _normalize(vector):
    length = sqrt(_dot(vector, vector))
    if not length:
        raise ValueError("null vector")
    return tuple(value / length for value in vector)
