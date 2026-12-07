"""Image viewer with zoom, pan, rotation and folder navigation."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.constants import IMAGE_EXTS
from app.utils import clean_title, ext_label, format_size
from ui.widgets import ElidedLabel, IconButton, Toast

log = logging.getLogger(__name__)


class _ImageCanvas(QWidget):
    """Paints the image with fit / free zoom and drag panning."""

    zoom_changed = Signal(float)

    MIN_SCALE = 0.05
    MAX_SCALE = 12.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ImageCanvas")
        self.setStyleSheet("QWidget#ImageCanvas{background:#000000;}")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._image = QImage()
        self._pixmap = QPixmap()
        self._rotation = 0
        self._scale = 1.0
        self._fit = True
        self._offset = QPointF(0.0, 0.0)
        self._drag_origin: QPoint | None = None
        self._drag_offset = QPointF(0.0, 0.0)

    # ------------------------------------------------------------------ state
    def set_image(self, image: QImage | QPixmap | None, fit: bool = True) -> None:
        if isinstance(image, QPixmap):
            self._pixmap = image
            self._image = image.toImage()
        elif isinstance(image, QImage) and not image.isNull():
            self._image = image
            self._pixmap = QPixmap.fromImage(image)
        else:
            self._image = QImage()
            self._pixmap = QPixmap()
        self._rotation = 0
        self._offset = QPointF(0.0, 0.0)
        self._fit = bool(fit)
        self.update()
        self.zoom_changed.emit(self.effective_scale())

    def clear(self) -> None:
        self._image = QImage()
        self._pixmap = QPixmap()
        self._rotation = 0
        self._offset = QPointF(0.0, 0.0)
        self.update()

    def has_image(self) -> bool:
        return not self._image.isNull()

    def fit(self) -> None:
        self._fit = True
        self._offset = QPointF(0.0, 0.0)
        self.update()
        self.zoom_changed.emit(self.effective_scale())

    def actual_size(self) -> None:
        self._fit = False
        self._scale = 1.0
        self._offset = QPointF(0.0, 0.0)
        self.update()
        self.zoom_changed.emit(1.0)

    def rotate(self, degrees: int = 90) -> None:
        if not self.has_image():
            return
        self._rotation = (self._rotation + degrees) % 360
        self.update()

    def zoom_by(self, factor: float) -> None:
        if not self.has_image():
            return
        self._fit = False
        self._scale = max(self.MIN_SCALE, min(self.MAX_SCALE, self._scale * factor))
        self._clamp_offset()
        self.update()
        self.zoom_changed.emit(self._scale)

    def effective_scale(self) -> float:
        if not self.has_image():
            return 1.0
        if self._fit:
            return self._fit_scale()
        return self._scale

    def _rotated_size(self) -> tuple[float, float]:
        width, height = float(self._image.width()), float(self._image.height())
        if self._rotation in (90, 270):
            width, height = height, width
        return max(1.0, width), max(1.0, height)

    def _fit_scale(self) -> float:
        width, height = self._rotated_size()
        return max(
            self.MIN_SCALE,
            min(self.MAX_SCALE, min(self.width() / width, self.height() / height) * 0.96),
        )

    def _clamp_offset(self) -> None:
        width, height = self._rotated_size()
        scale = self.effective_scale()
        drawn_w, drawn_h = width * scale, height * scale
        max_x = max(0.0, (drawn_w - self.width()) / 2.0)
        max_y = max(0.0, (drawn_h - self.height()) / 2.0)
        self._offset.setX(max(-max_x, min(max_x, self._offset.x())))
        self._offset.setY(max(-max_y, min(max_y, self._offset.y())))

    # ----------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#000000"))
        if self._image.isNull():
            painter.end()
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        scale = self.effective_scale()
        width, height = self._rotated_size()
        painter.translate(self.width() / 2.0 + self._offset.x(), self.height() / 2.0 + self._offset.y())
        painter.rotate(self._rotation)
        target = QRectF(-width * scale / 2.0, -height * scale / 2.0, width * scale, height * scale)
        painter.setOpacity(1.0)
        painter.drawImage(target, self._image)
        painter.end()

    # ---------------------------------------------------------------- input
    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._image.isNull():
            return
        delta = event.angleDelta().y()
        if delta:
            self.zoom_by(1.14 if delta > 0 else 1 / 1.14)
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.has_image():
            self._drag_origin = event.position().toPoint()
            self._drag_offset = QPointF(self._offset)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.position().toPoint() - self._drag_origin
            self._offset = QPointF(
                self._drag_offset.x() + delta.x(),
                self._drag_offset.y() + delta.y(),
            )
            self._clamp_offset()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_origin is not None:
            self._drag_origin = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._fit:
                self.actual_size()
            else:
                self.fit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ImageViewer(QWidget):
    back_requested = Signal()
    media_changed = Signal(object)
    favorite_toggled = Signal()

    def __init__(self, config, database=None, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ImageViewer")
        self.setStyleSheet("QWidget#ImageViewer{background:#000000;}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.config = config
        self.db = database
        self.media_manager = media_manager
        self._siblings: list[str] = []
        self._index = -1
        self._current: dict[str, Any] | None = None
        self._accent = str(config.get("theme.accent", "#00D6A3") or "#00D6A3")
        self._build_ui()
        self._shortcuts = self._build_shortcuts()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = QFrame(self)
        self.topbar.setObjectName("ImageViewerBar")
        self.topbar.setFixedHeight(56)
        self.topbar.setStyleSheet(
            "QFrame#ImageViewerBar{background:#040404;border-bottom:1px solid #141414;}"
        )
        bar = QHBoxLayout(self.topbar)
        bar.setContentsMargins(10, 8, 12, 8)
        bar.setSpacing(6)

        self.back_button = IconButton("arrow-left", "Back", size=34, icon_size=18, object_name="PlayerIcon", parent=self.topbar)
        self.back_button.clicked.connect(self.back_requested.emit)
        bar.addWidget(self.back_button)

        self.title_label = ElidedLabel("", self.topbar)
        self.title_label.setStyleSheet("color:#F0F0F0;font-size:14px;font-weight:600;")
        bar.addWidget(self.title_label, 1)

        self.counter_label = QLabel("", self.topbar)
        self.counter_label.setStyleSheet("color:#7A7A7A;font-size:11px;")
        bar.addWidget(self.counter_label)

        bar.addSpacing(8)
        for name, tip, slot in (
            ("zoom-out", "Zoom out", lambda: self.canvas.zoom_by(1 / 1.2)),
            ("zoom-in", "Zoom in", lambda: self.canvas.zoom_by(1.2)),
            ("scan", "Fit to window", lambda: self.canvas.fit()),
            ("rotate-cw", "Rotate 90°", lambda: self.canvas.rotate()),
        ):
            button = IconButton(name, tip, size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
            button.clicked.connect(slot)
            bar.addWidget(button)

        self.zoom_label = QLabel("100%", self.topbar)
        self.zoom_label.setFixedWidth(52)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.zoom_label.setStyleSheet("color:#8A8A8A;font-size:11px;")
        bar.addWidget(self.zoom_label)

        self.favorite_button = IconButton("heart", "Favorite", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.favorite_button.setCheckable(True)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        bar.addWidget(self.favorite_button)

        self.open_button = IconButton("external-link", "Open in default app", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.open_button.clicked.connect(self._open_external)
        bar.addWidget(self.open_button)

        self.prev_button = IconButton("chevron-left", "Previous image", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.prev_button.clicked.connect(self.previous)
        bar.addWidget(self.prev_button)

        self.next_button = IconButton("chevron-right", "Next image", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.next_button.clicked.connect(self.next)
        bar.addWidget(self.next_button)

        root.addWidget(self.topbar)

        self.canvas = _ImageCanvas(self)
        self.canvas.zoom_changed.connect(self._on_zoom)
        root.addWidget(self.canvas, 1)

        self.bottom = QFrame(self)
        self.bottom.setObjectName("ImageViewerFoot")
        self.bottom.setFixedHeight(36)
        self.bottom.setStyleSheet(
            "QFrame#ImageViewerFoot{background:#040404;border-top:1px solid #141414;}"
        )
        foot = QHBoxLayout(self.bottom)
        foot.setContentsMargins(14, 6, 14, 6)
        self.info_label = QLabel("", self.bottom)
        self.info_label.setStyleSheet("color:#6E6E6E;font-size:10px;")
        foot.addWidget(self.info_label, 1)
        self.hint_label = QLabel("Scroll to zoom · drag to pan · double-click to toggle fit", self.bottom)
        self.hint_label.setStyleSheet("color:#4E4E4E;font-size:10px;")
        foot.addWidget(self.hint_label)
        root.addWidget(self.bottom)

    def _build_shortcuts(self) -> list[QShortcut]:
        bindings = [
            ("Escape", self.back_requested.emit),
            ("Left", self.previous),
            ("Right", self.next),
            ("+", lambda: self.canvas.zoom_by(1.2)),
            ("-", lambda: self.canvas.zoom_by(1 / 1.2)),
            ("0", self.canvas.fit),
            ("R", self.canvas.rotate),
        ]
        result = []
        for key, slot in bindings:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(slot)
            result.append(shortcut)
        return result

    # ------------------------------------------------------------------ public
    def open_image(self, path: str, siblings: Iterable[str] | None = None, index: int | None = None) -> bool:
        path = os.path.abspath(str(path))
        if not os.path.exists(path):
            Toast.show_message(self, "Image not found.", "alert-circle")
            return False
        if siblings is not None:
            self._siblings = [os.path.abspath(str(p)) for p in siblings]
        else:
            folder = Path(path).parent
            try:
                self._siblings = sorted(
                    str(p)
                    for p in folder.iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTS
                )
            except OSError:
                self._siblings = [path]
        if path not in self._siblings:
            self._siblings.insert(0, path)
        self._index = self._siblings.index(path) if index is None else max(0, min(int(index), len(self._siblings) - 1))
        return self._load(self._siblings[self._index] if self._siblings else path)

    def previous(self) -> None:
        if len(self._siblings) <= 1:
            return
        self._index = (self._index - 1) % len(self._siblings)
        self._load(self._siblings[self._index])

    def next(self) -> None:
        if len(self._siblings) <= 1:
            return
        self._index = (self._index + 1) % len(self._siblings)
        self._load(self._siblings[self._index])

    def _load(self, path: str) -> bool:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            Toast.show_message(self, f"Could not open {Path(path).name}.", "image-off", 4000)
            return False
        self.canvas.set_image(image, fit=True)
        media = None
        if self.db is not None:
            try:
                media = self.db.media_by_path(path)
            except Exception:
                media = None
        media = dict(media or {})
        media.setdefault("path", path)
        media.setdefault("title", clean_title(Path(path).name))
        media.setdefault("kind", "image")
        self._current = media
        self.title_label.setText(str(media.get("title") or Path(path).name))
        self.favorite_button.blockSignals(True)
        self.favorite_button.setChecked(bool(media.get("favorite")))
        self.favorite_button.blockSignals(False)
        self._refresh_meta(image)
        self.media_changed.emit(media)
        return True

    def _refresh_meta(self, image: QImage) -> None:
        if not self._current:
            return
        path = str(self._current.get("path") or "")
        try:
            size = format_size(os.path.getsize(path))
        except OSError:
            size = "—"
        self.counter_label.setText(f"{self._index + 1} / {len(self._siblings)}")
        self.info_label.setText(
            f"{image.width()} × {image.height()} px    ·    {size}    ·    {ext_label(path)}"
        )
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)

    def _on_zoom(self, scale: float) -> None:
        self.zoom_label.setText(f"{int(round(scale * 100))}%")

    # ---------------------------------------------------------------- actions
    def _toggle_favorite(self) -> None:
        if not self._current:
            return
        media_id = int(self._current.get("id") or 0)
        if media_id <= 0 and self.media_manager is not None:
            row = self.media_manager.ensure_media(str(self._current.get("path") or ""))
            if row:
                media_id = int(row.get("id") or 0)
                self._current["id"] = media_id
        if media_id <= 0:
            Toast.show_message(self, "This image is not in your library yet.", "info")
            return
        try:
            favorite = (
                self.media_manager.toggle_favorite(media_id)
                if self.media_manager is not None
                else self.db.toggle_favorite(media_id)
            )
        except Exception:
            log.exception("Favorite toggle failed")
            return
        self._current["favorite"] = 1 if favorite else 0
        self.favorite_button.blockSignals(True)
        self.favorite_button.setChecked(bool(favorite))
        self.favorite_button.blockSignals(False)
        self.favorite_toggled.emit()
        Toast.show_message(self, "Added to favorites" if favorite else "Removed from favorites", "heart")

    def _open_external(self) -> None:
        if not self._current:
            return
        from app.utils import open_path

        if not open_path(str(self._current.get("path") or "")):
            Toast.show_message(self, "Could not open the file externally.", "alert-circle")

    def shutdown(self) -> None:
        self.canvas.clear()
