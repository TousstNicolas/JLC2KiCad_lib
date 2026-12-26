"""
Generation of the courtyard (F.CrtYd) of a footprint.

EasyEDA does not provide any courtyard, but it describes everything that defines one :
the pads, the component body ("Component shape layer") and its pins ("Pin soldering
layer"). The courtyard is the contour of all of these, plus a clearance, as described
in https://klc.kicad.org/footprint/f5/f5.3/ :

1. Each shape is converted to rectangles with its real dimensions, and the clearance is
   added around them.
2. The rectangles are merged. The gaps that are too narrow to be used by another
   component, such as the ones between the pins, are filled. The free space in the
   corners is not part of the courtyard.
3. The outline of the result is drawn. The steps that the rectangles make along the
   slanted edges are replaced by a line around them. A circle is used instead of the
   outline for the round components, if it takes less space.

Texts, silkscreen and pin 1 markers are not part of the component, and are ignored.
"""

import re
from fractions import Fraction
from itertools import combinations
from math import ceil, cos, floor, hypot, pi, radians, sin

from KicadModTree import Circle, Line

# EasyEDA layers
BODY_LAYER = "99"  # Component shape layer
LAND_LAYERS = {
    "1",  # F.Cu
    "2",  # B.Cu
    "10",  # Edge.Cuts
    "100",  # Pin soldering layer
}
# Layers used to guess the body when it is missing, by order of preference
FALLBACK_LAYERS = ("12", "3")  # F.Fab, F.SilkS

WIDTH = 0.05  # mm, required by the KLC
GRID = 0.01  # mm, required by the KLC

# The following dimensions are in GRID units
CLEARANCE = 25
# Clearance of the components that are smaller than SMALL_BODY in both directions
SMALL_CLEARANCE = 15
SMALL_BODY = 150
# Clearance of some kinds of components, found from the name of their footprint. It
# starts with the kind of package : USB-C-SMD_..., FBGA-484_..., CAP-SMD_BD6.3-...
KIND_CLEARANCES = [
    # BGA, WLCSP. Not LFCSP, that has leads
    (100, re.compile(r"^([^_]*-)?([A-Z]*BGA|(W|WL|U|UF|F|FC|D|T)?CSP)([-_]|$)")),
    # Connectors
    (
        50,
        re.compile(
            r"^([^_]*-)?(CONN|HDR|IDC|FPC|FFC|USB|TYPE-C|HDMI|DVI|VGA|SATA|RJ\d+|AUDIO"
            r"|DC-IN|TF|SD|SIM|CARD|RF)([-_]|$)"
            # coaxial connectors. SMA_... is a diode
            r"|^SMA-|IPEX|U\.?FL|BNC"
        ),
    ),
    # Crystals and oscillators
    (50, re.compile(r"^([^_]*-)?(CRYSTAL|XTAL|OSC)([-_]|$)")),
    # Canned capacitors : the only ones that have a body diameter
    (50, re.compile(r"^CAP-(SMD|TH)_BD")),
]
# Same, from the reference prefix, for the names that do not follow this convention
PREFIX_CLEARANCES = {
    **dict.fromkeys(["CN", "J", "JP", "USB"], 50),  # Connectors
    **dict.fromkeys(["X", "Y", "XTAL", "TXAL"], 50),  # Crystals
}
# Narrower gaps are filled : the courtyard of a 0603 barely fits in there
MIN_GAP = 150
# Edges that are closer than this are aligned, to avoid useless small steps
MIN_STEP = 10
# Edges with a smaller slope (3 degrees) are considered as horizontal or vertical
MIN_SLOPE = 0.05
# Number of slices used to follow the slanted edges of a shape
SLICES = 20

# Smaller circles (mm) are pin 1 markers, not the outline of a component
MARKER_RADIUS = 0.5
# Distance (mm) between the drawings and the center of the reference and value texts.
# They are 1mm high, plus the thickness of the lines.
TEXT_DISTANCE = 0.7


def get_clearance(footprint_name, prefix=""):
    """
    Return the clearance required by the KLC for this kind of component, in GRID units,
    or None if there is no specific requirement.
    """
    for clearance, pattern in KIND_CLEARANCES:
        if pattern.search(footprint_name.upper()):
            return clearance
    return PREFIX_CLEARANCES.get(prefix.rstrip("?").upper())


class Courtyard:
    """
    Collect the shapes of a footprint, to draw its courtyard.

    All the dimensions are in mm, except the clearance that is in GRID units. By default
    it depends on the size of the component.
    """

    def __init__(self, clearance=None):
        self.clearance = clearance
        self.rects = []  # (min_x, min_y, max_x, max_y) of the pads, holes, pins...
        self.slopes = []  # corners of the rects that follow a slanted edge
        self.bodies = []  # points of the polygons that describe the component body
        self.fallback = {layer: [] for layer in FALLBACK_LAYERS}
        self.annotations = []  # drawings that say nothing about the component

    def add_pad(self, at, size, rotation=0, is_round=False):
        """Add a rectangular pad, or an oval/circular one if is_round is set"""
        width, height = size
        cos_r, sin_r = abs(cos(radians(rotation))), abs(sin(radians(rotation)))
        # an oval is a segment with round ends : only the segment is rotated
        radius = min(width, height) / 2 if is_round else 0
        width, height = width - 2 * radius, height - 2 * radius
        half_x = (width * cos_r + height * sin_r) / 2 + radius
        half_y = (width * sin_r + height * cos_r) / 2 + radius
        self.rects.append(
            (at[0] - half_x, at[1] - half_y, at[0] + half_x, at[1] + half_y)
        )

    def add_polygon(self, points, layer=None):
        """Add a filled polygon. Without layer, it is always part of the component"""
        if layer == BODY_LAYER:
            self.bodies.append(points)
        elif layer is None or layer in LAND_LAYERS:
            rects, slopes = _polygon_to_rects(points)
            self.rects += rects
            self.slopes += slopes
        elif layer in self.fallback:
            self.fallback[layer].append(_bounds(points))

    def add_circle(self, center, radius, layer=None):
        if layer in self.fallback and radius < MARKER_RADIUS:
            self.annotations.append(
                (
                    center[0] - radius,
                    center[1] - radius,
                    center[0] + radius,
                    center[1] + radius,
                )
            )
            return
        angles = [2 * pi * i / 32 for i in range(32)]
        self.add_polygon(
            [
                (center[0] + radius * cos(a), center[1] + radius * sin(a))
                for a in angles
            ],
            layer,
        )

    def add_line(self, points, width, layer):
        """Add a line that goes through the points"""
        for start, end in zip(points[:-1], points[1:]):
            min_x, min_y, max_x, max_y = _bounds([start, end])
            half = width / 2
            rect = (min_x - half, min_y - half, max_x + half, max_y + half)
            if layer == BODY_LAYER or layer in LAND_LAYERS:
                self.rects.append(rect)
            elif layer in self.fallback:
                self.fallback[layer].append(rect)

    def add_text(self, at, text):
        """Add a text, with the default size of 1mm"""
        half_x, half_y = len(text) / 2, 0.6
        self.annotations.append(
            (at[0] - half_x, at[1] - half_y, at[0] + half_x, at[1] + half_y)
        )

    def draw(self, origin=(0, 0)):
        """
        Return the KicadModTree nodes of the courtyard, relative to the given origin.

        The list is empty if there is nothing to draw a courtyard around.
        """

        def to_grid(rect):
            return tuple(round((v - origin[i % 2]) / GRID) for i, v in enumerate(rect))

        body, slopes = [], list(self.slopes)
        for points in self.bodies:
            body_rects, body_slopes = _polygon_to_rects(points)
            body += [to_grid(rect) for rect in body_rects]
            slopes += body_slopes
        clearance = self.clearance or CLEARANCE
        if body:
            min_x, min_y, max_x, max_y = _union(body)
            is_small = max(max_x - min_x, max_y - min_y) < SMALL_BODY
            if is_small and not self.clearance:
                clearance = SMALL_CLEARANCE
        else:
            # Body not drawn. Use the size of the drawings, as the KLC checker does
            drawings = next(filter(None, self.fallback.values()), None)
            body = [to_grid(_union(drawings))] if drawings else []

        rects = body + [to_grid(rect) for rect in self.rects]
        if not rects:
            return []

        outline = _outline(
            [
                (r[0] - clearance, r[1] - clearance, r[2] + clearance, r[3] + clearance)
                for r in rects
            ],
            [
                (
                    to_grid(corner)[0] + side_x * clearance,
                    to_grid(corner)[1] + side_y * clearance,
                    side_x,
                    side_y,
                )
                for corner, side_x, side_y in slopes
            ],
        )

        if len(self.bodies) == 1 and _is_round(self.bodies[0]):
            min_x, min_y, max_x, max_y = to_grid(_bounds(self.bodies[0]))
            center = (round((min_x + max_x) / 2), round((min_y + max_y) / 2))
            # the body is round, but not its bounding box : do not use its corners
            radius = max(
                [(max_x - min_x) / 2, (max_y - min_y) / 2]
                + [
                    hypot(x - center[0], y - center[1])
                    for rect in map(to_grid, self.rects)
                    for x in (rect[0], rect[2])
                    for y in (rect[1], rect[3])
                ]
            )
            radius = ceil(radius) + clearance
            if pi * radius**2 < _area(outline):
                return [
                    Circle(
                        center=[_to_mm(v) for v in center],
                        radius=_to_mm(radius),
                        width=WIDTH,
                        layer="F.CrtYd",
                    )
                ]

        points = [[_to_mm(x), _to_mm(y)] for x, y in outline]
        return [
            Line(start=points[i - 1], end=point, width=WIDTH, layer="F.CrtYd")
            for i, point in enumerate(points)
        ]

    def text_positions(self, courtyard, origin=(0, 0)):
        """
        Return the positions of the texts to put above, on, and below the component.

        The first and last ones do not overlap the given courtyard (the result of draw),
        nor any drawing.
        """
        outline = []
        for node in courtyard:
            if isinstance(node, Circle):
                (x, y), radius = node.center_pos, node.radius
                outline.append((x - radius, y - radius, x + radius, y + radius))
            else:
                outline.append(_bounds([node.start_pos, node.end_pos]))
        drawings = [
            tuple(v - origin[i % 2] for i, v in enumerate(rect))
            for rect in sum(self.fallback.values(), self.annotations)
        ]
        if not outline and not drawings:
            outline = [(0, 0, 0, 0)]

        left, top, right, bottom = _union(outline or drawings)
        x, y = (left + right) / 2, (top + bottom) / 2
        _, top, _, bottom = _union(outline + drawings)
        return [
            (round(x, 2), round(text_y, 2))
            for text_y in (top - TEXT_DISTANCE, y, bottom + TEXT_DISTANCE)
        ]


def _to_mm(value):
    return round(value * GRID, 2)


def _bounds(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _union(rects):
    """Bounding box of several rectangles"""
    return _bounds([r[:2] for r in rects] + [r[2:] for r in rects])


def _area(points):
    """Area of a polygon (shoelace formula)"""
    return (
        abs(
            sum(
                points[i - 1][0] * y - x * points[i - 1][1]
                for i, (x, y) in enumerate(points)
            )
        )
        / 2
    )


def _is_round(points):
    min_x, min_y, max_x, max_y = _bounds(points)
    center = ((min_x + max_x) / 2, (min_y + max_y) / 2)
    distances = [hypot(x - center[0], y - center[1]) for x, y in points]
    return len(points) >= 16 and min(distances) > 0.97 * max(distances)


def _is_slope(width, height):
    width, height = abs(width), abs(height)
    return min(width, height) > MIN_SLOPE * max(width, height)


def _polygon_to_rects(points):
    """
    Return rectangles that cover a polygon, and the corners of them that follow a
    slanted edge.

    The rectangles match exactly the polygons that only have horizontal and vertical
    edges. The corners are ((x, y), side_x, side_y), the sides being -1 for the left and
    top ones of the rectangle and 1 for the right and bottom ones.
    """
    bounds = _bounds(points)
    edges = [(points[i - 1], point) for i, point in enumerate(points)]
    is_slanted = any(
        min(abs(a[0] - b[0]), abs(a[1] - b[1])) > GRID / 2 for a, b in edges
    )
    box_area = (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])
    if is_slanted and _area(points) > 0.75 * box_area:
        # Round, or rectangle with cut corners. Following it would make a lot of steps
        # without freeing any usable space.
        return [bounds], []

    # Cut the polygon in horizontal slices, with no point inside a slice. They must be
    # thin to follow the slanted edges.
    rects, slopes = [], []
    ys = {p[1] for p in points}
    for (x1, y1), (x2, y2) in edges:
        if _is_slope(x2 - x1, y2 - y1):
            cuts = (
                bounds[1] + (bounds[3] - bounds[1]) * i / SLICES
                for i in range(1, SLICES)
            )
            ys |= {y for y in cuts if min(y1, y2) < y < max(y1, y2)}
    ys = sorted(ys)
    for top, bottom in zip(ys[:-1], ys[1:]):
        sides = []
        for (x1, y1), (x2, y2) in edges:
            if min(y1, y2) <= top and max(y1, y2) >= bottom:
                at_top = x1 + (x2 - x1) * (top - y1) / (y2 - y1)
                at_bottom = x1 + (x2 - x1) * (bottom - y1) / (y2 - y1)
                sides.append((at_top + at_bottom, at_top, at_bottom))
        sides.sort()
        for left, right in zip(sides[::2], sides[1::2]):
            rect = (min(left[1:]), top, max(right[1:]), bottom)
            rects.append(rect)
            for x, side_x, side in ((rect[0], -1, left), (rect[2], 1, right)):
                if _is_slope(side[2] - side[1], bottom - top):
                    slopes += [((x, top), side_x, -1), ((x, bottom), side_x, 1)]
    return rects or [bounds], slopes


def _align(values):
    """Map each value to the first one that is closer than MIN_STEP"""
    aligned = {}
    reference = None
    for value in values:
        if reference is None or abs(value - reference) > MIN_STEP:
            reference = value
        aligned[value] = reference
    return aligned


def _fill_gaps(grid, coords):
    """Fill the gaps narrower than MIN_GAP in the rows of the grid"""
    changed = False
    for row in grid:
        filled = [i for i, cell in enumerate(row) if cell]
        for a, b in zip(filled[:-1], filled[1:]):
            if b - a > 1 and coords[b] - coords[a + 1] < MIN_GAP:
                row[a + 1 : b] = [True] * (b - a - 1)
                changed = True
    return changed


def _connected_cells(grid, start):
    """Return all the cells connected to start that have the same value"""
    value = grid[start[1]][start[0]]
    found, to_visit = {start}, [start]
    while to_visit:
        x, y = to_visit.pop()
        for cell in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (
                cell not in found
                and 0 <= cell[1] < len(grid)
                and 0 <= cell[0] < len(grid[0])
                and grid[cell[1]][cell[0]] == value
            ):
                found.add(cell)
                to_visit.append(cell)
    return found


def _distance(point, line):
    """Distance of a point to a line, positive if it is outside (outline clockwise)"""
    (x1, y1), (x2, y2) = line
    cross = (y2 - y1) * (point[0] - x1) - (x2 - x1) * (point[1] - y1)
    return cross / hypot(x2 - x1, y2 - y1)


def _line_ends(line, first, last):
    """
    Return the points where a line that goes around the steps between two corners starts
    and ends, in line with the edges before the first one and after the last one.

    They are rounded towards the outside, so that the clearance is never reduced.
    """
    (x1, y1), (x2, y2) = line
    dx, dy = x2 - x1, y2 - y1

    def x_at(y, up):
        return (ceil if up else floor)(x1 + Fraction((y - y1) * dx, dy))

    def y_at(x, up):
        return (ceil if up else floor)(y1 + Fraction((x - x1) * dy, dx))

    if dx * dy > 0:  # top right or bottom left : the edge before is horizontal
        return (x_at(first[1], dx > 0), first[1]), (last[0], y_at(last[0], dy < 0))
    return (first[0], y_at(first[0], dy > 0)), (x_at(last[1], dx < 0), last[1])


def _line_around(points):
    """
    Return the line around the corners of some steps that leaves the most space outside.

    A 45° one is preferred, unless it leaves much less space.
    """

    def space(line):
        (x1, y1), (x2, y2) = line
        is_45 = abs(x2 - x1) == abs(y2 - y1)
        (x1, y1), (x2, y2) = _line_ends(line, points[0], points[-1])
        return abs((x2 - x1) * (y2 - y1)) * (1.25 if is_45 else 1)

    way_x = 1 if points[-1][0] > points[0][0] else -1
    way_y = 1 if points[-1][1] > points[0][1] else -1
    lines = [((x, y), (x + way_x, y + way_y)) for x, y in points]
    lines += combinations(points, 2)
    return max(
        (line for line in lines if all(_distance(p, line) <= 0 for p in points)),
        key=space,
    )


def _follow_slopes(corners, slopes):
    """
    Replace the steps of an outline that are made by a slanted edge, or by a curve, by a
    single line around them.

    corners are the points of the outline, clockwise, and slopes the ones of them that
    follow a slanted edge.
    """
    count = len(corners)

    def is_convex(i):
        (x1, y1), (x2, y2), (x3, y3) = (corners[(i + k) % count] for k in (-1, 0, 1))
        return (x2 - x1) * (y3 - y2) > (y2 - y1) * (x3 - x2)

    def next_step(i, way):
        """Index of the corner at the other side of the next step, None if no step"""
        after = (i + 2 * way) % count
        return after if not is_convex(i + way) and is_convex(after) else None

    def is_slope(i):
        if i is None or i in replaced:
            return False
        return is_convex(i) and corners[i] in slopes

    lines = {}  # start and end of the lines, by index of the first corner they replace
    replaced = set()
    for index in range(count):
        if not is_slope(index) or is_slope(next_step(index, -1)):
            continue
        run = [index]
        while is_slope(next_step(run[-1], 1)):
            run.append(next_step(run[-1], 1))
        if len(run) < 3:
            continue
        line = _line_around([corners[i] for i in run])

        # Include the small steps next to the slope if they hardly move the line, as the
        # one of a pad that is at the end of it
        for way in (-1, 1):
            while True:
                end = run[0 if way < 0 else -1]
                after = next_step(end, way)
                if after is None or after in replaced:
                    break
                size = max(abs(u - v) for u, v in zip(corners[end], corners[after]))
                if size >= MIN_GAP or _distance(corners[after], line) > MIN_STEP:
                    break
                run.insert(0 if way < 0 else len(run), after)
                line = _line_around([corners[i] for i in run])

        steps = {(run[0] + i) % count for i in range(2 * len(run) - 1)}
        min_x, min_y, max_x, max_y = _bounds([corners[run[0]], corners[run[-1]]])
        if any(
            min_x <= x <= max_x and min_y <= y <= max_y
            for i, (x, y) in enumerate(corners)
            if i not in steps
        ):
            continue  # there is something else in front of the slope
        lines[run[0]] = _line_ends(line, corners[run[0]], corners[run[-1]])
        replaced |= steps

    return [
        point
        for i, corner in enumerate(corners)
        for point in lines.get(i, () if i in replaced else (corner,))
    ]


def _outline(rects, slopes=()):
    """
    Return the points of the outline of the merged rectangles.

    The coordinates of the rectangles must be integers. slopes are the corners of the
    rectangles that follow a slanted edge, as (x, y, side_x, side_y).
    """
    # Edges are only moved outward, so that the clearance is never reduced
    lefts = _align(sorted(r[0] for r in rects))
    tops = _align(sorted(r[1] for r in rects))
    rights = _align(sorted((r[2] for r in rects), reverse=True))
    bottoms = _align(sorted((r[3] for r in rects), reverse=True))
    rects = {(lefts[r[0]], tops[r[1]], rights[r[2]], bottoms[r[3]]) for r in rects}

    # Split the area in cells along the edges of the rectangles, with an empty border.
    # Cell x, y goes from xs[x], ys[y] to xs[x + 1], ys[y + 1]
    min_x, min_y, max_x, max_y = _union(rects)
    xs = sorted({min_x - 1, max_x + 1} | {x for r in rects for x in (r[0], r[2])})
    ys = sorted({min_y - 1, max_y + 1} | {y for r in rects for y in (r[1], r[3])})
    x_index = {x: i for i, x in enumerate(xs)}
    y_index = {y: i for i, y in enumerate(ys)}
    grid = [[False] * (len(xs) - 1) for _ in ys[1:]]
    for left, top, right, bottom in rects:
        x1, x2 = x_index[left], x_index[right]
        for row in grid[y_index[top] : y_index[bottom]]:
            row[x1:x2] = [True] * (x2 - x1)

    changed = True
    while changed:
        changed = _fill_gaps(grid, xs)
        columns = [list(column) for column in zip(*grid)]
        if _fill_gaps(columns, ys):
            changed = True
            grid = [list(row) for row in zip(*columns)]

    # Everything that can not be reached from outside is part of the courtyard
    outside = _connected_cells(grid, (0, 0))
    inside = {
        (x, y)
        for y in range(len(grid))
        for x in range(len(grid[0]))
        if (x, y) not in outside
    }
    grid = [[(x, y) in inside for x in range(len(grid[0]))] for y in range(len(grid))]
    if _connected_cells(grid, min(inside)) != inside:
        # Separate parts, with nothing known about what is in between
        return [(min_x, min_y), (max_x, min_y), (max_x, max_y), (min_x, max_y)]

    # Follow the sides between the inside and the outside
    next_point = {}
    for x, y in inside:
        if (x, y - 1) not in inside:
            next_point[x, y] = (x + 1, y)
        if (x + 1, y) not in inside:
            next_point[x + 1, y] = (x + 1, y + 1)
        if (x, y + 1) not in inside:
            next_point[x + 1, y + 1] = (x, y + 1)
        if (x - 1, y) not in inside:
            next_point[x, y + 1] = (x, y)
    path = [min(next_point)]
    while next_point[path[-1]] != path[0]:
        path.append(next_point[path[-1]])

    # Only keep the corners
    corners = []
    for i, point in enumerate(path):
        before, after = path[i - 1], path[(i + 1) % len(path)]
        if before[0] != after[0] and before[1] != after[1]:
            corners.append((xs[point[0]], ys[point[1]]))

    return _follow_slopes(
        corners,
        {
            (
                (lefts if side_x < 0 else rights)[x],
                (tops if side_y < 0 else bottoms)[y],
            )
            for x, y, side_x, side_y in slopes
        },
    )
