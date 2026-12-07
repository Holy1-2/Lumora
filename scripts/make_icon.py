"""Render the Lumora app icon (PNG + multi-size ICO) from the SVG mark.

``assets/lumora.svg`` is the single source of truth for the brand mark, so the
in-app logo, the window icon and the packaged executable all stay in sync.

Usage::

    python scripts/make_icon.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SVG = ASSETS / "lumora.svg"
PNG = ASSETS / "lumora.png"
ICO = ASSETS / "lumora.ico"
SIZE = 512
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def build() -> QImage:
    renderer = QSvgRenderer(str(SVG))
    if not renderer.isValid():
        raise SystemExit(f"Could not read {SVG}")
    image = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, SIZE, SIZE))
    painter.end()
    return image


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    image = build()
    if not image.save(str(PNG), "PNG"):
        raise SystemExit(f"Could not write {PNG}")
    with Image.open(PNG) as icon:
        icon.save(ICO, sizes=ICO_SIZES)
    print(f"Wrote {PNG}")
    print(f"Wrote {ICO}")


if __name__ == "__main__":
    main()
