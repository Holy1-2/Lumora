"""The video canvas.

For libmpv this widget is the native parent window; mpv paints into it.  For
the Qt Multimedia fallback it paints decoded video frames itself, including a
subtitle overlay and letterboxing.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

log = logging.getLogger(__name__)


class VideoSurface(QWidget):
    clicked = Signal()
    double_clicked = Signal()
    right_clicked = Signal(QPoint)
    wheel_step = Signal(int)
    wheel_seek = Signal(int)
    mouse_activity = Signal()
    seek_drag_started = Signal()
    seek_dragged = Signal(float)  # seconds, relative to drag origin
    seek_committed = Signal(float)
    frame_size_changed = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VideoSurface")
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet("background:#000000;")
        self._engine: Any = None
        self._sink = None
        self._frame = QImage()
        self._frame_size = QSize()
        self._aspect = "Default"
        self._subtitle = ""
        self._subtitle_visible = True
        self._subtitle_style = {
            "font_size": 42,
            "font_family": "Segoe UI",
            "color": "#F5F5F5",
            "border_color": "#000000",
            "border_size": 2.0,
            "position": 95,
            "bold": False,
        }
        self._pressed = False
        self._press_pos = QPoint()
        self._press_time = 0.0
        self._dragging = False
        self._drag_seconds = 0.0
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(190)
        self._click_timer.timeout.connect(self.clicked.emit)

    # ------------------------------------------------------------------ bind
    def bind_engine(self, engine: Any) -> None:
        self._engine = engine
        try:
            engine.video_sink_changed.connect(self._attach_sink)
        except Exception:
            pass
        self._attach_sink()

    def _attach_sink(self) -> None:
        sink = getattr(self._engine, "video_sink", None)
        if sink is None or sink is self._sink:
            return
        if self._sink is not None:
            try:
                self._sink.videoFrameChanged.disconnect(self._on_frame)
            except (RuntimeError, TypeError):
                pass
        self._sink = sink
        try:
            sink.videoFrameChanged.connect(self._on_frame)
        except (RuntimeError, TypeError):
            pass

    def _on_frame(self, frame) -> None:
        try:
            if frame is None or not frame.isValid():
                return
            # Convert first: hardware-backed frames only expose their size via
            # the mapped image, and QVideoFrameFormat uses frameSize(), not
            # size().  Asking for the wrong attribute used to abort here
            # silently, which left the stage black while audio kept playing.
            image = frame.toImage()
            if image is None or image.isNull():
                return
            size = image.size()
            if size != self._frame_size and size.isValid():
                self._frame_size = size
                self.frame_size_changed.emit(size.width(), size.height())
            self._frame = image
            self.update()
        except Exception:
            log.debug("Could not paint video frame", exc_info=True)

    # --------------------------------------------------------------- styling
    def set_aspect_mode(self, aspect: str) -> None:
        self._aspect = aspect or "Default"
        self.update()

    def set_subtitle_style(self, style: dict[str, Any]) -> None:
        self._subtitle_style.update(style)
        self.update()

    def set_subtitles_visible(self, visible: bool) -> None:
        self._subtitle_visible = bool(visible)
        if not visible:
            self.set_subtitle("")

    def set_subtitle(self, text: str) -> None:
        text = text or ""
        if text == self._subtitle:
            return
        self._subtitle = text
        self.update()

    def clear_frame(self) -> None:
        self._frame = QImage()
        self._frame_size = QSize()
        self.update()

    def has_frame(self) -> bool:
        return not self._frame.isNull()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(960, 540)

    # ---------------------------------------------------------------- painting
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(self.rect(), QColor("#000000"))
        if not self._frame.isNull():
            self._paint_frame(painter)
        self._paint_subtitle(painter)
        if self._dragging:
            self._paint_drag_preview(painter)
        painter.end()

    def _target_rect(self) -> QRectF:
        if self._frame.isNull():
            return QRectF(self.rect())
        frame_size = self._frame.size()
        ratio = frame_size.width() / max(1, frame_size.height())
        mapping = {
            "16:9": 16 / 9,
            "4:3": 4 / 3,
            "21:9": 21 / 9,
            "1:1": 1.0,
            "9:16": 9 / 16,
            "2.39:1": 2.39,
        }
        target = mapping.get(self._aspect)
        if target:
            ratio = target
        widget_ratio = self.width() / max(1, self.height())
        if ratio > widget_ratio:
            width = float(self.width())
            height = width / ratio
        else:
            height = float(self.height())
            width = height * ratio
        x = (self.width() - width) / 2
        y = (self.height() - height) / 2
        return QRectF(x, y, width, height)

    def _paint_frame(self, painter: QPainter) -> None:
        rect = self._target_rect()
        painter.drawImage(rect, self._frame)

    def _paint_subtitle(self, painter: QPainter) -> None:
        if not self._subtitle_visible or not self._subtitle:
            return
        style = self._subtitle_style
        size = int(style.get("font_size", 42))
        # 42 is tuned for a 1080p frame; keep the same visual proportion here.
        pixel_size = max(13, int(size * self.height() / 900))
        font = QFont(str(style.get("font_family", "Segoe UI")))
        font.setPixelSize(pixel_size)
        font.setWeight(QFont.Weight.DemiBold if style.get("bold") else QFont.Weight.Medium)
        metrics = QFontMetrics(font)
        lines = self._subtitle.split("\n")
        line_height = metrics.height() + 2
        width = max(metrics.horizontalAdvance(line) for line in lines) if lines else 0
        max_width = int(self.width() * 0.88)
        if width > max_width and self.width() > 0:
            scale = max_width / max(1, width)
            font.setPixelSize(max(11, int(pixel_size * scale)))
            metrics = QFontMetrics(font)
            line_height = metrics.height() + 2
            width = max(metrics.horizontalAdvance(line) for line in lines)

        bottom = self.height() * float(style.get("position", 95)) / 100.0
        total_height = line_height * len(lines)
        top = min(self.height() - total_height - 12, bottom - total_height)
        left = (self.width() - width) / 2
        path = QPainterPath()
        y = top + metrics.ascent()
        for line in lines:
            path.addText(left, y, font, line)
            y += line_height

        border_size = float(style.get("border_size", 2.0))
        if border_size > 0:
            pen = QPen(QColor(str(style.get("border_color", "#000000"))))
            pen.setWidthF(max(1.0, border_size * 2.0))
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(str(style.get("color", "#F5F5F5"))))
        painter.drawPath(path)

    def _paint_drag_preview(self, painter: QPainter) -> None:
        seconds = self._drag_seconds
        sign = "+" if seconds >= 0 else "−"
        text = f"{sign}{abs(seconds):.0f}s"
        font = QFont(str(self._subtitle_style.get("font_family", "Segoe UI")))
        font.setPixelSize(20)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 40
        rect = QRectF((self.width() - width) / 2, self.height() / 2 - 24, width, 48)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(8, 8, 8, 205))
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(QColor("#F1F1F1"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------------ input
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.mouse_activity.emit()
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._press_pos = event.position().toPoint()
            self._press_time = time.time()
            self._dragging = False
            self._drag_seconds = 0.0
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.mouse_activity.emit()
        if self._pressed:
            delta_x = event.position().x() - self._press_pos.x()
            if not self._dragging and abs(delta_x) > 12:
                self._dragging = True
                self.setCursor(Qt.CursorShape.SizeHorCursor)
                self.seek_drag_started.emit()
            if self._dragging:
                duration = float(getattr(self._engine, "duration", 0) or 0)
                width = max(1, self.width())
                self._drag_seconds = (delta_x / width) * duration if duration > 0 else delta_x / 8.0
                self.seek_dragged.emit(self._drag_seconds)
                self.update()
                event.accept()
                return
        if self.cursor().shape() == Qt.CursorShape.SizeHorCursor and not self._pressed:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            if self._dragging:
                self._dragging = False
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.seek_committed.emit(self._drag_seconds)
                self._drag_seconds = 0.0
                self.update()
            elif time.time() - self._press_time < 0.5:
                if not self._click_timer.isActive():
                    self._click_timer.start()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        self.mouse_activity.emit()
        step = 1 if event.angleDelta().y() > 0 else -1
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.wheel_seek.emit(step)
        else:
            self.wheel_step.emit(step)
        event.accept()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.mouse_activity.emit()
        super().leaveEvent(event)
