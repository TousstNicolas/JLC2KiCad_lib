"""
Unit tests for the reference prefix of the symbols.

EasyEDA has a prefix on both the package and the symbol of a component, and either
of them can be a generic "U?". The values below are the real ones of the components.
"""

import pytest

from JLC2KiCadLib.symbol.symbol import get_reference_prefix


@pytest.mark.parametrize(
    "package_pre, symbol_pre, expected",
    [
        pytest.param("U?", "Q?", "Q", id="C20526 transistor"),
        pytest.param("U?", "D?", "D", id="C81598 diode"),
        pytest.param("U?", "LED?", "LED", id="C2286 LED"),
        pytest.param("U?", "SW?", "SW", id="C318884 switch"),
        pytest.param("U?", "CN?", "CN", id="C430532 connector"),
        pytest.param("U?", "U?", "U", id="C7950 IC"),
        # multi-unit symbols
        pytest.param("U?", "U?.1", "U", id="C157716 opamp, unit 1"),
        # a specific package prefix is kept
        pytest.param("R?", "R?", "R", id="C25804 resistor"),
        pytest.param("L?", "U?", "L", id="C281172 ferrite bead"),
        pytest.param("K?", "RLY?", "K", id="C35449 relay"),
        # missing data
        pytest.param(None, "Q?", "Q", id="no package prefix"),
        pytest.param("L?", None, "L", id="no symbol prefix"),
        pytest.param("U?", "", "U", id="empty symbol prefix"),
        pytest.param(None, None, "U", id="no prefix"),
    ],
)
def test_get_reference_prefix(package_pre, symbol_pre, expected):
    assert get_reference_prefix(package_pre, symbol_pre) == expected
