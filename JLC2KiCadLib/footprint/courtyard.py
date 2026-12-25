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
3. The outline of the result is drawn. A circle is used instead for the round
   components, if it takes less space.

Texts, silkscreen and pin 1 markers are not part of the component, and are ignored.
"""

import re
from math import ceil, cos, hypot, pi, radians, sin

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
            self.rects += _polygon_to_rects(points)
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

        body = [to_grid(r) for points in self.bodies for r in _polygon_to_rects(points)]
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
            ]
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


def _polygon_to_rects(points):
    """
    Return rectangles that cover a polygon.

    They match exactly the polygons that only have horizontal and vertical edges.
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
        return [bounds]

    # Cut the polygon in horizontal slices, with no point inside a slice
    rects = []
    ys = sorted({p[1] for p in points})
    for top, bottom in zip(ys[:-1], ys[1:]):
        sides = []
        for (x1, y1), (x2, y2) in edges:
            if min(y1, y2) <= top and max(y1, y2) >= bottom:
                at_top = x1 + (x2 - x1) * (top - y1) / (y2 - y1)
                at_bottom = x1 + (x2 - x1) * (bottom - y1) / (y2 - y1)
                sides.append((at_top + at_bottom, at_top, at_bottom))
        sides.sort()
        for left, right in zip(sides[::2], sides[1::2]):
            rects.append((min(left[1:]), top, max(right[1:]), bottom))
    return rects or [bounds]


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


def _outline(rects):
    """
    Return the points of the outline of the merged rectangles.

    The coordinates of the rectangles must be integers.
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
    return corners
