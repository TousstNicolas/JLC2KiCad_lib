"""
Unit tests for the orientation of the STEP models
(`JLC2KiCadLib.footprint.model_orientation`).

The models are made of flat faces, (x1, y1, x2, y2, z) in mm.
"""

import pytest

from JLC2KiCadLib.footprint.model_orientation import is_already_rotated


def face(x1, y1, x2, y2, z=1.0):
    return [(x1, y1, z), (x2, y1, z), (x2, y2, z), (x1, y2, z)]


def turn(faces, angle):
    """Turn the faces counterclockwise"""
    for _ in range(angle // 90):
        faces = [[(-y, x, z) for x, y, z in points] for points in faces]
    return faces


def body(x, y):
    """Bottom and top of a component that is centered on the origin"""
    return [face(-x, -y, x, y, 0), face(-x, -y, x, y)]


# The dimensions are the ones of the real components
QFN = [*body(2.5, 2.5), face(-2.15, 1.65, -1.65, 2.15)]  # C2802072
SOD = [*body(1.85, 0.8), face(0.94, -0.66, 1.12, 0.66)]  # C82544
CAPACITOR = [*body(3.3, 3.5), face(-3, -1.57, 3, 3)]  # C3345
TEXT = [
    face(-0.97, -0.15, -0.46, 0.15),
    face(-0.4, -0.15, -0.16, 0.15),
    face(-0.11, -0.15, 0.7, 0.15),
]
LOGO = [
    face(1.03, 1.86, 1.49, 2.2),
    face(1.28, 2.06, 1.38, 2.15),
    face(1.63, 2.07, 1.71, 2.17),
    face(1.89, 2.07, 1.98, 2.17),
]


class TestIsAlreadyRotated:
    @pytest.mark.parametrize("angle", [90, 180, 270])
    @pytest.mark.parametrize("model", [QFN, SOD], ids=["dot", "band"])
    def test_mark(self, model, angle):
        rotation = f"0,0,{angle}"
        assert is_already_rotated(turn(model, angle), model, rotation)
        assert not is_already_rotated(model, model, rotation)

    def test_no_rotation(self):
        # whatever the model is, there is nothing to choose
        assert not is_already_rotated(turn(SOD, 180), SOD, "0,0,0")

    def test_similar_dot(self):
        # C2802072 : the dot of the STEP model is not exactly at the same place, and
        # the logo is in the opposite corner
        model = [*body(2.51, 2.51), face(-2.27, -2.08, -1.86, -1.67), *LOGO]
        assert is_already_rotated(model, QFN, "0,0,90")

    def test_similar_band(self):
        # C82544 : there is a text on the OBJ model
        model = [*body(1.85, 0.8), face(-1.05, -0.73, -0.83, 0.73)]
        assert is_already_rotated(model, SOD + TEXT, "0,0,180")

    def test_logo_is_not_a_mark(self):
        # it goes where the dot is without the rotation
        model = QFN + LOGO
        assert not is_already_rotated(model, QFN, "0,0,180")

    def test_letters_that_are_slightly_better_without_the_rotation(self):
        # C470892
        displayed = [*body(1, 1.05), face(0.17, -0.11, 0.6, 0.09)]
        letters = [face(0.13, -0.14, 0.3, 0.12), face(-0.42, -0.14, -0.24, 0.12)]
        model = body(1, 1.05) + letters
        assert not is_already_rotated(model, displayed, "0,0,180")

    def test_only_the_top_is_used(self):
        # the shape of the bottom is not reliable
        pad = face(-2, -2, 1, 1, 0)
        displayed = [*body(2.5, 2.5), pad]
        assert not is_already_rotated(turn(displayed, 180), displayed, "0,0,180")

    def test_symmetrical_component(self):
        assert not is_already_rotated(body(1, 0.5), body(1.1, 0.5), "0,0,180")

    @pytest.mark.parametrize("angle", [90, 270])
    def test_dimensions(self, angle):
        # Without any mark : the length has to be in the right direction
        rotation = f"0,0,{angle}"
        assert is_already_rotated(body(0.5, 1), body(1, 0.5), rotation)
        assert not is_already_rotated(body(1, 0.5), body(1, 0.5), rotation)

    def test_dimensions_of_a_model_with_other_leads(self):
        # C3345 : the leads are longer than the ones of the OBJ model
        model = [*body(3.9, 3.3), face(-0.88, -2.65, 2.65, 2.65)]
        assert is_already_rotated(model, CAPACITOR, "0,0,270")
        assert not is_already_rotated(turn(model, 90), CAPACITOR, "0,0,270")

    @pytest.mark.parametrize("models", [([], QFN), (QFN, []), ([], [])])
    def test_unknown_model(self, models):
        assert not is_already_rotated(*models, "0,0,90")

    def test_flat_model(self):
        flat = [face(-1, -1, 1, 1)]
        assert not is_already_rotated(flat, flat, "0,0,90")

    def test_model_with_another_origin(self):
        moved = [
            [(x + 5, y - 3, z + 1) for x, y, z in points] for points in turn(SOD, 180)
        ]
        assert is_already_rotated(moved, SOD, "0,0,180")

    def test_model_that_is_not_upright(self):
        # The top of the displayed model is on its Y axis
        displayed = [[(x, z, -y) for x, y, z in points] for points in SOD]
        assert is_already_rotated(SOD, displayed, "90,0,0")
        assert not is_already_rotated(displayed, displayed, "90,0,0")
