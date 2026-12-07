"""Card rendering tests for the video/image poster cards."""

from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from ui.cards import MediaListView


def test_poster_card_draws_cover_and_overlay(qapp):
    view = MediaListView(None)
    image = QImage(320, 180, QImage.Format.Format_RGB32)
    image.fill(QColor("#30C0A0"))

    canvas = QPixmap(240, 220)
    canvas.fill(QColor("#000000"))
    painter = QPainter(canvas)
    rect = QRectF(4, 4, 228, 206)
    media = {
        "path": "C:/Media/clip.mp4",
        "title": "Demo Clip",
        "kind": "video",
        "duration": 65.0,
        "resume_position": 20.0,
        "size": 1024,
    }
    view.delegate.set_thumb(media["path"], QPixmap.fromImage(image))

    view.delegate._paint_poster(painter, rect, media, False, True)
    painter.end()

    # The cover fills the card, so the top area is the teal test image rather
    # than the black canvas background.
    top = canvas.toImage().pixelColor(120, 22)
    assert top.green() > 100
    # The bottom of the card is darkened by the gradient overlay.
    bottom = canvas.toImage().pixelColor(120, 200)
    assert bottom.green() < top.green()

    view.deleteLater()
