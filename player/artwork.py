"""Album artwork discovery and the painted record sleeve used by audio views.

The sleeve is deliberately hand-painted rather than composited from PNG
frames: it keeps the OLED-black language consistent, scales cleanly to any
window size and still shows a tasteful record motif when a track has no
embedded art.
"""

from __future__ import annotations

import math
import os
from collections import OrderedDict
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from app.icons import pixmap
from app.utils import path_key
from library.metadata import extract_cover_bytes

_ART_CACHE: "OrderedDict[str, QPixmap]" = OrderedDict()
_ART_LIMIT = 40

_FOLDER_COVERS = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "folder.jpg",
    "folder.png",
    "front.jpg",
    "front.png",
    "artwork.jpg",
    "album.jpg",
    "albumart.jpg",
)


def _cache_put(key: str, art: QPixmap) -> QPixmap:
    _ART_CACHE[key] = art
    _ART_CACHE.move_to_end(key)
    while len(_ART_CACHE) > _ART_LIMIT:
        _ART_CACHE.popitem(last=False)
    return art


def album_art(path: str | os.PathLike[str] | None) -> QPixmap:
    """Return embedded or folder artwork for ``path`` (may be null)."""
    if not path:
        return QPixmap()
    key = path_key(path)
    cached = _ART_CACHE.get(key)
    if cached is not None:
        _ART_CACHE.move_to_end(key)
        return cached

    art = QPixmap()
    try:
        raw = extract_cover_bytes(str(path))
    except Exception:
        raw = b""
    if raw:
        art.loadFromData(raw)
    if art.isNull():
        folder = Path(str(path)).parent
        # A same-name companion image wins over generic folder art.
        for candidate in (
            Path(str(path)).with_suffix(".jpg"),
            Path(str(path)).with_suffix(".png"),
        ):
            if candidate.exists() and art.load(str(candidate)):
                break
        if art.isNull():
            for name in _FOLDER_COVERS:
                candidate = folder / name
                if candidate.exists() and art.load(str(candidate)):
                    break
    return _cache_put(key, art if not art.isNull() else QPixmap())


def invalidate_art(path: str | os.PathLike[str] | None) -> None:
    if path:
        _ART_CACHE.pop(path_key(path), None)


def _center_square(pixmap: QPixmap) -> QRectF:
    size = min(pixmap.width(), pixmap.height())
    if size <= 0:
        return QRectF()
    x = (pixmap.width() - size) / 2
    y = (pixmap.height() - size) / 2
    return QRectF(x, y, size, size)


class AlbumArtwork(QWidget):
    """A square record sleeve with an ambient accent halo."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
        accent: str = "#00D6A3",
    ) -> None:
        super().__init__(parent)
        self._art = QPixmap()
        self._title = ""
        self._artist = ""
        self._album = ""
        self._accent = accent
        self._compact = compact
        self._playing = False
        self._animate = True
        self._phase = 0.0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(120 if compact else 200, 120 if compact else 200)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------- state
    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        self.update()

    def set_accent(self, accent: str) -> None:
        self._accent = accent or "#00D6A3"
        self.update()

    def set_animate(self, animate: bool) -> None:
        self._animate = bool(animate)
        self._sync_timer()

    def set_playing(self, playing: bool) -> None:
        self._playing = bool(playing)
        self._sync_timer()
        self.update()

    def set_media(
        self,
        media: dict[str, Any] | None = None,
        *,
        art: QPixmap | None = None,
    ) -> None:
        media = media or {}
        self._title = str(media.get("title") or media.get("name") or "")
        self._artist = str(media.get("artist") or "")
        self._album = str(media.get("album") or "")
        if art is not None:
            self._art = art
        else:
            self._art = album_art(str(media.get("path") or ""))
        self.update()

    def clear(self) -> None:
        self._art = QPixmap()
        self._title = ""
        self._artist = ""
        self._album = ""
        self._playing = False
        self._sync_timer()
        self.update()

    def has_art(self) -> bool:
        return not self._art.isNull()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(440, 440)

    # ---------------------------------------------------------------- painting
    def _tick(self) -> None:
        if not self._playing or not self._animate:
            return
        self._phase = (self._phase + 1.6) % 360.0
        self.update()

    def _sync_timer(self) -> None:
        if self._playing and self._animate and self.isVisible() and self._motion_allowed():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _motion_allowed(self) -> bool:
        return self._animate

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _sleeve_rect(self) -> QRectF:
        margin = 20.0 if self._compact else 32.0
        available = min(
            max(40.0, self.width() - margin * 2),
            max(40.0, self.height() - margin * 2),
        )
        # Full-size views keep a little breathing room for the halo.
        limit = 460.0 if self._compact else 560.0
        size = min(available, limit)
        x = (self.width() - size) / 2
        y = (self.height() - size) / 2
        return QRectF(x, y, size, size)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        sleeve = self._sleeve_rect()
        if sleeve.width() <= 1:
            painter.end()
            return

        self._paint_halo(painter, sleeve)
        if not self._compact:
            self._paint_ring(painter, sleeve)
        self._paint_shadow(painter, sleeve)

        radius = 10.0 if self._compact else 14.0
        clip = QPainterPath()
        clip.addRoundedRect(sleeve, radius, radius)
        painter.save()
        painter.setClipPath(clip)
        if not self._art.isNull():
            painter.drawPixmap(sleeve, self._art, _center_square(self._art))
        else:
            self._paint_placeholder(painter, sleeve)
        painter.restore()

        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(sleeve.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        painter.end()

    def _paint_halo(self, painter: QPainter, sleeve: QRectF) -> None:
        centre = sleeve.center()
        radius = sleeve.width() * (0.66 if self._compact else 0.76)
        gradient = QRadialGradient(centre, radius)
        breath = 0.5 + 0.5 * math.sin(math.radians(self._phase * 0.9))
        alpha = (14 + int(10 * breath)) if self._playing else 10
        gradient.setColorAt(0.0, self._accent_color(alpha))
        gradient.setColorAt(0.55, self._accent_color(max(3, alpha // 3)))
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawEllipse(centre, radius, radius)

    def _accent_color(self, alpha: int) -> QColor:
        color = QColor(self._accent)
        if not color.isValid():
            color = QColor("#00D6A3")
        color.setAlpha(max(0, min(255, int(alpha))))
        return color

    def _accent_with_alpha(self, alpha: int) -> str:
        color = QColor(self._accent)
        if not color.isValid():
            color = QColor("#00D6A3")
        return f"rgba({color.red()}, {color.green()}, {color.blue()}, {max(0, min(255, alpha))})"

    def _paint_ring(self, painter: QPainter, sleeve: QRectF) -> None:
        ring = sleeve.adjusted(-14, -14, 14, 14)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 16), 1))
        painter.drawEllipse(ring)
        if self._playing:
            pen = QPen(self._accent_color(150), 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(ring, int(-self._phase * 16), 70 * 16)

    def _paint_shadow(self, painter: QPainter, sleeve: QRectF) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for step in range(6, 0, -1):
            spread = float(step) * 2.0
            painter.setPen(QPen(QColor(0, 0, 0, 10 + step * 3), 1))
            painter.drawRoundedRect(
                sleeve.adjusted(-spread, -spread + 3, spread, spread + 3),
                14.0 + spread,
                14.0 + spread,
            )

    def _paint_placeholder(self, painter: QPainter, sleeve: QRectF) -> None:
        gradient = QLinearGradient(sleeve.topLeft(), sleeve.bottomRight())
        gradient.setColorAt(0.0, QColor("#101614"))
        gradient.setColorAt(0.55, QColor("#080B0A"))
        gradient.setColorAt(1.0, QColor("#040505"))
        painter.fillRect(sleeve, gradient)

        centre = sleeve.center()
        radius = sleeve.width() * 0.39
        for fraction in (1.0, 0.78, 0.56):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 16), 1))
            painter.drawEllipse(centre, radius * fraction, radius * fraction)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._accent_color(38))
        painter.drawEllipse(centre, sleeve.width() * 0.16, sleeve.width() * 0.16)

        badge = pixmap("music-2", self._accent, max(28, int(sleeve.width() * 0.12)))
        painter.setOpacity(0.9)
        painter.drawPixmap(
            QPointF(
                centre.x() - badge.width() / 2,
                centre.y() - badge.height() / 2,
            ),
            badge,
        )
        painter.setOpacity(1.0)

        # A small brushed highlight keeps the empty sleeve from feeling flat.
        sheen = QLinearGradient(sleeve.topLeft(), QPointF(sleeve.right(), sleeve.top()))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 10))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(sleeve.x(), sleeve.y(), sleeve.width(), 2), sheen)


class VinylBadge(QWidget):
    """A small rotating disc used in queue headers and cards."""

    def __init__(self, parent: QWidget | None = None, accent: str = "#00D6A3") -> None:
        super().__init__(parent)
        self._accent = accent
        self._phase = 0.0
        self._playing = False
        self.setFixedSize(30, 30)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)

    def set_playing(self, playing: bool) -> None:
        self._playing = bool(playing)
        if self._playing:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase - 3.0) % 360.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        centre = QPointF(self.width() / 2, self.height() / 2)
        radius = min(self.width(), self.height()) / 2 - 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#151515"))
        painter.drawEllipse(centre, radius, radius)
        painter.setPen(QPen(QColor(0, 0, 0, 130), 1))
        for fraction in (0.82, 0.64):
            painter.drawEllipse(centre, radius * fraction, radius * fraction)
        accent = QColor(self._accent)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(centre, radius * 0.3, radius * 0.3)
        if self._playing:
            gradient = QConicalGradient(centre, self._phase)
            transparent = QColor(accent)
            transparent.setAlpha(0)
            sheen = QColor(accent)
            sheen.setAlpha(130)
            gradient.setColorAt(0.0, transparent)
            gradient.setColorAt(0.35, sheen)
            gradient.setColorAt(1.0, transparent)
            painter.setBrush(gradient)
            painter.drawEllipse(centre, radius, radius)
        painter.end()
