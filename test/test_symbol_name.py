"""
Unit tests for the names of the symbols and of their units, and for the update of a
symbol that is already in the library, whatever the characters of its name are.
"""

import json
import re
from types import SimpleNamespace

import pytest

from JLC2KiCadLib.symbol import symbol as symbol_module
from JLC2KiCadLib.symbol.symbol import (
    create_symbol,
    get_symbol_name,
    template_lib_footer,
    template_lib_header,
    update_library,
)


@pytest.mark.parametrize(
    "title, expected",
    [
        pytest.param("SMAJ5.0A", "SMAJ5.0A", id="C19077523 dot"),
        pytest.param("24.243.1", "24.243.1", id="C7437321 several dots"),
        pytest.param("HX PZ2.54-1X4P ZZ", "HX_PZ2.54-1X4P_ZZ", id="C32713270 spaces"),
        pytest.param("U.FL-R-SMT-1(10)", "U.FL-R-SMT-1(10)", id="C88373 parentheses"),
        pytest.param(
            'a/b\\c<d>e:f"g',
            "a{slash}b{backslash}c{lt}d{gt}e{colon}f{dblquote}g",
            id="characters that KiCad does not allow",
        ),
    ],
)
def test_get_symbol_name(title, expected):
    assert get_symbol_name(title) == expected


@pytest.mark.parametrize(
    "titles, expected",
    [
        pytest.param(["MT3904"], ["MT3904", "MT3904_0_1"], id="one unit"),
        pytest.param(
            ["24.243.1"], ["24.243.1", "24.243.1_0_1"], id="C7437321 one unit, dots"
        ),
        pytest.param(
            ["GS8552-SR", "GS8552-SR.1", "GS8552-SR.2"],
            ["GS8552-SR", "GS8552-SR_1_1", "GS8552-SR_2_1"],
            id="C157716 two units",
        ),
        pytest.param(
            ["LM2.5", "LM2.5.1", "LM2.5.2"],
            ["LM2.5", "LM2.5_1_1", "LM2.5_2_1"],
            id="two units, dots",
        ),
    ],
)
def test_names_of_the_units(monkeypatch, tmp_path, titles, expected):
    """KiCad names the units <name of the symbol>_<unit>_<style>"""

    def get(url, **_):
        head = {"x": 0, "y": 0, "c_para": {"pre": "U?"}}
        data = {
            "title": titles[int(url.split("/")[-1])],
            "packageDetail": {"dataStr": {"head": head}},
            "dataStr": {"head": head, "shape": []},
        }
        content = json.dumps({"result": data}).encode()
        return SimpleNamespace(status_code=200, content=content)

    monkeypatch.setattr(symbol_module.requests, "get", get)
    uuids = [str(i) for i in range(len(titles))]
    create_symbol(uuids, "lib:fp", "", "lib", "symbol", str(tmp_path), "C1", False)

    content = (tmp_path / "symbol" / "lib.kicad_sym").read_text()
    assert re.findall(r'\(symbol "(.*?)"', content) == expected


def symbol(name, content):
    return f'  (symbol "{name}" (in_bom yes) (on_board yes)\n    ({content})\n  )'


@pytest.fixture
def library(tmp_path):
    """Return a function that writes a symbol to the library and gives its content."""
    path = tmp_path / "symbol" / "lib.kicad_sym"
    path.parent.mkdir()
    path.write_text(template_lib_header + template_lib_footer)

    def update(name, content, skip_existing=False):
        update_library(
            "lib", "symbol", name, symbol(name, content), str(tmp_path), skip_existing
        )
        return path.read_text()

    return update


@pytest.mark.parametrize(
    "name",
    [
        "MT3904",
        "SMAJ5.0A",
        "U.FL-R-SMT-1(10)",
        "ESP32-C3-WROOM-02-N4(4MB)",
        "ERA-2SM+",
        "A[1]*?^$|",
    ],
)
def test_update_replaces_the_symbol(library, name):
    library("before", "pin 1")
    library(name, "old")
    library("after", "pin 2")

    content = library(name, "new")

    assert symbol(name, "new") in content
    assert "(old)" not in content
    assert content.count(f'(symbol "{name}"') == 1
    assert symbol("before", "pin 1") in content
    assert symbol("after", "pin 2") in content


def test_update_does_not_replace_a_similar_name(library):
    """The dot is not a wildcard"""
    library("SMAJ5_0A", "other")
    library("SMAJ5.0A", "old")

    content = library("SMAJ5.0A", "new")

    assert symbol("SMAJ5_0A", "other") in content
    assert symbol("SMAJ5.0A", "new") in content
    assert "(old)" not in content


def test_update_keeps_backslashes(library):
    library("part", "old")

    content = library("part", r"name \1 \g \n")

    assert symbol("part", r"name \1 \g \n") in content


def test_update_skips_existing_symbol(library):
    library("ERA-2SM+", "old")

    content = library("ERA-2SM+", "new", skip_existing=True)

    assert symbol("ERA-2SM+", "old") in content
    assert "(new)" not in content
