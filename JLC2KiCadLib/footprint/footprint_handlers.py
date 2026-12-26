import json
import logging
import re
from math import acos, cos, degrees, pi, radians, sin, sqrt

from KicadModTree import (
    Arc,
    Circle,
    Line,
    Pad,
    Polygon,
    RectFill,
    RectLine,
    Text,
)

from .model3d import (
    get_model_origin,
    get_obj_faces,
    get_obj_model,
    get_obj_points,
    get_step_model,
    get_StepModel,
    get_WrlModel,
    is_same_model,
)
from .model_orientation import is_already_rotated
from .step_reader import get_step_faces, get_step_points

__all__ = [
    "handlers",
    "h_TRACK",
    "h_PAD",
    "h_ARC",
    "h_CIRCLE",
    "h_SOLIDREGION",
    "h_SVGNODE",
    "h_VIA",
    "h_RECT",
    "h_HOLE",
    "h_TEXT",
    "mil2mm",
    "svg_arc_to_points",
]

layer_correspondance = {
    "1": "F.Cu",
    "2": "B.Cu",
    "3": "F.SilkS",
    "4": "B.Silks",
    "5": "F.Paste",
    "6": "B.Paste",
    "7": "F.Mask",
    "8": "B.Mask",
    "10": "Edge.Cuts",
    "11": "Cmts.User",  # EasyEDA "Multilayer"
    "12": "F.Fab",
    "99": "Cmts.User",  # EasyEDA "Component shape layer"
    "100": "Cmts.User",  # EasyEDA "Pin soldering layer"
    "101": "Cmts.User",  # EasyEDA "Component marking layer"
}

# Layers on which the size of a filled shape is the size of the copper, of the stencil
# opening or of the solder mask opening
EXACT_LAYERS = ("F.Cu", "B.Cu", "F.Paste", "B.Paste", "F.Mask", "B.Mask")


def mil2mm(data):
    return float(data) / 3.937


def _filled_polygon(points, layer):
    """
    Create a filled polygon.

    EasyEDA fills the shape without any line around it, while KicadModTree adds a line
    when no width is given. On the paste layer it is 0.15 mm wide, which makes the
    stencil openings 0.075 mm larger on each side.
    """
    return Polygon(
        nodes=points, layer=layer, width=0 if layer in EXACT_LAYERS else None
    )


def h_TRACK(data, kicad_mod, footprint_info):
    """
    Append a line to the footprint

    data : [
        0 : width
        1 : layer
        2 :
        3 : points list
        4 : id
    ]
    """

    width = mil2mm(data[0])

    points = [mil2mm(p) for p in data[3].split(" ") if p]

    for i in range(int(len(points) / 2) - 1):
        start = [points[2 * i], points[2 * i + 1]]
        end = [points[2 * i + 2], points[2 * i + 3]]
        try:
            layer = layer_correspondance[data[1]]
        except Exception:
            logging.exception("footprint h_TRACK: layer correspondance not found")
            layer = "F.SilkS"

        # append line to kicad_mod
        kicad_mod.append(Line(start=start, end=end, width=width, layer=layer))
        footprint_info.courtyard.add_line([start, end], width, data[1])


def h_PAD(data, kicad_mod, footprint_info):
    """
    Append a pad to the footprint

    data : [
        0  : shape type
        1  : pad position x
        2  : pad position y
        3  : pad size x
        4  : pad size y
        5  : layer
        6  :
        7  : pad number
        8  : drill size
        9  : Polygon nodes
        10 : rotation
        11 : id
        12 : drill offset
        13 :
        14 : plated
        15 :
        16 :
        17 :
        18 :
    ]
    """

    # PAD layer definition
    TOPLAYER = "1"
    BOTTOMLAYER = "2"
    MULTILAYER = "11"

    shape_type = data[0]
    at = [mil2mm(data[1]), mil2mm(data[2])]
    size = [mil2mm(data[3]), mil2mm(data[4])]
    layer = data[5]
    pad_number = data[7]

    drill_diameter = float(mil2mm(data[8])) * 2
    drill_size = drill_diameter

    rotation = float(data[10])
    drill_offset = float(mil2mm(data[12])) if data[12] else 0

    primitives = ""

    if layer == MULTILAYER:
        pad_type = Pad.TYPE_THT
        pad_layer = Pad.LAYERS_THT
    elif layer == TOPLAYER:
        pad_type = Pad.TYPE_SMT
        pad_layer = Pad.LAYERS_SMT
    elif layer == BOTTOMLAYER:
        pad_type = Pad.TYPE_SMT
        pad_layer = ["B.Cu", "B.Mask", "B.Paste"]
    else:
        logging.warning(
            f"footprint, h_PAD: Unrecognized pad layer. Using default SMT layer for "
            f"pad {pad_number}"
        )
        pad_type = Pad.TYPE_SMT
        pad_layer = Pad.LAYERS_SMT

    if shape_type == "OVAL":
        shape = Pad.SHAPE_OVAL

        if drill_offset == 0:
            drill_size = drill_diameter

        elif (drill_diameter < drill_offset) ^ (
            size[0] > size[1]
        ):  # invert the orientation of the drill hole if not in the same orientation
            # as the pad shape
            drill_size = [drill_diameter, drill_offset]
        else:
            drill_size = [drill_offset, drill_diameter]

    elif shape_type == "RECT":
        shape = Pad.SHAPE_RECT

        if drill_offset == 0:
            drill_size = drill_diameter
        else:
            drill_size = [drill_diameter, drill_offset]

    elif shape_type == "ELLIPSE":
        shape = Pad.SHAPE_CIRCLE

    elif shape_type == "POLYGON":
        shape = Pad.SHAPE_CUSTOM
        points = []
        for i, coord in enumerate(data[9].split(" ")):
            points.append(mil2mm(coord) - at[i % 2])
        # EasyEDA gives the points once the pad is turned, but KiCad turns them with the
        # pad, so they are turned back
        cos_rot, sin_rot = cos(radians(rotation)), sin(radians(rotation))
        nodes = [
            (x * cos_rot - y * sin_rot, x * sin_rot + y * cos_rot)
            for x, y in zip(points[::2], points[1::2], strict=True)
        ]
        primitives = [Polygon(nodes=nodes)]
        size = [0.1, 0.1]

        drill_size = 1 if drill_offset == 0 else [drill_diameter, drill_offset]

    else:
        logging.error(
            f"footprint handler, pad : no correspondance found, using default "
            f"SHAPE_OVAL for pad {pad_number}"
        )
        shape = Pad.SHAPE_OVAL

    if shape_type == "POLYGON":
        footprint_info.courtyard.add_polygon(
            [
                (at[0] + points[i], at[1] + points[i + 1])
                for i in range(0, len(points) - 1, 2)
            ]
        )
    else:
        footprint_info.courtyard.add_pad(
            at, size, rotation, is_round=shape_type != "RECT"
        )

    kicad_mod.append(
        Pad(
            number=pad_number,
            type=pad_type,
            shape=shape,
            at=at,
            size=size,
            rotation=rotation,
            drill=drill_size,
            layers=pad_layer,
            primitives=primitives,
        )
    )


def h_ARC(data, kicad_mod, footprint_info):
    """
    append an Arc to the footprint
    data : [
        0  : width
        1  : layer
        2  :
        3  : nodes
        4  :
        5  : id
    ]
    """

    width = data[0]
    layer = layer_correspondance[data[1]]
    svg_path = data[3]

    # Parse SVG path
    pattern = (
        r"M\s*([-\d.]+)[\s,]+([-\d.]+)\s*A\s*([-\d.]+)[\s,]+"
        r"([-\d.]+)[\s,]+([-\d.]+)[\s,]+(\d)[\s,]+(\d)[\s,]+([-\d.]+)[\s,]+([-\d.]+)"
    )

    match = re.search(pattern, svg_path)

    if not match:
        logging.error("footprint handler, h_ARC: failed to parse ARC")
        return

    # Extract values
    start_x, start_y = float(match.group(1)), float(match.group(2))
    rx, ry = float(match.group(3)), float(match.group(4))
    rotation = float(match.group(5))
    large_arc_flag = int(match.group(6))
    sweep_flag = int(match.group(7))
    end_x, end_y = float(match.group(8)), float(match.group(9))

    width = mil2mm(width)
    start_x = mil2mm(start_x)
    start_y = mil2mm(start_y)
    radius_x = mil2mm(rx)
    radius_y = mil2mm(ry)
    end_x = mil2mm(end_x)
    end_y = mil2mm(end_y)

    start = [start_x, start_y]
    end = [end_x, end_y]

    # Check if this is a full circle (start == end)
    if abs(start_x - end_x) < 1e-6 and abs(start_y - end_y) < 1e-6:
        # Full circle: center is offset from start by radius
        # Direction depends on sweep_flag
        radius = radius_x  # Assuming circular arc (rx == ry)
        # For sweep_flag=1 (clockwise in SVG), center is to the right
        # For sweep_flag=0 (counter-clockwise), center is to the left
        if sweep_flag == 1:
            center = [start_x + radius, start_y]
        else:
            center = [start_x - radius, start_y]
        footprint_info.courtyard.add_circle(center, radius + width / 2, data[1])
        kicad_mod.append(Circle(center=center, radius=radius, width=width, layer=layer))
        return

    arc_points = svg_arc_to_points(
        *start, radius_x, radius_y, rotation, large_arc_flag, sweep_flag, *end
    )
    footprint_info.courtyard.add_line([start, *arc_points], width, data[1])

    # KiCad only draws arcs of circles
    radius = sqrt(abs(radius_x * radius_y))
    arc = _get_svg_arc(
        *start, radius, radius, rotation, large_arc_flag, sweep_flag, *end
    )
    if arc is None:
        kicad_mod.append(Line(start=start, end=end, width=width, layer=layer))
        return

    center, _, _, angle = arc
    kicad_mod.append(
        Arc(center=center, start=start, angle=degrees(angle), width=width, layer=layer)
    )


def h_CIRCLE(data, kicad_mod, footprint_info):
    # append a Circle to the footprint

    if (
        data[4] == "100"
    ):  # they want to draw a circle on pads, we don't want that. This is an empirical
        # deduction, no idea if this is correct, but it seems to work on my tests
        return ()

    data[0] = mil2mm(data[0])
    data[1] = mil2mm(data[1])
    data[2] = mil2mm(data[2])
    data[3] = mil2mm(data[3])

    center = [data[0], data[1]]
    radius = data[2]
    width = data[3]

    try:
        layer = layer_correspondance[data[4]]
    except KeyError:
        logging.exception(
            "footprint handler, h_CIRCLE : layer correspondance not found"
        )
        layer = "F.SilkS"

    footprint_info.courtyard.add_circle(center, radius + width / 2, data[4])
    kicad_mod.append(Circle(center=center, radius=radius, width=width, layer=layer))


def svg_arc_to_points(x1, y1, rx, ry, rotation, large_arc_flag, sweep_flag, x2, y2):
    """
    Convert SVG arc to list of points using center parameterization.
    Uses SVG arc implementation algorithm from W3C spec F.6.5.

    Args:
        x1, y1: Start point
        rx, ry: Ellipse radii
        rotation: X-axis rotation in degrees
        large_arc_flag: 0 or 1
        sweep_flag: 0 or 1
        x2, y2: End point

    Returns:
        List of (x, y) tuples representing points along the arc
    """
    # Handle degenerate cases
    if x1 == x2 and y1 == y2:
        return []

    arc = _get_svg_arc(x1, y1, rx, ry, rotation, large_arc_flag, sweep_flag, x2, y2)
    if arc is None:
        return [(x2, y2)]

    (cx, cy), (rx, ry), theta1, dtheta = arc
    cos_rot = cos(radians(rotation))
    sin_rot = sin(radians(rotation))

    # Generate points along the arc (adaptive resolution)
    num_segments = max(8, int(abs(dtheta) / (2 * pi) * 32))

    points = []
    for i in range(1, num_segments + 1):  # Skip first point (it's the current position)
        angle = theta1 + dtheta * i / num_segments
        x = cx + rx * cos(angle) * cos_rot - ry * sin(angle) * sin_rot
        y = cy + rx * cos(angle) * sin_rot + ry * sin(angle) * cos_rot
        points.append((x, y))

    return points


def _get_svg_arc(x1, y1, rx, ry, rotation, large_arc_flag, sweep_flag, x2, y2):
    """
    Return the center, the radii, the start angle and the angle of a SVG arc, or None if
    it is a line. The angles are in radians, and positive in the direction of the clock.

    The arguments are the same as `svg_arc_to_points`.
    """
    if rx == 0 or ry == 0:
        return None

    rx = abs(rx)
    ry = abs(ry)

    cos_rot = cos(radians(rotation))
    sin_rot = sin(radians(rotation))

    # Compute (x1', y1') - rotated coordinates
    dx = (x1 - x2) / 2
    dy = (y1 - y2) / 2
    x1_prime = cos_rot * dx + sin_rot * dy
    y1_prime = -sin_rot * dx + cos_rot * dy

    # Compute center (cx', cy')
    rx_sq = rx * rx
    ry_sq = ry * ry
    x1_prime_sq = x1_prime * x1_prime
    y1_prime_sq = y1_prime * y1_prime

    # Correct radii if needed (ensure arc is possible)
    lambda_sq = x1_prime_sq / rx_sq + y1_prime_sq / ry_sq
    if lambda_sq > 1:
        scale = sqrt(lambda_sq)
        rx *= scale
        ry *= scale
        rx_sq = rx * rx
        ry_sq = ry * ry

    # Calculate center
    denom = rx_sq * y1_prime_sq + ry_sq * x1_prime_sq
    if denom == 0:
        return None

    sign = -1 if large_arc_flag == sweep_flag else 1
    sq = max(0, (rx_sq * ry_sq - rx_sq * y1_prime_sq - ry_sq * x1_prime_sq) / denom)
    coef = sign * sqrt(sq)

    cx_prime = coef * rx * y1_prime / ry
    cy_prime = -coef * ry * x1_prime / rx

    # Compute center (cx, cy) in original coordinates
    cx = cos_rot * cx_prime - sin_rot * cy_prime + (x1 + x2) / 2
    cy = sin_rot * cx_prime + cos_rot * cy_prime + (y1 + y2) / 2

    # Calculate start angle and delta angle
    def angle_between(ux, uy, vx, vy):
        n = sqrt(ux * ux + uy * uy) * sqrt(vx * vx + vy * vy)
        if n == 0:
            return 0
        c = (ux * vx + uy * vy) / n
        c = max(-1, min(1, c))
        angle = acos(c)
        if ux * vy - uy * vx < 0:
            angle = -angle
        return angle

    theta1 = angle_between(1, 0, (x1_prime - cx_prime) / rx, (y1_prime - cy_prime) / ry)
    dtheta = angle_between(
        (x1_prime - cx_prime) / rx,
        (y1_prime - cy_prime) / ry,
        (-x1_prime - cx_prime) / rx,
        (-y1_prime - cy_prime) / ry,
    )

    # Adjust delta angle based on sweep flag
    if sweep_flag == 0 and dtheta > 0:
        dtheta -= 2 * pi
    elif sweep_flag == 1 and dtheta < 0:
        dtheta += 2 * pi

    return (cx, cy), (rx, ry), theta1, dtheta


def h_SOLIDREGION(data, kicad_mod, footprint_info):
    layer = "Edge.Cuts" if data[3] == "npth" else layer_correspondance[data[0]]

    path = data[2]
    points = []
    current_pos = (0.0, 0.0)

    # Parse SVG path
    command_pattern = re.compile(
        r"([MLAZ])\s*"
        r"((?:[-+]?\d*\.?\d+[\s,]*)*)",
        re.IGNORECASE,
    )

    # Pattern to extract numbers
    number_pattern = re.compile(r"[-+]?\d*\.?\d+")

    for match in command_pattern.finditer(path):
        cmd = match.group(1).upper()
        params_str = match.group(2)
        params = [float(n) for n in number_pattern.findall(params_str)]

        if cmd in ("M", "L"):
            # Move to: M x y, line to: L x y. Both can be followed by the
            # coordinates of more lines: L x1 y1 x2 y2 ...
            for i in range(0, len(params) - 1, 2):
                current_pos = (params[i], params[i + 1])
                points.append(current_pos)

        elif cmd == "A":
            # Arc: A rx ry rotation large-arc-flag sweep-flag x y
            if len(params) >= 7:
                rx = params[0]
                ry = params[1]
                rotation = params[2]
                large_arc_flag = int(params[3])
                sweep_flag = int(params[4])
                end_x = params[5]
                end_y = params[6]

                arc_points = svg_arc_to_points(
                    current_pos[0],
                    current_pos[1],
                    rx,
                    ry,
                    rotation,
                    large_arc_flag,
                    sweep_flag,
                    end_x,
                    end_y,
                )
                points.extend(arc_points)
                current_pos = (end_x, end_y)

        elif cmd == "Z":
            # Close path - no action needed, polygon will close automatically
            pass

    # Convert from mils to mm
    points = [(mil2mm(p[0]), mil2mm(p[1])) for p in points]

    if points:
        # a cutout of the board is always part of the component
        footprint_info.courtyard.add_polygon(
            points, None if layer == "Edge.Cuts" else data[0]
        )
        kicad_mod.append(_filled_polygon(points, layer))


def h_SVGNODE(data, kicad_mod, footprint_info):
    # create 3D model as a WRL file
    # parse json data
    try:
        data = json.loads(data[0])
    except Exception:
        logging.exception("footprint handler, h_SVGNODE : failed to parse json data")
        return ()

    if not footprint_info.models:
        return ()

    uuid = data["attrs"]["uuid"]
    center = get_outline_center(data)
    bottom = float(data["attrs"]["z"])
    rotation = data["attrs"]["c_rotation"]
    obj_model = get_obj_model(uuid)
    obj_points = get_obj_points(obj_model)

    step_model = get_step_model(uuid) if "STEP" in footprint_info.models else None
    if step_model is not None:
        # The STEP model does not always have the same origin as the OBJ one, nor the
        # same dimensions or the same orientation
        step_text = step_model.decode(errors="replace")
        step_points = get_step_points(step_text)
        step_rotation = rotation
        if step_points and obj_points and not is_same_model(step_points, obj_points):
            if is_already_rotated(
                get_step_faces(step_text), get_obj_faces(obj_model), rotation
            ):
                step_rotation = "0,0,0"
            logging.warning(
                "The STEP model is not the one that EasyEDA displays, check its "
                f"orientation (rotation : {step_rotation}, EasyEDA : {rotation})"
            )

        x, y, z = get_model_origin(
            step_points or obj_points, center, bottom, step_rotation, obj_points
        )
        get_StepModel(
            component_uuid=uuid,
            footprint_info=footprint_info,
            kicad_mod=kicad_mod,
            translationX=x,
            translationY=y,
            translationZ=z,
            rotation=step_rotation,
            step_model=step_model,
        )
    if "WRL" in footprint_info.models:
        x, y, z = get_model_origin(obj_points, center, bottom, rotation)
        get_WrlModel(
            component_uuid=uuid,
            footprint_info=footprint_info,
            kicad_mod=kicad_mod,
            translationX=x,
            translationY=y,
            translationZ=z,
            rotation=rotation,
            obj_model=obj_model,
        )


def get_outline_center(data):
    """
    Return the center of the outline of the 3D model, in EasyEDA units.

    It should be c_origin, but this one is wrong for some components : it can be more
    than one meter away from the footprint (e.g. C20526).
    """
    xs, ys = [], []
    for node in data.get("childNodes") or []:
        points = node["attrs"].get("points", "").replace(",", " ").split()
        xs += [float(x) for x in points[0::2]]
        ys += [float(y) for y in points[1::2]]

    if not xs or not ys:
        return tuple(float(coord) for coord in data["attrs"]["c_origin"].split(","))

    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def h_VIA(data, kicad_mod, footprint_info):
    logging.warning(
        "VIA not supported. Via are often added for better heat dissipation. "
        "Be careful and read datasheet if needed."
    )


def h_RECT(data, kicad_mod, footprint_info):
    Xstart = float(mil2mm(data[0]))
    Ystart = float(mil2mm(data[1]))
    Xdelta = float(mil2mm(data[2]))
    Ydelta = float(mil2mm(data[3]))
    start = [Xstart, Ystart]
    end = [Xstart + Xdelta, Ystart + Ydelta]
    width = mil2mm(data[7])
    layer = layer_correspondance[data[4]]

    x1, y1 = start[0] - width / 2, start[1] - width / 2
    x2, y2 = end[0] + width / 2, end[1] + width / 2
    footprint_info.courtyard.add_polygon(
        [(x1, y1), (x2, y1), (x2, y2), (x1, y2)], data[4]
    )

    if width == 0 and layer in EXACT_LAYERS:
        # filled, RectFill would draw it with lines that are larger than the rectangle
        kicad_mod.append(
            _filled_polygon([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], layer)
        )
    elif width == 0:
        # filled:
        kicad_mod.append(
            RectFill(
                start=start,
                end=end,
                layer=layer,
            )
        )
    else:
        # not filled:
        kicad_mod.append(
            RectLine(
                start=start,
                end=end,
                width=width,
                layer=layer,
            )
        )


def h_HOLE(data, kicad_mod, footprint_info):
    at = [mil2mm(data[0]), mil2mm(data[1])]
    radius = mil2mm(data[2])

    footprint_info.courtyard.add_circle(at, radius)

    kicad_mod.append(
        Pad(
            number="",
            type=Pad.TYPE_NPTH,
            shape=Pad.SHAPE_CIRCLE,
            at=at,
            size=radius * 2,
            rotation=0,
            drill=radius * 2,
            layers=Pad.LAYERS_NPTH,
        )
    )


def h_TEXT(data, kicad_mod, footprint_info):
    at = [mil2mm(data[1]), mil2mm(data[2])]
    footprint_info.courtyard.add_text(at, data[9])
    kicad_mod.append(
        Text(
            type="user",
            text=data[9],
            at=at,
            layer="F.SilkS",
        )
    )


handlers = {
    "TRACK": h_TRACK,
    "PAD": h_PAD,
    "ARC": h_ARC,
    "CIRCLE": h_CIRCLE,
    "SOLIDREGION": h_SOLIDREGION,
    "SVGNODE": h_SVGNODE,
    "VIA": h_VIA,
    "RECT": h_RECT,
    "HOLE": h_HOLE,
    "TEXT": h_TEXT,
}
