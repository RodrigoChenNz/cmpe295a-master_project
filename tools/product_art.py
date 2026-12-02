#!/usr/bin/env python3
"""Generate the demo catalogue's product pictures as small SVG tiles.

The booth store has no photographer. Each tile is a flat illustration: a colour
wash for the category, one glyph for the product and its name, so the console
and the storefront show something recognisable next to every SKU. The files
land in infra/demo/images/SKU-xxx.svg and are committed, so every teammate's
checkout has them and the API serves them at /static/products/SKU-xxx.svg.

To use a real photograph instead, drop SKU-xxx.jpg (or .png) into that folder
and remove the .svg: the demo reset picks whichever file matches the SKU.

    python tools/product_art.py          # write every tile
    python tools/product_art.py --check  # exit 1 if a tile is missing or stale
"""

from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "infra" / "demo" / "images"

# sku: (name, category, glyph)
PRODUCTS = {
    "SKU-001": ("Organic Whole Milk 1L", "Dairy", "\U0001F95B"),
    "SKU-002": ("Sourdough Loaf 800g", "Bakery", "\U0001F35E"),
    "SKU-003": ("Free-Range Eggs 12pk", "Dairy", "\U0001F95A"),
    "SKU-004": ("Cherry Tomatoes 250g", "Produce", "\U0001F345"),
    "SKU-005": ("Arabica Coffee Beans 500g", "Pantry", "\u2615"),
    "SKU-006": ("Greek Yogurt 500g", "Dairy", "\U0001F963"),
    "SKU-007": ("Atlantic Salmon Fillet", "Seafood", "\U0001F41F"),
    "SKU-008": ("Baby Spinach 200g", "Produce", "\U0001F96C"),
    "SKU-009": ("Salted Butter 250g", "Dairy", "\U0001F9C8"),
    "SKU-010": ("Gala Apples 1kg", "Produce", "\U0001F34E"),
    "SKU-011": ("Rye Crackers 200g", "Pantry", "\U0001F358"),
    "SKU-012": ("Rolled Oats 1kg", "Pantry", "\U0001F33E"),
    "SKU-013": ("Mature Cheddar 400g", "Dairy", "\U0001F9C0"),
    "SKU-014": ("Carrots 1kg", "Produce", "\U0001F955"),
    "SKU-015": ('55" 4K Smart TV', "Electronics", "\U0001F4FA"),
    "SKU-016": ("Wireless Earbuds Pro", "Electronics", "\U0001F3A7"),
    "SKU-017": ("Bluetooth Speaker Mini", "Electronics", "\U0001F50A"),
    "SKU-018": ("USB-C Charger 65W", "Electronics", "\U0001F50C"),
    "SKU-019": ("Robot Vacuum R30", "Electronics", "\U0001F916"),
    "SKU-020": ("Smart Doorbell Cam", "Electronics", "\U0001F514"),
    "SKU-021": ("Merino Wool Jumper", "Clothing", "\U0001F9F6"),
    "SKU-022": ("Cotton Oxford Shirt", "Clothing", "\U0001F454"),
    "SKU-023": ("Selvedge Denim Jeans", "Clothing", "\U0001F456"),
    "SKU-024": ("Quilted Winter Coat", "Clothing", "\U0001F9E5"),
    "SKU-025": ("Canvas Trainers", "Clothing", "\U0001F45F"),
    "SKU-026": ("Linen Summer Dress", "Clothing", "\U0001F457"),
}

# Two wash colours per category, light and lighter, plus the ink for the name.
PALETTE = {
    "Dairy": ("#eaf3fb", "#cfe3f5", "#1f4e79"),
    "Bakery": ("#fbf1e4", "#f3dcc0", "#7a4a1d"),
    "Produce": ("#e9f6ea", "#c9e8cc", "#245c2b"),
    "Pantry": ("#f6f1e7", "#e7d9c0", "#5e4a2a"),
    "Seafood": ("#e7f4f6", "#c4e3e8", "#1d5560"),
    "Electronics": ("#eeeef3", "#d6d6e2", "#2b2b45"),
    "Clothing": ("#f7ecf1", "#ead0dc", "#5c2a44"),
}

W, H = 480, 360


def tile(sku: str, name: str, category: str, glyph: str) -> str:
    top, bottom, ink = PALETTE[category]
    label = html.escape(name, quote=True)
    cat = html.escape(category, quote=True)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{label}">
  <defs>
    <linearGradient id="wash" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{top}"/>
      <stop offset="1" stop-color="{bottom}"/>
    </linearGradient>
  </defs>
  <rect width="{W}" height="{H}" rx="18" fill="url(#wash)"/>
  <circle cx="{W // 2}" cy="150" r="96" fill="#ffffff" fill-opacity="0.55"/>
  <text x="{W // 2}" y="186" text-anchor="middle" font-size="112"
        font-family="Segoe UI Emoji, Apple Color Emoji, Noto Color Emoji, sans-serif">{glyph}</text>
  <text x="28" y="40" font-size="13" letter-spacing="1.5" fill="{ink}" fill-opacity="0.7"
        font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif" font-weight="600">{cat.upper()}</text>
  <text x="28" y="318" font-size="24" fill="{ink}"
        font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif" font-weight="600">{label}</text>
  <text x="28" y="340" font-size="12" fill="{ink}" fill-opacity="0.6"
        font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif">{sku} · demo illustration</text>
</svg>
"""


def main(argv: list[str]) -> int:
    check = "--check" in argv
    OUT.mkdir(parents=True, exist_ok=True)
    stale = []
    for sku, (name, category, glyph) in PRODUCTS.items():
        path = OUT / f"{sku}.svg"
        content = tile(sku, name, category, glyph)
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                stale.append(path.name)
            continue
        path.write_text(content, encoding="utf-8", newline="\n")
    if check:
        print("stale or missing: " + ", ".join(stale) if stale else "all tiles current")
        return 1 if stale else 0
    print(f"wrote {len(PRODUCTS)} tiles to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
