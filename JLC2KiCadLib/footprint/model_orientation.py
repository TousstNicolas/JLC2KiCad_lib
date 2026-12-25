"""
Find the orientation of a STEP model that is not the one that EasyEDA displays.

EasyEDA displays the OBJ model of the component, and gives the rotation that this model
needs. The STEP model of some components is another one, that is sometimes drawn in the
orientation of the footprint : with this rotation, the pin 1 or the cathode would be on
the wrong side. This is found by looking for the marks (dot, band, ...) of the OBJ model
on the top of the STEP one, with and without the rotation.

A mark is a face, that is described by its bounding rectangle (x1, y1, x2, y2). The
colors are not used, as they are not the same in the two models. The STEP models also
have the logo of EasyEDA on their top, that is not in the OBJ ones.
"""

from .model3d import get_bounds

# The marks are the faces that are in this part of the height, from the top
TOP_HEIGHT = 0.1
# Overlap (area of the intersection / area of the union) from which two marks are the
# same one
MIN_OVERLAP = 0.3
# Difference of overlap from which a mark gives the orientation. It is not the case of a
# symmetrical one.
OVERLAP_MARGIN = 0.2
# Same thing for the dimensions of the model, relative to them
SIZE_MARGIN = 0.03


def is_already_rotated(faces, displayed_faces, rotation):
    """
    Return if the model has the orientation of the footprint without the rotation, that
    is the one of the displayed model.

    The faces are lists of points (x, y, z). The answer is False if nothing shows that
    the rotation is wrong.
    """
    if not faces or not displayed_faces:
        return False

    displayed_size, displayed_marks = _get_marks(displayed_faces, rotation)
    size, marks = _get_marks(faces, rotation)
    fixed_size, fixed_marks = _get_marks(faces, "0,0,0")

    # Quarter turn of a component that is not a square
    improvement = _get_difference(size, displayed_size) - _get_difference(
        fixed_size, displayed_size
    )
    if abs(improvement) > SIZE_MARGIN * sum(displayed_size):
        return improvement > 0

    votes = 0
    for mark in displayed_marks:
        overlap = _get_best_overlap(mark, marks)
        fixed_overlap = _get_best_overlap(mark, fixed_marks)
        if (
            max(overlap, fixed_overlap) >= MIN_OVERLAP
            and abs(fixed_overlap - overlap) >= OVERLAP_MARGIN
        ):
            area = _get_area(mark)
            votes += area if fixed_overlap > overlap else -area
    return votes > 0


def _get_marks(faces, rotation):
    """
    Return the size (x, y, z) of the model, and the rectangles of the faces that are on
    its top, relative to its center.
    """
    bounds = [get_bounds(face, rotation) for face in faces]
    low = [min(coords) for coords in zip(*(low for low, _ in bounds))]
    high = [max(coords) for coords in zip(*(high for _, high in bounds))]
    size = [b - a for a, b in zip(low, high)]

    x, y = (low[0] + high[0]) / 2, (low[1] + high[1]) / 2
    top = high[2] - TOP_HEIGHT * size[2]
    marks = {
        (face_low[0] - x, face_low[1] - y, face_high[0] - x, face_high[1] - y)
        for face_low, face_high in bounds
        if face_low[2] >= top
    }
    return size, marks


def _get_difference(size, other_size):
    return sum(abs(a - b) for a, b in zip(size, other_size))


def _get_best_overlap(mark, marks):
    return max((_get_overlap(mark, other) for other in marks), default=0)


def _get_overlap(a, b):
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0
    intersection = width * height
    return intersection / (_get_area(a) + _get_area(b) - intersection)


def _get_area(mark):
    return (mark[2] - mark[0]) * (mark[3] - mark[1])
