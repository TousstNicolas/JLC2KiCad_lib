"""
Read the dimensions and the faces of a STEP model.

Only the edges of the model are read : their ends, the circles and ellipses, and the
control points of the splines. This is enough to know the extent of a component, without
depending on a CAD library.
"""

import re
from math import atan2, ceil, cos, dist, pi, sin, sqrt

# "#12 = CIRCLE ( 'NONE', #34, 0.5 ) ;" The strings may contain any character
ENTITY = re.compile(r"#(\d+)\s*=\s*((?:[^;']|'[^']*')*);")
STRING = re.compile(r"'[^']*'")
REFERENCE = re.compile(r"#(\d+)")
NUMBER = re.compile(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?")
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


def get_step_points(step_model):
    """
    Return points (x, y, z), in mm, that have the same bounding box as the STEP model.

    The list is empty if the model can not be read.
    """
    entities = _get_entities(step_model, EDGE_ENTITIES)
    points = []
    try:
        for name, arguments in entities.values():
            if name == "EDGE_CURVE":
                points += _get_edge_points(entities, arguments)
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
                for edge in _get_edges(entities, bounds):
                    points += _get_edge_points(entities, edge)
                if points:
                    faces.append(points)
    except (KeyError, IndexError, ValueError):
        return []
    return faces


def _get_edges(entities, bounds):
    """Return the arguments of the edges of the bounds of a face"""
    for bound in bounds:
        loop = REFERENCE.search(entities[bound][1])[1]
        # The loop of a sphere can be a single point, that is not in the entities
        for oriented_edge in REFERENCE.findall(entities.get(loop, ("", ""))[1]):
            edge = REFERENCE.findall(entities[oriented_edge][1])[-1]
            yield entities[edge][1]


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

    name, curve_arguments = entities.get(curve, ("", ""))
    while name in CURVE_WRAPPERS:
        curve = REFERENCE.search(curve_arguments)[1]
        name, curve_arguments = entities.get(curve, ("", ""))

    if name in ("CIRCLE", "ELLIPSE"):
        # .F. : the edge goes in the opposite direction of the curve
        ends = (end, start) if ".F." in arguments else (start, end)
        return [start, end, *_get_arc_points(entities, curve_arguments, *ends)]

    if name == "B_SPLINE_CURVE_WITH_KNOTS":
        control_points = REFERENCE.findall(curve_arguments)
        return [start, end, *(_get_vector(entities, p) for p in control_points)]

    return [start, end]


def _get_arc_points(entities, arguments, start, end):
    """Return the points of a circle or an ellipse that are between start and end"""
    placement = REFERENCE.search(arguments)
    radii = [float(radius) for radius in NUMBER.findall(arguments[placement.end() :])]
    center, axis, direction = (
        _get_vector(entities, reference)
        for reference in REFERENCE.findall(entities[placement[1]][1])[:3]
    )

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
