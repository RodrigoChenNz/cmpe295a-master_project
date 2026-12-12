"""What an e-ink label shows: the console composes it, the gateway and the
label hash it the same way (edge/common/shelf_link.h)."""

import importlib.util
from pathlib import Path

import pytest

from app import label_content as lc

ROOT = Path(__file__).resolve().parents[1]


def bridge():
    """tools/lora_bridge.py, with serial and MQTT stubbed out only while it loads,
    so no later test gets the stubs."""
    import sys
    import types

    names = ("aiomqtt", "serial", "serial.tools", "serial.tools.list_ports")
    saved = {name: sys.modules.get(name) for name in names}
    stubs = {name: types.ModuleType(name) for name in names}
    stubs["serial"].Serial = object
    stubs["serial"].SerialException = Exception
    stubs["serial.tools"].list_ports = stubs["serial.tools.list_ports"]
    stubs["aiomqtt"].Client = object
    stubs["aiomqtt"].MqttError = Exception
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location("lora_bridge", ROOT / "tools/lora_bridge.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, original in saved.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    return module


# Reference patterns from python-barcode for the same codes.
EAN13_4006381333931 = (
    "10100011010100111010111101111010001001011001101010100001010000101000010111010010000101100110101"
)


@pytest.mark.parametrize(
    "upc, digits",
    [
        ("036000291452", "0036000291452"),   # UPC-A
        ("4006381333931", "4006381333931"),  # EAN-13
        ("00036000291452", "0036000291452"), # GTIN-14
        ("96385074", "96385074"),            # EAN-8
        ("123456789", None),
        (None, None),
    ],
)
def test_barcode_digits(upc, digits):
    assert lc.barcode_digits(upc) == digits


def test_ean13_bars_match_reference():
    bars = lc.barcode_bars("4006381333931")
    assert len(bars) == 95
    assert bars == EAN13_4006381333931


def test_ean8_and_check_digit():
    assert len(lc.barcode_bars("96385074")) == 67
    assert lc.check_digit_ok("4006381333931")
    assert not lc.check_digit_ok("4006381333932")


def test_label_content():
    content = lc.label_content(
        {
            "name": "55” 4K Smart TV", "unit": "each", "regular_price": "499.00",
            "upc": "036000291452", "brand": "Lumira", "origin": "Mexico",
            "stock_on_hand": 12, "category": "electronics",
        },
        ["origin", "brand", "category"],
    )
    assert content["name"] == '55" 4K Smart TV'
    assert content["regular_cents"] == 49900
    assert content["details"] == "Origin Mexico | Lumira | Electronics"
    assert content["barcode_text"] == "036000291452"
    assert content["barcode_modules"] == 95
    assert len(content["barcode_bars"]) == 24


def test_no_extras_no_barcode():
    content = lc.label_content({"name": "Milk", "unit": None, "upc": None}, [])
    assert content["unit"] == "each"
    assert content["details"] == ""
    assert content["barcode_modules"] == 0 and content["barcode_bars"] == ""


def test_shown_version_matches_firmware():
    """Values printed by linkShownVersion() in edge/common/shelf_link.h."""
    b = bridge()
    assert b.shown_version(44900, 0, "each", "", "5010024001231") == 3300331793
    assert b.shown_version(399, 499, "per lb", "Origin Mexico | Lumira", "") == 3613252878
    # A field filled to its last byte has no NUL on the radio.
    assert b.shown_version(1, 2, "per pack", "", "") == 3545761437


def test_sale_only_below_regular():
    b = bridge()
    config = {"regular_cents": 499, "unit": "each", "details": "", "barcode_text": ""}
    assert b.label_version(399, config) == b.shown_version(399, 499, "each", "", "")
    assert b.label_version(599, config) == b.shown_version(599, 0, "each", "", "")
