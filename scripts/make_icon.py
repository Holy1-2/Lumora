"""Generate the Lumora app icon (PNG + multi-size ICO) from code.

The mark is a teal aperture ring around a soft play triangle on an OLED-black
rounded square.  Keeping it procedural avoids shipping binary design files and
lets the accent colour be changed in one place.

Usage::

    python scripts/make_icon.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ACCENT = (0, 214, 163)
SIZE = 512


def _rounded_rect_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def build() -> Image.Image:
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    mask = _rounded_rect_mask(SIZE, radius=int(SIZE * 0.22))

    # Subtle vertical sheen on the black tile.
    tile = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 255))
    sheen = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    sheen_draw = ImageDraw.Draw(sheen)
    for y in range(SIZE):
        alpha = int(26 * (1 - y / SIZE))
        sheen_draw.line((0, y, SIZE, y), fill=(20, 40, 36, alpha))
    tile = Image.alpha_composite(tile, sheen)
    image.paste(tile, (0, 0), mask)

    draw = ImageDraw.Draw(image)
    center = SIZE / 2
    ring_radius = SIZE * 0.29
    ring_width = int(SIZE * 0.052)

    # Broken aperture ring: draw arcs with a small gap.
    gap = 34
    draw.arc(
        (
            center - ring_radius,
            center - ring_radius,
            center + ring_radius,
            center + ring_radius,
        ),
        start=gap,
        end=360 - gap,
        fill=ACCENT,
        width=ring_width,
    )
    # Small accent dot at the ring gap.
    dot = ring_radius * 0.0
    draw.ellipse(
        (
            center + ring_radius * math.cos(math.radians(-gap / 2)) - ring_width * 0.62,
            center + ring_radius * math.sin(math.radians(-gap / 2)) - ring_width * 0.62,
            center + ring_radius * math.cos(math.radians(-gap / 2)) + ring_width * 0.62,
            center + ring_radius * math.sin(math.radians(-gap / 2)) + ring_width * 0.62,
        ),
        fill=ACCENT,
    )

    # Play triangle with softened corners (approximated by a rounded polygon).
    tri = SIZE * 0.155
    offset = SIZE * 0.018
    points = [
        (center - tri * 0.72 + offset, center - tri),
        (center - tri * 0.72 + offset, center + tri),
        (center + tri * 1.05 + offset, center),
    ]
    draw.polygon(points, fill=(245, 255, 252, 255))

    return image


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    icon = build()
    png = ASSETS / "lumora.png"
    icon.save(png)
    ico = ASSETS / "lumora.ico"
    icon.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"Wrote {png}")
    print(f"Wrote {ico}")


if __name__ == "__main__":
    main()
