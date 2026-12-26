import json
import logging
import os
import re
import urllib.parse

import requests

from .. import helper
from .field_layout import format_at, format_justify, layout_fields
from .symbol_handlers import handlers

template_lib_header = """\
(kicad_symbol_lib (version 20210201) (generator TousstNicolas/JLC2KiCad_lib)
"""

template_lib_footer = ")\n"

supported_value_types = [
    "Resistance",
    "Capacitance",
    "Inductance",
    "Frequency",
]  # define which attribute/value from JLCPCB/LCSC will be added in the "value" field

# In EasyEDA units, 10 of them are 2.54 mm
PIN_GRID = 5
MAX_ORIGIN_DISTANCE = 100


def extract_datasheet_link(data, fallback=""):
    """
    Extract the official datasheet link from EasyEDA component data.

    Priority:
    1. Direct EasyEDA / SZLCSC datasheet page based on szlcsc.id or lcsc.id:
       https://item.szlcsc.com/datasheet/{title}/{part_id}.html
    2. Component c_para metadata (e.g., '链接', 'link', 'Datasheet', etc.)
    3. szlcsc or lcsc product url
    4. fallback
    """
    if not isinstance(data, dict):
        return fallback

    result = data.get("result", {})
    if not isinstance(result, dict):
        return fallback

    title = result.get("title", "")
    szlcsc = result.get("szlcsc") or {}
    lcsc = result.get("lcsc") or {}

    part_id = None
    if isinstance(szlcsc, dict):
        part_id = szlcsc.get("id")
    if not part_id and isinstance(lcsc, dict):
        part_id = lcsc.get("id")

    if part_id:
        if title:
            safe_title = urllib.parse.quote(str(title), safe="-_.~")
            return f"https://item.szlcsc.com/datasheet/{safe_title}/{part_id}.html"
        return f"https://item.szlcsc.com/{part_id}.html"

    # Check c_para attributes
    c_para = (
        result.get("dataStr", {})
        .get("head", {})
        .get("c_para", {})
    )
    if isinstance(c_para, dict):
        for key in [
            "链接",
            "link",
            "Datasheet",
            "datasheet",
            "BOM_Datasheet",
            "Datasheet_URL",
            "URL",
            "url",
        ]:
            val = c_para.get(key)
            if val and isinstance(val, str) and val.strip().startswith("http"):
                return val.strip()

    if isinstance(szlcsc, dict) and szlcsc.get("url"):
        return str(szlcsc["url"]).strip()
    if isinstance(lcsc, dict) and lcsc.get("url"):
        return str(lcsc["url"]).strip()

    return fallback


def get_reference_prefix(package_pre, symbol_pre):
    """
    Return the reference prefix ("R", "Q", "U"...) of a component from the "pre"
    attributes of its EasyEDA package and symbol, e.g. "Q?".

    The package prefix is used, unless it is the generic "U" that EasyEDA sets on many
    packages whatever the component is (SOT-23 transistors, connectors, switches...).
    The symbol prefix is then more accurate. It is not always used, as it can also be
    a generic "U" when the package has the right prefix (e.g. ferrite bead C281172).
    """
    # The units of a multi-unit symbol are numbered after the "?", e.g. "U?.1"
    package_prefix, symbol_prefix = (
        (pre or "").split("?")[0].strip() for pre in (package_pre, symbol_pre)
    )

    if package_prefix in ("", "U"):
        return symbol_prefix or "U"
    return package_prefix


def get_symbol_name(title):
    """
    Return the name of the KiCad symbol of a component, from its EasyEDA title.

    The characters that KiCad does not allow in the name of a symbol are written the way
    KiCad escapes them. The dot is allowed and is part of many part numbers (SMAJ5.0A).
    """
    return (
        title.replace(" ", "_")
        .replace("/", "{slash}")
        .replace("\\", "{backslash}")
        .replace("<", "{lt}")
        .replace(">", "{gt}")
        .replace(":", "{colon}")
        .replace('"', "{dblquote}")
    )


def get_symbol_origin(symbol_data):
    """
    Return the (x, y) EasyEDA coordinates to use as the origin of the KiCad symbol, from
    the "dataStr" of the EasyEDA symbol.

    This is the origin given by EasyEDA, unless it is far away from the pins. The origin
    is then a leftover of the EasyEDA canvas (e.g. C46550402, C3019067), and the center
    of the pins is used instead.
    """
    origin = (symbol_data["head"]["x"], symbol_data["head"]["y"])

    pins = [
        (float(args[4]), float(args[5]))
        for args in (line.split("~") for line in symbol_data["shape"])
        if args[0] == "P"
    ]
    if not pins:
        return origin

    bounds = [(min(axis), max(axis)) for axis in zip(*pins)]
    if all(
        low - MAX_ORIGIN_DISTANCE <= position <= high + MAX_ORIGIN_DISTANCE
        for position, (low, high) in zip(origin, bounds)
    ):
        return origin

    # Stay a whole number of grid steps away from the first pin, to keep the pins on the
    # KiCad grid
    return tuple(
        pin + round(((low + high) / 2 - pin) / PIN_GRID) * PIN_GRID
        for pin, (low, high) in zip(pins[0], bounds)
    )


def create_symbol(
    symbol_component_uuid,
    footprint_name,
    datasheet_link,
    library_name,
    symbol_path,
    output_dir,
    component_id,
    skip_existing,
):
    class kicad_symbol:
        drawing = ""
        pinNamesHide = "(pin_names hide)"
        pinNumbersHide = "(pin_numbers hide)"

        def __init__(self):
            # extent of the drawing, filled by the handlers to place the fields
            self.graphics = []
            self.pins = []

    kicad_symbol = kicad_symbol()

    ComponentName = ""
    for component_uuid in symbol_component_uuid:
        response = requests.get(
            f"https://easyeda.com/api/components/{component_uuid}",
            headers={"User-Agent": helper.get_user_agent()},
        )
        if response.status_code == requests.codes.ok:
            data = json.loads(response.content.decode())
        else:
            logging.error(
                f"create_symbol error. Requests returned with error code "
                f"{response.status_code}"
            )
            return ()

        # Extract real datasheet link from symbol metadata
        symbol_datasheet = extract_datasheet_link(data)
        if symbol_datasheet:
            datasheet_link = symbol_datasheet

        symbol_shape = data["result"]["dataStr"]["shape"]
        symmbol_prefix = get_reference_prefix(
            package_pre=data["result"]["packageDetail"]["dataStr"]["head"][
                "c_para"
            ].get("pre"),
            symbol_pre=data["result"]["dataStr"]["head"]["c_para"].get("pre"),
        )
        component_title = get_symbol_name(data["result"]["title"])

        component_types_values = []
        for value_type in supported_value_types:
            if value_type in data["result"]["dataStr"]["head"]["c_para"]:
                component_types_values.append(
                    (
                        value_type,
                        data["result"]["dataStr"]["head"]["c_para"][value_type],
                    )
                )

        if not ComponentName:
            ComponentName = component_title
            component_title += "_0"
        else:
            # a unit is named "GS8552-SR.1" by EasyEDA, and "GS8552-SR_1" by KiCad
            component_title = re.sub(r"\.(\d+)$", r"_\1", component_title)
        if (
            len(symbol_component_uuid) >= 2
            and component_uuid == symbol_component_uuid[0]
        ):
            continue

        # if library_name is not defined, use component_title as library name
        if not library_name:
            library_name = ComponentName

        filename = f"{output_dir}/{symbol_path}/{library_name}.kicad_sym"

        logging.info(f"Creating symbol {component_title} in {library_name}")

        kicad_symbol.drawing += f'''\n    (symbol "{component_title}_1"'''

        translation = get_symbol_origin(data["result"]["dataStr"])
        for line in symbol_shape:
            args = [i for i in line.split("~")]  # split arguments
            model = args[0]
            logging.debug(args)
            if model not in handlers:
                logging.warning("symbol : parsing model not in handler : " + model)
            else:
                handlers.get(model)(
                    data=args[1:],
                    translation=translation,
                    kicad_symbol=kicad_symbol,
                )
        kicad_symbol.drawing += """\n    )"""

    positions = layout_fields(
        kicad_symbol,
        reference=symmbol_prefix,
        value=ComponentName,
        hidden_fields=[
            "LCSC",
            "Footprint",
            "Datasheet",
            *[value_type for value_type, _ in component_types_values],
        ],
    )

    # ki_keywords is not a field : KiCad reads it as the keywords of the symbol and
    # never displays it, so it does not need to be placed
    # ruff: disable [E501]
    template_lib_component = f"""\
  (symbol "{ComponentName}" {kicad_symbol.pinNamesHide} {kicad_symbol.pinNumbersHide} (in_bom yes) (on_board yes)
    (property "Reference" "{symmbol_prefix}" (id 0) (at {format_at(positions["Reference"])})
      (effects (font (size 1.27 1.27)){format_justify(positions["Reference"])})
    )
    (property "Value" "{ComponentName}" (id 1) (at {format_at(positions["Value"])})
      (effects (font (size 1.27 1.27)){format_justify(positions["Value"])})
    )
    (property "Footprint" "{footprint_name}" (id 2) (at {format_at(positions["Footprint"])})
      (effects (font (size 1.27 1.27) italic) hide)
    )
    (property "Datasheet" "{datasheet_link}" (id 3) (at {format_at(positions["Datasheet"])})
      (effects (font (size 1.27 1.27)) hide)
    )
    (property "ki_keywords" "{component_id}" (id 4) (at 0 0 0)
      (effects (font (size 1.27 1.27)) hide)
    )
    (property "LCSC" "{component_id}" (id 5) (at {format_at(positions["LCSC"])})
      (effects (font (size 1.27 1.27)) hide)
    )
    {get_type_values_properties(6, component_types_values, positions)}{kicad_symbol.drawing}
  )
"""
    # ruff: enable [E501]

    if not os.path.exists(f"{output_dir}/{symbol_path}"):
        os.makedirs(f"{output_dir}/{symbol_path}")

    if os.path.exists(filename):
        update_library(
            library_name,
            symbol_path,
            ComponentName,
            template_lib_component,
            output_dir,
            skip_existing,
        )
    else:
        with open(filename, "w") as f:
            logging.info(f"writing in {filename} file")
            f.write(template_lib_header)
            f.write(template_lib_footer)
        update_library(
            library_name,
            symbol_path,
            ComponentName,
            template_lib_component,
            output_dir,
            skip_existing,
        )


def get_type_values_properties(start_index, component_types_values, positions):
    # ruff: disable [E501]
    return "\n".join(
        [
            f"""(property "{type_value[0]}" "{type_value[1]}" (id {start_index + index}) (at {format_at(positions[type_value[0]])})
      (effects (font (size 1.27 1.27)) hide)
    )"""
            for index, type_value in enumerate(component_types_values)
        ]
    )
    # ruff: enable [E501]


def update_library(
    library_name,
    symbol_path,
    component_title,
    template_lib_component,
    output_dir,
    skip_existing,
):
    """
    if component is already in library,
    the library will be updated,
    if not already present in library,
    the component will be added at the end
    """

    with open(
        f"{output_dir}/{symbol_path}/{library_name}.kicad_sym", "rb+"
    ) as lib_file:
        # part numbers can hold characters that are special in a regex : "(", "+"...
        pattern = rf'  \(symbol "{re.escape(component_title)}" (\n|.)*?\n  \)'
        file_content = lib_file.read().decode()

        if f'symbol "{component_title}"' in file_content:
            if skip_existing:
                logging.info(
                    f"component {component_title} already in symbols library, skipping"
                )
                return
            # use regex to find the old component template in the file and
            # replace it with the new one
            logging.info(
                f"found component already in {library_name}, updating {library_name}"
            )
            sub = re.sub(
                pattern=pattern,
                # a function, as the backslashes of a string would be interpreted
                repl=lambda _: template_lib_component,
                string=file_content,
                flags=re.DOTALL,
                count=1,
            )
            lib_file.seek(0)
            # delete the file content and rewrite it
            lib_file.truncate()
            lib_file.write(sub.encode())
        else:
            # move before the library footer and write the component template
            # see https://github.com/TousstNicolas/JLC2KiCad_lib/issues/46
            new_content = file_content[: file_content.rfind(")")]
            new_content = new_content + template_lib_component + template_lib_footer
            lib_file.seek(0)
            lib_file.write(new_content.encode())
