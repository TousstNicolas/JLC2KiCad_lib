import logging
import os
import re
from math import cos, radians, sin

import requests
from KicadModTree import Model

from .. import helper

wrl_header = """#VRML V2.0 utf8
#created by JLC2KiCad_lib using the JLCPCB library
#for more info see https://github.com/TousstNicolas/JLC2KICAD_lib
"""


# Length (mm) that a pin needs to go through a 1.6mm board and to be soldered
PIN_LENGTH = 3
# Difference (mm) between the coordinates of the OBJ and STEP versions of a same model
SAME_MODEL_TOLERANCE = 0.05


def mil2mm(data):
    return float(data) / 3.937


def mm2mil(data):
    return float(data) * 3.937


def get_obj_model(component_uuid):
    """
    Download the OBJ model. Return its content, or None if it is not available.
    """
    content = _download(
        f"https://easyeda.com/analyzer/api/3dmodel/{component_uuid}",
        error="request error, no 3D model found",
    )
    return None if content is None else content.decode()


def get_step_model(component_uuid):
    """
    Download the STEP model. Return its content (bytes), or None if it is not available.
    """
    # `qAxj6KHrDKw4blvCG8QJPs7Y` is a constant in
    # https://modules.lceda.cn/smt-gl-engine/0.8.22.6032922c/smt-gl-engine.js
    # and points to the bucket containing the step files.
    return _download(
        f"https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{component_uuid}",
        error="request error, no Step model found",
    )


def _download(url, error):
    try:
        response = requests.get(
            url, headers={"User-Agent": helper.get_user_agent()}, timeout=60
        )
    except requests.RequestException:
        logging.exception(error)
        return None

    if response.status_code != requests.codes.ok:
        logging.error(error)
        return None

    return response.content


def get_obj_points(obj_model):
    """Return the vertices (x, y, z) of the OBJ model, in mm"""
    return [
        tuple(float(coord) for coord in line.split()[1:4])
        for line in (obj_model or "").splitlines()
        if line.startswith("v ")
    ]


def get_obj_faces(obj_model):
    """
    Return the faces of the OBJ model, as lists of points (x, y, z), in mm.

    They are made of all the triangles that follow the choice of a material.
    """
    points = get_obj_points(obj_model)
    faces = [[]]
    for line in (obj_model or "").splitlines():
        if line.startswith("usemtl"):
            faces.append([])
        elif line.startswith("f "):
            # 1//1 : the first number is the vertex
            faces[-1] += [points[int(i.split("/")[0]) - 1] for i in line.split()[1:]]
    return [face for face in faces if face]


def is_same_model(points, displayed_points):
    """Return if the two models have the same dimensions, and the same origin"""
    low, high = get_bounds(points)
    displayed_low, displayed_high = get_bounds(displayed_points)
    return all(
        abs(a - b) <= SAME_MODEL_TOLERANCE
        for a, b in zip(low + high, displayed_low + displayed_high)
    )


def get_model_origin(points, center, bottom, rotation, displayed_points=()):
    """
    Return the position (x, y, z) of the origin of the 3D model, in EasyEDA units.

    EasyEDA does not use the origin of the model, that can be anywhere : it places the
    center of the model at `center`, and its lowest point at the height `bottom`. The
    latter is negative for the through-hole components, whose pins go through the board.

    `points` are the ones of the model that is placed. `displayed_points` are the ones
    of the OBJ model : it is the one that EasyEDA displays, and that `bottom` is made
    for. The STEP model is sometimes another one, e.g. with much shorter pins.
    """
    if not points:
        logging.warning(
            "The dimensions of the 3D model are unknown, its position may be wrong"
        )
        return center[0], center[1], bottom

    low, high = get_bounds(points, rotation)
    if displayed_points and mil2mm(bottom) < -PIN_LENGTH:
        displayed_low, displayed_high = get_bounds(displayed_points, rotation)
        missing = (displayed_high[2] - displayed_low[2]) - (high[2] - low[2])
        if missing > 0:
            # Keep the top of the component at the same height, as long as the pins
            # still go through the board
            bottom = min(bottom + mm2mil(missing), mm2mil(-PIN_LENGTH))

    # The Y axis of the footprint is the opposite of the one of the model
    return (
        center[0] - mm2mil((low[0] + high[0]) / 2),
        center[1] + mm2mil((low[1] + high[1]) / 2),
        bottom - mm2mil(low[2]),
    )


def get_bounds(points, rotation="0,0,0"):
    """Return the lowest and highest coordinates of the points, once rotated"""
    # Rotate the model the same way as KiCad : around the X axis, then Y, then Z
    x, y, z = zip(*points)
    angle_x, angle_y, angle_z = (radians(float(axis)) for axis in rotation.split(","))
    y, z = _rotate(y, z, angle_x)
    z, x = _rotate(z, x, angle_y)
    x, y = _rotate(x, y, angle_z)
    return (min(x), min(y), min(z)), (max(x), max(y), max(z))


def _rotate(u, v, angle):
    """Rotate the points from the u axis to the v axis"""
    cos_a, sin_a = cos(angle), sin(angle)
    points = list(zip(u, v))
    return (
        [a * cos_a - b * sin_a for a, b in points],
        [a * sin_a + b * cos_a for a, b in points],
    )


def get_StepModel(
    component_uuid,
    footprint_info,
    kicad_mod,
    translationX,
    translationY,
    translationZ,
    rotation,
    step_model=None,
):
    """`step_model` is the content of the STEP model, if it is already downloaded"""
    logging.info("Creating STEP model ...")

    if step_model is None:
        step_model = get_step_model(component_uuid)
    if step_model is None:
        return

    ensure_footprint_lib_directories_exist(footprint_info)
    filename = (
        f"{footprint_info.output_dir}/"
        f"{footprint_info.footprint_lib}/"
        f"{footprint_info.model_dir}/"
        f"{footprint_info.footprint_name}.step"
    )
    with open(filename, "wb") as f:
        f.write(step_model)

    logging.info(f"STEP model created at {filename}")

    if footprint_info.model_base_variable:
        if footprint_info.model_base_variable.startswith("$"):
            path_name = (
                f'"{footprint_info.model_base_variable}/'
                f"{footprint_info.model_dir}/"
                f'{footprint_info.footprint_name}.step"'
            )
        else:
            path_name = (
                f'"$({footprint_info.model_base_variable})/'
                f"{footprint_info.model_dir}/"
                f'{footprint_info.footprint_name}.step"'
            )
    else:
        path_name = f"{footprint_info.model_dir}/{footprint_info.footprint_name}.step"

    translationX = (translationX - footprint_info.origin[0]) / 100
    translationY = -(translationY - footprint_info.origin[1]) / 100
    translationZ = float(translationZ) / 100

    kicad_mod.append(
        Model(
            filename=path_name,
            at=[translationX, translationY, translationZ],
            rotate=[-float(axis_rotation) for axis_rotation in rotation.split(",")],
        )
    )
    logging.info(f"added {path_name} to footprint")


def get_WrlModel(
    component_uuid,
    footprint_info,
    kicad_mod,
    translationX,
    translationY,
    translationZ,
    rotation,
    obj_model=None,
):
    """`obj_model` is the content of the OBJ model, if it is already downloaded"""
    logging.info("Creating WRL model ...")

    text = obj_model or get_obj_model(component_uuid)
    if text is None:
        return ()

    wrl_content = wrl_header

    # get material list
    pattern = "newmtl .*?endmtl"
    matchs = re.findall(pattern=pattern, string=text, flags=re.DOTALL)

    materials = {}
    for match in matchs:
        material = {}
        material_id = ""
        for value in match.split("\n"):
            if value[0:6] == "newmtl":
                material_id = value.split(" ")[1]
            elif value[0:2] == "Ka":
                material["ambientColor"] = value.split(" ")[1:]
            elif value[0:2] == "Kd":
                material["diffuseColor"] = value.split(" ")[1:]
            elif value[0:2] == "Ks":
                material["specularColor"] = value.split(" ")[1:]
            elif value[0] == "d":
                material["transparency"] = value.split(" ")[1]

        materials[material_id] = material

    # get vertices list
    pattern = "v (.*?)\n"
    matchs = re.findall(pattern=pattern, string=text, flags=re.DOTALL)

    vertices = []
    for vertice in matchs:
        vertices.append(
            " ".join(
                [str(round(float(coord) / 2.54, 4)) for coord in vertice.split(" ")]
            )
        )

    # get shape list
    shapes = text.split("usemtl")[1:]
    for shape in shapes:
        lines = shape.split("\n")
        material = materials[lines[0].replace(" ", "")]
        index_counter = 0
        link_dict = {}
        coordIndex = []
        points = []
        for line in lines[1:]:
            if len(line) > 0:
                face = [int(index) for index in line.replace("//", "").split(" ")[1:]]
                face_index = []
                for index in face:
                    if index not in link_dict:
                        link_dict[index] = index_counter
                        face_index.append(str(index_counter))
                        points.append(vertices[index - 1])
                        index_counter += 1
                    else:
                        face_index.append(str(link_dict[index]))
                face_index.append("-1")
                coordIndex.append(",".join(face_index) + ",")
        points.insert(-1, points[-1])

        shape_str = f"""
Shape{{
	appearance Appearance {{
		material  Material 	{{ 
			diffuseColor {" ".join(material["diffuseColor"])} 
			specularColor {" ".join(material["specularColor"])}
			ambientIntensity 0.2
			transparency {material["transparency"]}
			shininess 0.5
		}}
	}}
	geometry IndexedFaceSet {{
		ccw TRUE 
		solid FALSE
		coord DEF co Coordinate {{
			point [
				{(", ").join(points)}
			]
		}}
		coordIndex [
			{"".join(coordIndex)}
		]
	}}
}}"""

        wrl_content += shape_str

    ensure_footprint_lib_directories_exist(footprint_info)

    filename = (
        f"{footprint_info.output_dir}/"
        f"{footprint_info.footprint_lib}/"
        f"{footprint_info.model_dir}/"
        f"{footprint_info.footprint_name}.wrl"
    )
    with open(filename, "w") as f:
        f.write(wrl_content)

    if footprint_info.model_base_variable:
        if footprint_info.model_base_variable.startswith("$"):
            path_name = (
                f'"{footprint_info.model_base_variable}/'
                f"{footprint_info.model_dir}/"
                f'{footprint_info.footprint_name}.wrl"'
            )
        else:
            path_name = (
                f'"$({footprint_info.model_base_variable})/'
                f"{footprint_info.model_dir}/"
                f'{footprint_info.footprint_name}.wrl"'
            )
    else:
        path_name = f"{footprint_info.model_dir}/{footprint_info.footprint_name}.wrl"

    translationX = (translationX - footprint_info.origin[0]) / 100
    translationY = -(translationY - footprint_info.origin[1]) / 100
    translationZ = float(translationZ) / 100

    # Check if a model has already been added to the footprint to prevent duplicates
    if any(isinstance(child, Model) for child in kicad_mod.getAllChilds()):
        logging.info("WRL model created at {filename}")
        logging.info(
            "WRL model was not added to the footprint to prevent duplicates with STEP "
            "model"
        )
    else:
        kicad_mod.append(
            Model(
                filename=path_name,
                at=[translationX, translationY, translationZ],
                rotate=[-float(axis_rotation) for axis_rotation in rotation.split(",")],
            )
        )
        logging.info(f"added {path_name} to footprint")


def ensure_footprint_lib_directories_exist(footprint_info):
    if not os.path.exists(
        f"{footprint_info.output_dir}/{footprint_info.footprint_lib}"
    ):
        os.makedirs(f"{footprint_info.output_dir}/{footprint_info.footprint_lib}")

    if not os.path.exists(
        f"{footprint_info.output_dir}/{footprint_info.footprint_lib}/{footprint_info.model_dir}"
    ):
        os.makedirs(
            f"{footprint_info.output_dir}/{footprint_info.footprint_lib}/{footprint_info.model_dir}"
        )
