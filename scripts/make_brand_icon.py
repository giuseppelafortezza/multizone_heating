"""Draw the brand icon of the integration (development tool, phase 11).

Writes ``icon.png`` (256 px) and ``icon@2x.png`` (512 px) in the ``brand``
directory of the integration, read by Home Assistant for custom integrations.
Stylised orange radiator with three blocks (the zones) and heat waves, on a
light rounded square; drawn at 4x and downsampled for anti-aliasing.

Usage (Pillow is in the test environment): ``.venv/bin/python
scripts/make_brand_icon.py``
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

BRAND_DIR = (
    Path(__file__).parent.parent / "custom_components" / "multizone_heating" / "brand"
)
SCALE = 4

BACKGROUND = (255, 243, 224, 255)  # light orange
ORANGE = (245, 124, 0, 255)
DARK_ORANGE = (230, 81, 0, 255)
WAVE = (251, 140, 0, 255)

BLOCK_WIDTH = 0.17
BLOCK_GAP = 0.055


def draw(size: int) -> Image.Image:
    """Return the icon of ``size`` x ``size`` pixels."""
    big = size * SCALE
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    canvas = ImageDraw.Draw(image)

    def px(value: float) -> int:
        return round(value * big)

    def box(x0: float, y0: float, x1: float, y1: float) -> tuple[int, ...]:
        return (px(x0), px(y0), px(x1), px(y1))

    # Rounded square background
    canvas.rounded_rectangle(
        box(0.03, 0.03, 0.97, 0.97), radius=px(0.2), fill=BACKGROUND
    )

    # Top and bottom pipes, behind the blocks
    for y in (0.47, 0.74):
        canvas.rounded_rectangle(
            box(0.14, y, 0.86, y + 0.06), radius=px(0.03), fill=DARK_ORANGE
        )

    # Three blocks: the zones
    left = 0.5 - (3 * BLOCK_WIDTH + 2 * BLOCK_GAP) / 2
    centers: list[float] = []
    for index in range(3):
        x0 = left + index * (BLOCK_WIDTH + BLOCK_GAP)
        canvas.rounded_rectangle(
            box(x0, 0.40, x0 + BLOCK_WIDTH, 0.86), radius=px(0.06), fill=ORANGE
        )
        centers.append(x0 + BLOCK_WIDTH / 2)

    # Feet
    for x in (0.22, 0.78):
        canvas.rounded_rectangle(
            box(x - 0.03, 0.85, x + 0.03, 0.91), radius=px(0.015), fill=DARK_ORANGE
        )

    # Heat waves above each block, with rounded ends
    stroke = px(0.035)
    radius = stroke / 2
    for center in centers:
        points = [
            (
                px(center + 0.025 * math.sin(step / 40 * 2.5 * math.pi)),
                px(0.33 - step / 40 * 0.21),
            )
            for step in range(41)
        ]
        canvas.line(points, fill=WAVE, width=stroke, joint="curve")
        for x, y in (points[0], points[-1]):
            canvas.ellipse((x - radius, y - radius, x + radius, y + radius), fill=WAVE)

    return image.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    """Write the two icon files."""
    BRAND_DIR.mkdir(exist_ok=True)
    draw(256).save(BRAND_DIR / "icon.png", optimize=True)
    draw(512).save(BRAND_DIR / "icon@2x.png", optimize=True)


if __name__ == "__main__":
    main()
