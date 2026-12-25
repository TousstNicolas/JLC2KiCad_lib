import json
import logging
import os
from dataclasses import dataclass, field

import requests
from KicadModTree import Footprint, KicadFileHandler, Pad, Text, Translation

from .. import helper
from .courtyard import Courtyard, get_clearance
from .footprint_handlers import handlers, mil2mm


class FootprintFileHandler(KicadFileHandler):
    """
    KicadFileHandler that only draws the outline of the polygons on Cmts.User.

    These are the component body and its pins, which would hide what is under them if
    they were filled. Polygons on the other layers (copper, mask, silkscreen...) are
    left untouched.
    """

    def _serialize_Polygon(self, node):
        sexpr = super()._serialize_Polygon(node)
        if node.layer == "Cmts.User":
            # Do not use "hatch" here : KiCad 9 and older fail to open the footprint
            sexpr.append(["fill", "none"])
        return sexpr


@dataclass
class FootprintInfo:
    footprint_name: str = ""
    output_dir: str = ""
    footprint_lib: str = ""
    model_base_variable: str = ""
    model_dir: str = ""
    origin: tuple = (0, 0)
    models: str = ""
    # shapes that define the courtyard
    courtyard: Courtyard = field(default_factory=Courtyard)


def create_footprint(
    footprint_component_uuid,
    component_id,
    footprint_lib,
    output_dir,
    model_base_variable,
    model_dir,
    skip_existing,
    models,
):
    logging.info("Creating footprint ...")

    (
        footprint_name,
        datasheet_link,
        footprint_shape,
        translation,
        prefix,
    ) = get_footprint_info(footprint_component_uuid)

    if skip_existing and os.path.isfile(
        os.path.join(output_dir, footprint_lib, footprint_name + ".kicad_mod")
    ):
        logging.info(f"Footprint {footprint_name} already exists, skipping.")
        return f"{footprint_lib}:{footprint_name}", datasheet_link

    # init kicad footprint
    kicad_mod = Footprint(f'"{footprint_name}"')
    kicad_mod.setDescription(f"{footprint_name} footprint")  # TODO Set real description
    kicad_mod.setTags(f"{footprint_name} footprint {component_id}")

    footprint_info = FootprintInfo(
        footprint_name=footprint_name,
        output_dir=output_dir,
        footprint_lib=footprint_lib,
        model_base_variable=model_base_variable,
        model_dir=model_dir,
        origin=translation,
        models=models,
        courtyard=Courtyard(get_clearance(footprint_name, prefix)),
    )

    # for each line in data : use the appropriate handler
    for line in footprint_shape:
        args = [i for i in line.split("~")]  # split and remove empty string in list
        model = args[0]
        logging.debug(args)
        if model not in handlers:
            logging.warning(f"footprint : model not in handler :  {model}")
        else:
            handlers.get(model)(args[1:], kicad_mod, footprint_info)

    if any(
        isinstance(child, Pad) and child.type == Pad.TYPE_THT
        for child in kicad_mod.getAllChilds()
    ):
        kicad_mod.setAttribute("through_hole")
    else:
        kicad_mod.setAttribute("smd")

    origin = (mil2mm(translation[0]), mil2mm(translation[1]))
    kicad_mod.insert(Translation(-origin[0], -origin[1]))

    # The courtyard is not translated with the shapes added by the handlers
    courtyard = footprint_info.courtyard.draw(origin)
    for node in courtyard:
        kicad_mod.append(node)
    if not courtyard:
        logging.warning(
            f"footprint {footprint_name}: no pad or component body found, "
            "skipping courtyard generation"
        )

    # set general values
    above, center, below = footprint_info.courtyard.text_positions(courtyard, origin)
    kicad_mod.append(
        Text(
            type="reference",
            text="REF**",
            at=above,
            layer="F.SilkS",
        )
    )
    kicad_mod.append(
        Text(
            type="user",
            text="${REFERENCE}",
            at=center,
            layer="F.Fab",
        )
    )
    kicad_mod.append(
        Text(
            type="value",
            text=footprint_name,
            at=below,
            layer="F.Fab",
        )
    )

    if not os.path.exists(f"{output_dir}/{footprint_lib}"):
        os.makedirs(f"{output_dir}/{footprint_lib}")

    # output kicad model
    file_handler = FootprintFileHandler(kicad_mod)
    file_handler.writeFile(f"{output_dir}/{footprint_lib}/{footprint_name}.kicad_mod")
    logging.info(f"Created '{output_dir}/{footprint_lib}/{footprint_name}.kicad_mod'")

    # return the datasheet link and footprint name to be linked with the symbol
    return (f"{footprint_lib}:{footprint_name}", datasheet_link)


def get_footprint_info(footprint_component_uuid):
    # fetch the component data from easyeda library
    response = requests.get(
        f"https://easyeda.com/api/components/{footprint_component_uuid}",
        headers={"User-Agent": helper.get_user_agent()},
    )

    if response.status_code == requests.codes.ok:
        data = json.loads(response.content.decode())
    else:
        logging.error(
            "create_footprint error. Requests returned with error code "
            f"{response.status_code}"
        )
        return ("", None, "", (0, 0), "")

    footprint_shape = data["result"]["dataStr"]["shape"]
    x = data["result"]["dataStr"]["head"]["x"]
    y = data["result"]["dataStr"]["head"]["y"]
    c_para = (
        data.get("result", {})
        .get("dataStr", {})
        .get("head", {})
        .get("c_para", {})
    )
    datasheet_link = c_para.get("link", "")

    footprint_name = (
        data["result"]["title"]
        .replace(" ", "_")
        .replace("/", "_")
        .replace("(", "_")
        .replace(")", "_")
    )

    if not footprint_name:
        footprint_name = "NoName"
        logging.warning(
            "Could not retrieve components information from EASYEDA, default name "
            "'NoName'."
        )

    return (
        footprint_name,
        datasheet_link,
        footprint_shape,
        (x, y),
        c_para.get("pre") or "",
    )
