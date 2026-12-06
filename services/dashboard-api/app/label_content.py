"""What an e-ink label shows, worked out here rather than in the firmware.

The label draws what it is sent: name, price, unit, the struck-through regular
price on a sale, the extras (which it wraps under the price), and a barcode as a ready-made row of bars.
Doing the composing here keeps the firmware small and lets the console's
preview (services/dashboard-web/src/lib/einkLabel.ts, which must stay in step)
draw exactly the same thing.
"""

from __future__ import annotations

import unicodedata
from decimal import Decimal
from typing import Any

# Limits of edge/common/shelf_link.h (v5).
NAME_LEN = 32
UNIT_LEN = 8
DETAILS_LEN = 39       # under the packet's LINK_DETAILS_LEN (40)
BARCODE_TEXT_LEN = 13

EXTRAS = ("brand", "origin", "stock", "sku", "category")

_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'",
                         "–": "-", "—": "-", "×": "x"})


def ascii_text(text: str | None, limit: int) -> str:
    """As the label's fonts can draw it: printable ASCII, cut at `limit`."""
    text = unicodedata.normalize("NFKD", (text or "").translate(_QUOTES))
    text = "".join(ch for ch in text.encode("ascii", "ignore").decode() if ch.isprintable())
    return text.strip()[:limit]


def details_line(product: dict[str, Any], extras: list[str] | None) -> str:
    """The chosen extras, in the order chosen, joined with " | ". The label
    wraps them under the price, a part to a line where they do not fit."""
    parts = []
    for key in extras or []:
        if key == "brand" and product.get("brand"):
            parts.append(product["brand"])
        elif key == "origin" and product.get("origin"):
            parts.append(f"Origin {product['origin']}")
        elif key == "stock" and product.get("stock_on_hand") is not None:
            parts.append(f"Stock {product['stock_on_hand']}")
        elif key == "sku" and (product.get("sku") or product.get("product_id")):
            parts.append(f"SKU {product.get('sku') or product['product_id']}")
        elif key == "category" and product.get("category"):
            parts.append(str(product["category"]).title())
    return ascii_text(" | ".join(parts), DETAILS_LEN)


# ── EAN-13 / UPC-A / EAN-8 ──────────────────────────────────────────────────

_L = ("0001101", "0011001", "0010011", "0111101", "0100011",
      "0110001", "0101111", "0111011", "0110111", "0001011")
_G = tuple(code[::-1].translate(str.maketrans("01", "10")) for code in _L)
_R = tuple(code.translate(str.maketrans("01", "10")) for code in _L)
_PARITY = ("LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
           "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL")


def barcode_digits(upc: str | None) -> str | None:
    """The digits a label can draw as a barcode: 13 for EAN-13 (a 12-digit UPC-A
    gets a leading 0, a GTIN-14 starting with 0 loses it), or 8 for EAN-8.
    Anything else has no barcode."""
    if not upc or not upc.isdigit():
        return None
    if len(upc) == 12:
        return "0" + upc
    if len(upc) == 14 and upc[0] == "0":
        return upc[1:]
    if len(upc) in (8, 13):
        return upc
    return None


def check_digit_ok(digits: str) -> bool:
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def barcode_bars(digits: str) -> str:
    """The barcode as modules, '1' black and '0' white: 95 for EAN-13, 67 for EAN-8."""
    if len(digits) == 8:
        left, right = digits[:4], digits[4:]
        return ("101" + "".join(_L[int(d)] for d in left) + "01010"
                + "".join(_R[int(d)] for d in right) + "101")
    parity = _PARITY[int(digits[0])]
    left = "".join((_L if p == "L" else _G)[int(d)] for p, d in zip(parity, digits[1:7]))
    right = "".join(_R[int(d)] for d in digits[7:])
    return "101" + left + "01010" + right + "101"


def bars_hex(bars: str) -> str:
    """Modules packed eight to a byte, first module in the top bit."""
    padded = bars + "0" * (-len(bars) % 8)
    return "".join(f"{int(padded[i:i + 8], 2):02X}" for i in range(0, len(padded), 8))


def cents(value: Decimal | float | int | None) -> int:
    return int(Decimal(str(value)) * 100) if value is not None else 0


def label_content(product: dict[str, Any], extras: list[str] | None) -> dict[str, Any]:
    """Everything a label draws except the current price, which arrives on its
    own topic: the regular price is compared with it at the gateway."""
    upc = product.get("upc")
    digits = barcode_digits(upc)
    bars = barcode_bars(digits) if digits else ""
    # Under the bars: a UPC-A as its own 12 digits, everything else as encoded.
    text = upc if digits and len(upc) == 12 else digits
    return {
        "name": ascii_text(product.get("name"), NAME_LEN),
        "unit": ascii_text(product.get("unit") or "each", UNIT_LEN),
        "regular_cents": cents(product.get("regular_price")),
        "details": details_line(product, extras),
        "barcode_text": text or "",
        "barcode_bars": bars_hex(bars) if bars else "",
        "barcode_modules": len(bars),
    }
