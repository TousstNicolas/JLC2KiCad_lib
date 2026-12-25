"""
Unit tests for 3D model generation (`JLC2KiCadLib.footprint.model3d`).

These tests mock all network calls (`requests.get`) so they run offline and
deterministically, exercising the STEP/WRL download+conversion logic and its
error branches directly.
"""

import itertools
import json
from unittest.mock import MagicMock, patch

import pytest
import requests
from KicadModTree import Footprint, Model

from JLC2KiCadLib.footprint.footprint import FootprintInfo
from JLC2KiCadLib.footprint.footprint_handlers import get_outline_center, h_SVGNODE
from JLC2KiCadLib.footprint.model3d import (
    ensure_footprint_lib_directories_exist,
    get_model_origin,
    get_obj_faces,
    get_obj_model,
    get_obj_points,
    get_step_model,
    get_StepModel,
    get_WrlModel,
    is_same_model,
)

# A minimal but well-formed EasyEDA 3D model response: one material and one
# triangular face, sufficient to exercise material/vertex/shape parsing in
# get_WrlModel.
SAMPLE_WRL_SOURCE = """newmtl mat0
Ka 0.2 0.2 0.2
Kd 0.8 0.8 0.8
Ks 0.1 0.1 0.1
d 1
endmtl
v 0.0 0.0 0.0
v 1.0 0.0 0.0
v 0.0 1.0 0.0
usemtl mat0
f 1 2 3
"""

# Two triangular faces sharing an edge (vertices 1 and 2 reused): exercises
# the "vertex index already seen" branch of the WRL face-index deduplication.
SAMPLE_WRL_SOURCE_SHARED_VERTICES = """newmtl mat0
Ka 0.2 0.2 0.2
Kd 0.8 0.8 0.8
Ks 0.1 0.1 0.1
d 1
endmtl
v 0.0 0.0 0.0
v 1.0 0.0 0.0
v 0.0 1.0 0.0
v 1.0 1.0 0.0
usemtl mat0
f 1 2 3
f 2 4 3
"""


def new_footprint_info(tmp_path, model_base_variable="") -> FootprintInfo:
    return FootprintInfo(
        footprint_name="test_footprint",
        output_dir=str(tmp_path),
        footprint_lib="footprint",
        model_dir="packages3d",
        model_base_variable=model_base_variable,
        origin=(0, 0),
    )


class TestEnsureFootprintLibDirectoriesExist:
    def test_creates_missing_directories(self, tmp_path):
        info = new_footprint_info(tmp_path)

        ensure_footprint_lib_directories_exist(info)

        assert (tmp_path / "footprint").is_dir()
        assert (tmp_path / "footprint" / "packages3d").is_dir()

    def test_is_idempotent_when_directories_already_exist(self, tmp_path):
        info = new_footprint_info(tmp_path)

        ensure_footprint_lib_directories_exist(info)
        ensure_footprint_lib_directories_exist(info)  # should not raise

        assert (tmp_path / "footprint" / "packages3d").is_dir()


class TestGetStepModel:
    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_downloads_and_appends_model_on_success(self, mock_get, tmp_path):
        mock_get.return_value = MagicMock(status_code=200, content=b"fake-step-data")
        info = new_footprint_info(tmp_path)
        footprint = Footprint("test")

        get_StepModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=100,
            translationY=200,
            translationZ=50,
            rotation="0,0,90",
        )

        step_file = tmp_path / "footprint" / "packages3d" / "test_footprint.step"
        assert step_file.is_file()
        assert step_file.read_bytes() == b"fake-step-data"

        models = [
            child for child in footprint.getAllChilds() if isinstance(child, Model)
        ]
        assert len(models) == 1
        assert models[0].filename == "packages3d/test_footprint.step"

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_http_error_skips_model_creation(self, mock_get, tmp_path, caplog):
        mock_get.return_value = MagicMock(status_code=404, content=b"")
        info = new_footprint_info(tmp_path)
        footprint = Footprint("test")

        with caplog.at_level("ERROR"):
            get_StepModel(
                component_uuid="uuid-1",
                footprint_info=info,
                kicad_mod=footprint,
                translationX=0,
                translationY=0,
                translationZ=0,
                rotation="0,0,0",
            )

        assert "no Step model found" in caplog.text
        step_file = tmp_path / "footprint" / "packages3d" / "test_footprint.step"
        assert not step_file.exists()
        assert list(footprint.getAllChilds()) == []

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_uses_model_base_variable_with_dollar_prefix(self, mock_get, tmp_path):
        mock_get.return_value = MagicMock(status_code=200, content=b"data")
        info = new_footprint_info(tmp_path, model_base_variable="${KICAD_3RD_PARTY}")
        footprint = Footprint("test")

        get_StepModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=0,
            translationY=0,
            translationZ=0,
            rotation="0,0,0",
        )

        models = list(footprint.getAllChilds())
        assert (
            models[0].filename
        ) == '"${KICAD_3RD_PARTY}/packages3d/test_footprint.step"'

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_uses_model_base_variable_without_dollar_prefix(self, mock_get, tmp_path):
        mock_get.return_value = MagicMock(status_code=200, content=b"data")
        info = new_footprint_info(tmp_path, model_base_variable="KICAD_3RD_PARTY")
        footprint = Footprint("test")

        get_StepModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=0,
            translationY=0,
            translationZ=0,
            rotation="0,0,0",
        )

        models = list(footprint.getAllChilds())
        assert (
            models[0].filename
        ) == '"$(KICAD_3RD_PARTY)/packages3d/test_footprint.step"'


class TestGetWrlModel:
    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_downloads_and_converts_model_on_success(self, mock_get, tmp_path):
        mock_get.return_value = MagicMock(
            status_code=200, content=SAMPLE_WRL_SOURCE.encode()
        )
        info = new_footprint_info(tmp_path)
        footprint = Footprint("test")

        get_WrlModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=0,
            translationY=0,
            translationZ=0,
            rotation="0,0,0",
        )

        wrl_file = tmp_path / "footprint" / "packages3d" / "test_footprint.wrl"
        assert wrl_file.is_file()
        content = wrl_file.read_text()
        assert content.startswith("#VRML V2.0 utf8")
        assert "IndexedFaceSet" in content
        assert "diffuseColor 0.8 0.8 0.8" in content

        models = [
            child for child in footprint.getAllChilds() if isinstance(child, Model)
        ]
        assert len(models) == 1
        assert models[0].filename == "packages3d/test_footprint.wrl"

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_reused_vertex_indices_across_faces_are_deduplicated(
        self, mock_get, tmp_path
    ):
        mock_get.return_value = MagicMock(
            status_code=200, content=SAMPLE_WRL_SOURCE_SHARED_VERTICES.encode()
        )
        info = new_footprint_info(tmp_path)
        footprint = Footprint("test")

        get_WrlModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=0,
            translationY=0,
            translationZ=0,
            rotation="0,0,0",
        )

        wrl_file = tmp_path / "footprint" / "packages3d" / "test_footprint.wrl"
        content = wrl_file.read_text()
        # 4 unique vertices should be emitted only once each in the point
        # list, even though 2 of them are referenced by both faces.
        assert content.count("coordIndex") == 1

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_uses_model_base_variable_with_dollar_prefix(self, mock_get, tmp_path):
        mock_get.return_value = MagicMock(
            status_code=200, content=SAMPLE_WRL_SOURCE.encode()
        )
        info = new_footprint_info(tmp_path, model_base_variable="${KICAD_3RD_PARTY}")
        footprint = Footprint("test")

        get_WrlModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=0,
            translationY=0,
            translationZ=0,
            rotation="0,0,0",
        )

        models = list(footprint.getAllChilds())
        assert models[0].filename == (
            '"${KICAD_3RD_PARTY}/packages3d/test_footprint.wrl"'
        )

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_uses_model_base_variable_without_dollar_prefix(self, mock_get, tmp_path):
        mock_get.return_value = MagicMock(
            status_code=200, content=SAMPLE_WRL_SOURCE.encode()
        )
        info = new_footprint_info(tmp_path, model_base_variable="KICAD_3RD_PARTY")
        footprint = Footprint("test")

        get_WrlModel(
            component_uuid="uuid-1",
            footprint_info=info,
            kicad_mod=footprint,
            translationX=0,
            translationY=0,
            translationZ=0,
            rotation="0,0,0",
        )

        models = list(footprint.getAllChilds())
        assert models[0].filename == (
            '"$(KICAD_3RD_PARTY)/packages3d/test_footprint.wrl"'
        )

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_http_error_skips_model_creation(self, mock_get, tmp_path, caplog):
        mock_get.return_value = MagicMock(status_code=500, content=b"")
        info = new_footprint_info(tmp_path)
        footprint = Footprint("test")

        with caplog.at_level("ERROR"):
            result = get_WrlModel(
                component_uuid="uuid-1",
                footprint_info=info,
                kicad_mod=footprint,
                translationX=0,
                translationY=0,
                translationZ=0,
                rotation="0,0,0",
            )

        assert result == ()
        assert "no 3D model found" in caplog.text
        wrl_file = tmp_path / "footprint" / "packages3d" / "test_footprint.wrl"
        assert not wrl_file.exists()

    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_wrl_model_not_added_if_step_model_already_present(
        self, mock_get, tmp_path, caplog
    ):
        # Simulate STEP model already having been added to the footprint
        # (i.e. both STEP and WRL requested): WRL file should still be
        # written to disk, but not appended as a second 3D model reference.
        mock_get.return_value = MagicMock(
            status_code=200, content=SAMPLE_WRL_SOURCE.encode()
        )
        info = new_footprint_info(tmp_path)
        footprint = Footprint("test")
        footprint.append(Model(filename="packages3d/test_footprint.step"))

        with caplog.at_level("INFO"):
            get_WrlModel(
                component_uuid="uuid-1",
                footprint_info=info,
                kicad_mod=footprint,
                translationX=0,
                translationY=0,
                translationZ=0,
                rotation="0,0,0",
            )

        wrl_file = tmp_path / "footprint" / "packages3d" / "test_footprint.wrl"
        assert wrl_file.is_file()

        models = [
            child for child in footprint.getAllChilds() if isinstance(child, Model)
        ]
        assert len(models) == 1  # still just the STEP model
        assert "prevent duplicates" in caplog.text


def box(min_corner, max_corner):
    """Corners of a box, in mm"""
    return list(itertools.product(*zip(min_corner, max_corner)))


def obj_box(min_corner, max_corner):
    """OBJ model of a box, in mm"""
    return "".join(f"v {x} {y} {z}\n" for x, y, z in box(min_corner, max_corner))


def step_box(min_corner, max_corner):
    """STEP model that has the same dimensions as a box, in mm"""
    points = box(min_corner, max_corner)
    lines = ["#1 = ( LENGTH_UNIT ( ) SI_UNIT ( .MILLI., .METRE. ) ) ;"]
    for i, (x, y, z) in enumerate(points):
        lines.append(f"#{10 + i} = CARTESIAN_POINT ( 'NONE', ( {x}, {y}, {z} ) ) ;")
        lines.append(f"#{20 + i} = VERTEX_POINT ( 'NONE', #{10 + i} ) ;")
    for i in range(0, len(points), 2):
        lines.append(
            f"#{30 + i} = EDGE_CURVE ( 'NONE', #{20 + i}, #{21 + i}, #99, .T. ) ;"
        )
    return "\n".join(lines)


def step_faces(*faces):
    """STEP model with flat faces, that are lists of points"""
    lines = [step_box((0, 0, 0), (0, 0, 0)).split("\n")[0]]
    for i, points in enumerate(faces, start=1):
        n = 1000 * i
        for j, (x, y, z) in enumerate(points):
            lines += [
                f"#{n + j} = CARTESIAN_POINT ( 'NONE', ( {x}, {y}, {z} ) ) ;",
                f"#{n + 100 + j} = VERTEX_POINT ( 'NONE', #{n + j} ) ;",
                f"#{n + 200 + j} = EDGE_CURVE ( 'NONE', #{n + 100 + j}, "
                f"#{n + 100 + (j + 1) % len(points)}, #99, .T. ) ;",
                f"#{n + 300 + j} = ORIENTED_EDGE ( 'NONE', *, *, "
                f"#{n + 200 + j}, .T. ) ;",
            ]
        edges = ", ".join(f"#{n + 300 + j}" for j in range(len(points)))
        lines += [
            f"#{n + 400} = EDGE_LOOP ( 'NONE', ( {edges} ) ) ;",
            f"#{n + 401} = FACE_OUTER_BOUND ( 'NONE', #{n + 400}, .T. ) ;",
            f"#{n + 402} = ADVANCED_FACE ( 'NONE', ( #{n + 401} ), #98, .F. ) ;",
        ]
    return "\n".join(lines)


def mm(value):
    """Convert mm to EasyEDA units"""
    return value * 3.937


class TestGetModelOrigin:
    def origin(self, points, bottom=0, rotation="0,0,0", displayed_points=()):
        """Position of the origin for a component centered on (0, 0), in mm"""
        position = get_model_origin(
            points, (0, 0), mm(bottom), rotation, displayed_points
        )
        return pytest.approx([coord / 3.937 for coord in position], abs=1e-6)

    def test_centered_model(self):
        assert self.origin(box((-1, -2, 0), (1, 2, 3))) == [0, 0, 0]

    def test_model_is_centered_from_its_dimensions(self):
        # Y goes down in EasyEDA
        assert self.origin(box((0, 1, 0), (4, 9, 3))) == [-2, 5, 0]

    def test_smd_component_is_on_the_board(self):
        assert self.origin(box((-1, -1, -0.8), (1, 1, 0.8))) == [0, 0, 0.8]

    @pytest.mark.parametrize("lowest, expected", [(-3.5, 0), (-7, 3.5), (0, -3.5)])
    def test_pins_of_through_hole_component_go_through_the_board(
        self, lowest, expected
    ):
        # wherever the origin of the model is, the pins end 3.5mm under the surface
        model = box((-1, -1, lowest), (1, 1, lowest + 10))
        assert self.origin(model, bottom=-3.5) == [0, 0, expected]

    @pytest.mark.parametrize(
        "rotation, expected",
        [
            ("0,0,90", [2, 1, -5]),
            ("0,0,180", [1, -2, -5]),
            ("0,0,270", [-2, -1, -5]),
            ("90,0,0", [-1, -5.5, 0]),
            ("0,90,0", [-5.5, 2, 2]),
            # X first, then Z
            ("90,0,90", [-5.5, 1, 0]),
        ],
    )
    def test_rotated_model(self, rotation, expected):
        assert self.origin(box((0, 0, 5), (2, 4, 6)), rotation=rotation) == expected

    def test_position_of_the_component(self):
        origin = get_model_origin(box((0, 0, 0), (2, 2, 2)), (4000, 3000), 0, "0,0,0")
        assert origin == pytest.approx((4000 - mm(1), 3000 + mm(1), 0))

    def test_unknown_dimensions(self, caplog):
        assert get_model_origin([], (1, 2), 3, "0,0,90") == (1, 2, 3)
        assert "position may be wrong" in caplog.text

    @pytest.mark.parametrize(
        "bottom, height, expected",
        [
            # The top of the component stays at the same height : C49420321
            (-20, 13.8, -3),
            (-20, 20, -9.2),
            # The pins have to go through the board
            (-5, 18.5, -3),
            (-4, 21, -3),
            # Already short, or SMD component
            (-2.5, 10, -2.5),
            (0, 1, 0),
            # The model is higher than the displayed one
            (-5, 40, -5),
        ],
    )
    def test_shorter_pins_than_the_displayed_model(self, bottom, height, expected):
        displayed_height = {-20: 30.8, -5: 24, -4: 24}.get(bottom, 11)
        # the lowest point of the model is its origin
        assert self.origin(
            box((-1, -1, 0), (1, 1, height)),
            bottom,
            displayed_points=box((-1, -1, -7), (1, 1, displayed_height - 7)),
        ) == [0, 0, expected]


class TestIsSameModel:
    MODEL = box((-1, -1, 0), (1, 1, 3))

    @pytest.mark.parametrize(
        "model, expected",
        [
            (MODEL, True),
            (box((-1.01, -1, 0), (1, 1.01, 3.02)), True),
            (box((0, -1, 0), (2, 1, 3)), False),  # other origin
            (box((-1, -1, 0), (1, 1, 3.1)), False),  # other dimensions
        ],
    )
    def test_is_same_model(self, model, expected):
        assert is_same_model(model, self.MODEL) is expected


class TestGetObjFaces:
    @pytest.mark.parametrize("obj_model", [None, "", "newmtl 1\nendmtl\n"])
    def test_no_faces(self, obj_model):
        assert get_obj_faces(obj_model) == []

    def test_a_face_is_the_triangles_of_a_material(self):
        obj_model = (
            "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 1 1 0\nv 0 0 1\n"
            "usemtl 1\nf 1//1 2//1 3//1 \nf 2//1 4//1 3//1 \n"
            "usemtl 2\nusemtl 1\nf 1 2 5\n"
        )
        a, b, c, d, e = get_obj_points(obj_model)
        assert get_obj_faces(obj_model) == [[a, b, c, b, d, c], [a, b, e]]


class TestGetObjPoints:
    @pytest.mark.parametrize("obj_model", [None, "", "newmtl 1\nendmtl\n"])
    def test_no_vertices(self, obj_model):
        assert get_obj_points(obj_model) == []

    def test_vertices(self):
        assert get_obj_points("vn 1 1 1\nv 1 -2.5 3e-1\nf 1//1 \n") == [(1, -2.5, 0.3)]


class TestGetOutlineCenter:
    def test_outline_is_used_instead_of_c_origin(self):
        # c_origin is far from the footprint, like the one of C20526
        data = {
            "attrs": {"c_origin": "608.0,-319.99"},
            "childNodes": [
                {"attrs": {"points": "3990 2990 3995 3000"}},
                {"attrs": {"points": "4000 3010 4010 3005 "}},
            ],
        }
        assert get_outline_center(data) == (4000, 3000)

    @pytest.mark.parametrize(
        "outline",
        [
            {},
            {"childNodes": None},
            {"childNodes": []},
            {"childNodes": [{"attrs": {}}]},
        ],
    )
    def test_c_origin_is_used_without_outline(self, outline):
        data = {"attrs": {"c_origin": "4033,3028.133"}, **outline}
        assert get_outline_center(data) == (4033, 3028.133)


class TestGetObjModel:
    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_connection_error(self, mock_get, caplog):
        mock_get.side_effect = requests.ConnectionError
        assert get_obj_model("uuid-1") is None
        assert "no 3D model found" in caplog.text


class TestGetStepModelContent:
    @patch("JLC2KiCadLib.footprint.model3d.requests.get")
    def test_connection_error(self, mock_get, caplog):
        mock_get.side_effect = requests.ConnectionError
        assert get_step_model("uuid-1") is None
        assert "no Step model found" in caplog.text


class TestSvgNode:
    # dimensions of the model of C91145 (TF card socket)
    DIMENSIONS = (-8.052, -4.4, -0.747), (8.048, 10.603, 1.803)
    OBJ_MODEL = obj_box(*DIMENSIONS) + SAMPLE_WRL_SOURCE
    DATA = {
        "attrs": {
            "uuid": "uuid-1",
            "c_origin": "4033,3028.133",
            "c_rotation": "0,0,0",
            "z": "-2.3622",
        },
        "childNodes": [
            {"attrs": {"points": "4001.307 2998.6 4064.693 2998.6 4064.693 3057.666"}}
        ],
    }

    @pytest.fixture
    def run(self, tmp_path):
        def run(
            models,
            obj_status=200,
            step_status=200,
            step_model="step",
            obj_model=None,
            rotation="0,0,0",
        ):
            def get(url, **kwargs):
                run.urls.append(url)
                if "3dmodel" in url:
                    content = (obj_model or self.OBJ_MODEL).encode()
                    return MagicMock(status_code=obj_status, content=content)
                return MagicMock(status_code=step_status, content=step_model.encode())

            run.urls = []
            attrs = {**self.DATA["attrs"], "c_rotation": rotation}
            data = {**self.DATA, "attrs": attrs}
            info = new_footprint_info(tmp_path)
            info.models = models
            info.origin = (4033, 3019.57)
            footprint = Footprint("test")
            with patch("JLC2KiCadLib.footprint.model3d.requests.get", side_effect=get):
                h_SVGNODE([json.dumps(data)], footprint, info)
            run.rotations = [m.rotate.z for m in footprint.getAllChilds()]
            return [
                # KicadModTree uses inches
                [round(coord * 25.4, 2) for coord in (m.at.x, m.at.y, m.at.z)]
                for m in footprint.getAllChilds()
            ]

        return run

    @pytest.mark.parametrize("models", ["STEP", ["STEP"], ["WRL"], ["STEP", "WRL"]])
    def test_model_is_aligned_with_the_footprint(self, run, models):
        assert run(models) == [[0, -5.28, 0.15]]
        # each model is only downloaded once
        assert len(run.urls) == len(set(run.urls))

    def test_dimensions_of_the_step_model_are_used(self, run, caplog):
        # same model, but its origin is moved by (1, 2, 3)
        moved = step_box((-7.052, -2.4, 2.253), (9.048, 12.603, 4.803))
        assert run(["STEP"], step_model=moved) == [[-1, -7.28, -2.85]]
        assert "check its orientation" in caplog.text

    @pytest.mark.parametrize("models", [["WRL"], ["STEP", "WRL"]])
    def test_dimensions_of_the_obj_model_are_used_for_the_wrl_model(self, run, models):
        moved = step_box((-7.052, -2.4, 2.253), (9.048, 12.603, 4.803))
        result = run(models, step_status=404, step_model=moved)
        assert result == [[0, -5.28, 0.15]]

    def test_step_model_is_placed_without_obj_model(self, run, caplog):
        step_model = step_box(*self.DIMENSIONS)
        result = run(["STEP"], obj_status=404, step_model=step_model)
        assert result == [[0, -5.28, 0.15]]
        assert "position may be wrong" not in caplog.text

    def test_step_model_is_added_with_unknown_dimensions(self, run, caplog):
        assert run(["STEP"], obj_status=404) == [[0, -2.18, -0.6]]
        assert "position may be wrong" in caplog.text

    def test_missing_step_model(self, run):
        assert run(["STEP"], step_status=404) == []
        assert len(run.urls) == 2

    @pytest.mark.parametrize("models", ["", []])
    def test_nothing_is_downloaded_without_model(self, run, models):
        assert run(models) == []
        assert run.urls == []

    @pytest.mark.parametrize(
        "band, expected_rotation, expected_position",
        [
            # The band is at the same place as on the OBJ model
            ((3, -1, 3.5, 1), -180, [0.13, -2.18, -0.6]),
            # On the other side : the STEP model does not need the rotation. Its center
            # is on the other side of the origin.
            ((-3.5, -1, -3, 1), 0, [-0.13, -2.18, -0.6]),
        ],
    )
    def test_orientation_of_the_step_model(
        self, run, caplog, band, expected_rotation, expected_position
    ):
        x1, y1, x2, y2 = band
        step_model = step_faces(
            box((-4, -2, 0), (4.26, 2, 0)),
            box((-4, -2, 1), (4.26, 2, 1)),
            box((x1, y1, 1), (x2, y2, 1)),
        )
        obj_model = "".join(
            obj_box(*corners) + f"usemtl 1\nf {i + 1} {i + 4} {i + 8}\n"
            for i, corners in (
                (0, ((-4, -2, 0), (4, 2, 0))),
                (8, ((-4, -2, 1), (4, 2, 1))),
                (16, ((3, -1, 1), (3.5, 1, 1))),
            )
        )
        models = {"step_model": step_model, "obj_model": obj_model}
        assert run(["STEP"], rotation="0,0,180", **models) == [expected_position]
        assert run.rotations == [expected_rotation]
        assert "check its orientation" in caplog.text

    def test_rotation_of_the_same_step_model(self, run, caplog):
        run(["STEP"], step_model=step_box(*self.DIMENSIONS), rotation="0,0,90")
        assert run.rotations == [-90]
        assert "check its orientation" not in caplog.text
