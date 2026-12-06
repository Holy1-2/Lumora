"""Reusable interface primitives for Lumora's restrained visual language."""

from __future__ import annotations

import math
from typing import Callable, Iterable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.icons import icon, pixmap
from app.theme import font, with_alpha


def accent_color() -> QColor:
    return QApplication.palette().color(QApplication.palette().ColorRole.Highlight)


def muted_color() -> QColor:
    return QApplication.palette().color(QApplication.palette().ColorRole.PlaceholderText)


def text_color() -> QColor:
    return QApplication.palette().color(QApplication.palette().ColorRole.WindowText)


def border_color() -> QColor:
    return QApplication.palette().color(QApplication.palette().ColorRole.Mid)


def icon_label(name: str, color: str = "#888888", size: int = 18) -> QLabel:
    label = QLabel()
    label.setPixmap(pixmap(name, color, size))
    label.setFixedSize(size, size)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return label


class IconButton(QPushButton):
    def __init__(
        self,
        icon_name: str,
        tooltip: str = "",
        *,
        size: int = 32,
        icon_size: int = 18,
        color: str = "#C7C7C7",
        checked_color: str | None = None,
        object_name: str = "IconButton",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setFixedSize(size, size)
        self.setIconSize(QSize(icon_size, icon_size))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._icon_name = icon_name
        self._color = color
        self._checked_color = checked_color or "#00D6A3"
        self._icon_size = icon_size
        if tooltip:
            self.setToolTip(tooltip)
        self.toggled.connect(self._refresh_icon)
        self.setIcon(icon(self._icon_name, self._effective_color(), self._icon_size))

    def _effective_color(self) -> str:
        if not self.isEnabled():
            return "#4E4E4E"
        if self.isCheckable() and self.isChecked():
            return self._checked_color
        return self._color

    def _refresh_icon(self) -> None:
        self.setIcon(icon(self._icon_name, self._effective_color(), self._icon_size))

    def set_icon_name(self, name: str) -> None:
        self._icon_name = name
        self._refresh_icon()

    def set_colors(self, color: str, checked_color: str | None = None) -> None:
        self._color = color
        if checked_color:
            self._checked_color = checked_color
        self._refresh_icon()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self._refresh_icon()

    def setChecked(self, checked: bool) -> None:  # noqa: N802 - Qt API
        super().setChecked(checked)
        self._refresh_icon()


class WindowButton(QPushButton):
    def __init__(self, icon_name: str, tooltip: str, close: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WindowClose" if close else "WindowControl")
        self.setFixedSize(46, 36)
        self.setIcon(icon(icon_name, "#B0B0B0", 16))
        self.setIconSize(QSize(16, 16))
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)


class SearchInput(QLineEdit):
    def __init__(self, placeholder: str = "Search your library", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchInput")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(False)
        leading = self.addAction(icon("search", "#6F6F6F", 16), QLineEdit.ActionPosition.LeadingPosition)
        leading.setToolTip("")
        self._clear_action = self.addAction(icon("x", "#7A7A7A", 14), QLineEdit.ActionPosition.TrailingPosition)
        self._clear_action.setToolTip("Clear search")
        self._clear_action.triggered.connect(self.clear)
        self._clear_action.setVisible(False)
        self.textChanged.connect(lambda text: self._clear_action.setVisible(bool(text)))
        self.setMinimumWidth(260)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape and self.text():
            self.clear()
            event.accept()
            return
        super().keyPressEvent(event)


class KbdChip(QLabel):
    def __init__(self, text: str = "Ctrl K", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("KbdChip")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QLabel#KbdChip{background:#0C0C0C;border:1px solid #242424;border-radius:5px;"
            "color:#787878;padding:2px 7px;font-size:10px;font-weight:600;}"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


class ToggleSwitch(QAbstractButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._offset = 0.0
        self._animation = QPropertyAnimation(self, b"offset", self)
        self._animation.setDuration(130)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = max(0.0, min(1.0, value))
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def _animate(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        self._offset = 1.0 if checked else 0.0
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(38, 22)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = accent_color()
        off = QColor("#2A2A2A")
        track = QColor(
            int(off.red() + (accent.red() - off.red()) * self._offset),
            int(off.green() + (accent.green() - off.green()) * self._offset),
            int(off.blue() + (accent.blue() - off.blue()) * self._offset),
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track if self.isEnabled() else QColor("#1A1A1A"))
        painter.drawRoundedRect(QRectF(0, 1, 38, 20), 10, 10)
        knob_x = 3 + self._offset * 18
        painter.setBrush(QColor("#FFFFFF") if self.isEnabled() else QColor("#555555"))
        painter.drawEllipse(QRectF(knob_x, 3, 16, 16))
        painter.end()


class SegmentedControl(QFrame):
    changed = Signal(str)

    def __init__(
        self,
        options: Iterable[tuple[str, str, str | None]],
        *,
        parent: QWidget | None = None,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        self.setStyleSheet(
            "QFrame#Segmented{background:#0B0B0B;border:1px solid #1E1E1E;border-radius:8px;}"
            "QPushButton#Segment{background:transparent;border:none;border-radius:6px;color:#7D7D7D;"
            f"padding:0px {8 if compact else 11}px;font-size:12px;font-weight:500;}}"
            "QPushButton#Segment:hover{color:#E8E8E8;background:#151515;}"
            "QPushButton#Segment:checked{background:#16251F;color:#00D6A3;}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(1)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        self._options: dict[str, tuple[str, str | None]] = {}
        for value, label, icon_name in options:
            button = QPushButton(label)
            button.setObjectName("Segment")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(24 if compact else 27)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if icon_name:
                button.setIcon(icon(icon_name, "#7D7D7D", 15))
                button.setIconSize(QSize(15, 15))
                button.setText("")
                button.setToolTip(label)
                button.setFixedWidth(32 if compact else 35)
            button.clicked.connect(lambda _=False, v=value: self._on_clicked(v))
            self._group.addButton(button)
            self._buttons[value] = button
            self._options[value] = (label, icon_name)
            layout.addWidget(button)
        self._current = ""
        if self._buttons:
            first = next(iter(self._buttons))
            self._buttons[first].setChecked(True)
            self._current = first

    def _on_clicked(self, value: str) -> None:
        if value == self._current:
            return
        self._current = value
        self._refresh_icons(value)
        self.changed.emit(value)

    def _refresh_icons(self, active: str) -> None:
        accent = accent_color().name()
        for value, button in self._buttons.items():
            icon_name = self._options[value][1]
            if icon_name:
                button.setIcon(icon(icon_name, accent if value == active else "#7D7D7D", 15))

    def current(self) -> str:
        return self._current

    def set_current(self, value: str, emit: bool = False) -> None:
        if value not in self._buttons:
            return
        if self._current == value and self._buttons[value].isChecked():
            return
        self._current = value
        self._buttons[value].setChecked(True)
        self._refresh_icons(value)
        if emit:
            self.changed.emit(value)

    def set_enabled_value(self, value: str, enabled: bool) -> None:
        if value in self._buttons:
            self._buttons[value].setEnabled(enabled)


class SeekSlider(QWidget):
    seek_preview = Signal(float)
    seek_committed = Signal(float)
    hovering = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._duration = 0.0
        self._position = 0.0
        self._buffered = 0.0
        self._dragging = False
        self._hover = False
        self._hover_x = 0.0
        self.setMinimumHeight(28)
        self.setMaximumHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(400, 28)

    def set_duration(self, duration: float) -> None:
        self._duration = max(0.0, float(duration or 0))
        self.update()

    def set_position(self, position: float) -> None:
        position = max(0.0, min(float(position or 0), self._duration) if self._duration else max(0.0, float(position or 0)))
        if abs(position - self._position) < 0.01:
            return
        self._position = position
        self.update()

    def set_buffered(self, buffered: float) -> None:
        buffered = max(0.0, float(buffered or 0))
        if abs(buffered - self._buffered) < 0.5:
            return
        self._buffered = buffered
        self.update()

    def position(self) -> float:
        return self._position

    def duration(self) -> float:
        return self._duration

    def _track_rect(self) -> QRectF:
        return QRectF(0, self.height() - 8, self.width(), 4)

    def _ratio_for_x(self, x: float) -> float:
        width = max(1, self.width())
        return max(0.0, min(1.0, x / width))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self._track_rect()
        base = QColor("#242424")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(base)
        painter.drawRoundedRect(track, 2, 2)

        if self._duration > 0:
            buffered_ratio = max(0.0, min(1.0, self._buffered / self._duration))
            if buffered_ratio > 0:
                painter.setBrush(QColor("#3D3D3D"))
                painter.drawRoundedRect(QRectF(track.x(), track.y(), track.width() * buffered_ratio, track.height()), 2, 2)
            ratio = max(0.0, min(1.0, self._position / self._duration))
            accent = accent_color()
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(track.x(), track.y(), track.width() * ratio, track.height()), 2, 2)
            if self._hover or self._dragging:
                x = track.width() * ratio
                painter.setBrush(QColor("#FFFFFF"))
                painter.drawEllipse(QRectF(x - 5.5, track.center().y() - 5.5, 11, 11))
        if self._hover or self._dragging:
            self._paint_bubble(painter)
        painter.end()

    def _paint_bubble(self, painter: QPainter) -> None:
        if self._duration <= 0:
            return
        ratio = self._ratio_for_x(self._hover_x)
        value = ratio * self._duration
        from app.utils import format_duration

        text = format_duration(value)
        metrics = QFontMetrics(font(10, 600))
        width = metrics.horizontalAdvance(text) + 14
        x = max(0.0, min(self.width() - width, self._hover_x - width / 2))
        rect = QRectF(x, 0, width, 18)
        painter.setPen(QPen(QColor("#303030"), 1))
        painter.setBrush(QColor("#151515"))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor("#D8D8D8"))
        painter.setFont(font(10, 600))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            self._hover = True
            self._hover_x = event.position().x()
            value = self._ratio_for_x(self._hover_x) * self._duration
            self._position = value
            self.update()
            self.seek_preview.emit(value)
            self.hovering.emit(value)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._hover = True
        self._hover_x = event.position().x()
        if self._duration > 0:
            if self._dragging:
                value = self._ratio_for_x(self._hover_x) * self._duration
                self._position = value
                self.seek_preview.emit(value)
            self.hovering.emit(self._ratio_for_x(self._hover_x) * self._duration)
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            value = self._ratio_for_x(event.position().x()) * self._duration
            self._position = value
            self.update()
            self.seek_committed.emit(value)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if not self._dragging:
            self._hover = False
            self.update()
        super().leaveEvent(event)


class BusyIndicator(QWidget):
    def __init__(self, parent: QWidget | None = None, size: int = 16) -> None:
        super().__init__(parent)
        self._angle = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(28)
        self._timer.timeout.connect(self._tick)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

    def start(self) -> None:
        self.show()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(2, 2, self.width() - 4, self.height() - 4)
        painter.setPen(QPen(QColor("#262626"), 2))
        painter.drawEllipse(rect)
        painter.setPen(QPen(accent_color(), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect, -self._angle * 16, 100 * 16)
        painter.end()


class SectionHeader(QWidget):
    view_all = Signal()

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        *,
        action_text: str = "See all",
        show_action: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("SectionTitle")
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("Muted")
        self.subtitle_label.setStyleSheet("font-size:12px;")
        self.subtitle_label.setVisible(bool(subtitle))
        text_box.addWidget(self.title_label)
        text_box.addWidget(self.subtitle_label)
        layout.addLayout(text_box)
        layout.addStretch(1)
        self.action_button = QPushButton(action_text)
        self.action_button.setObjectName("Ghost")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.setIcon(icon("arrow-right", "#777777", 14))
        self.action_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.action_button.setVisible(show_action)
        self.action_button.clicked.connect(self.view_all.emit)
        layout.addWidget(self.action_button)

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))


class EmptyState(QWidget):
    action = Signal()

    def __init__(
        self,
        icon_name: str = "file",
        title: str = "Nothing here yet",
        description: str = "",
        action_text: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(24, 32, 24, 32)
        self._layout.setSpacing(10)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label = QLabel()
        self.icon_label.setPixmap(pixmap(icon_name, "#3B3B3B", 30))
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title_label = QLabel(title)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet("font-size:15px;font-weight:600;color:#DADADA;")
        self._layout.addWidget(self.title_label)
        self.description_label = QLabel(description)
        self.description_label.setObjectName("Muted")
        self.description_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.description_label.setWordWrap(True)
        self.description_label.setMaximumWidth(420)
        self.description_label.setStyleSheet("font-size:12px;")
        self._layout.addWidget(self.description_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.action_button = QPushButton(action_text)
        self.action_button.setObjectName("Secondary")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.setVisible(bool(action_text))
        self.action_button.clicked.connect(self.action.emit)
        self._layout.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_content(self, icon_name: str, title: str, description: str, action_text: str = "") -> None:
        self.icon_label.setPixmap(pixmap(icon_name, "#3B3B3B", 30))
        self.title_label.setText(title)
        self.description_label.setText(description)
        self.action_button.setText(action_text)
        self.action_button.setVisible(bool(action_text))


class AnimatedStackedWidget(QStackedWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.animation_enabled = True

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if index == self.currentIndex() or not self.animation_enabled or self.count() == 0:
            super().setCurrentIndex(index)
            return
        super().setCurrentIndex(index)
        widget = self.widget(index)
        if widget is None:
            return
        effect = widget.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", widget)
        animation.setDuration(150)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda w=widget: self._clear_effect(w))
        widget.setProperty("_lumora_fade", animation)
        animation.start()

    @staticmethod
    def _clear_effect(widget: QWidget) -> None:
        widget.setGraphicsEffect(None)


class HLine(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Hairline")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedHeight(1)


class Pill(QLabel):
    def __init__(self, text: str = "", accent: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("AccentBadge" if accent else "Badge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setToolTip(text)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        self.setToolTip(text)
        self._update_elide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_elide()

    def _update_elide(self) -> None:
        metrics = QFontMetrics(self.font())
        super().setText(metrics.elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(10, self.width())))


class Toast(QFrame):
    """Transient feedback anchored to the bottom center of a parent widget."""

    def __init__(self, parent: QWidget, text: str, icon_name: str = "check-circle", duration: int = 3200) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._duration = duration
        self._closing = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(10)
        self._icon = QLabel()
        self._icon.setPixmap(pixmap(icon_name, "#00D6A3", 17))
        self._icon.setFixedSize(17, 17)
        layout.addWidget(self._icon)
        self._label = QLabel(text)
        self._label.setStyleSheet("color:#EDEDED;font-size:12px;")
        self._label.setWordWrap(True)
        self._label.setMaximumWidth(420)
        layout.addWidget(self._label, 1)
        self._close = IconButton("x", "Dismiss", size=24, icon_size=13, color="#777777", parent=self)
        self._close.clicked.connect(self.dismiss)
        layout.addWidget(self._close)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(170)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.adjustSize()
        self.setFixedWidth(min(480, max(300, self.sizeHint().width())))

    @classmethod
    def show_message(
        cls,
        parent: QWidget,
        text: str,
        icon_name: str = "check-circle",
        duration: int = 3200,
    ) -> "Toast":
        existing = getattr(parent, "_lumora_toast", None)
        if isinstance(existing, Toast):
            try:
                existing._force_remove()
            except RuntimeError:
                pass
        toast = cls(parent, text, icon_name, duration)
        parent.setProperty("_lumora_toast", toast)
        toast.show()
        toast.raise_()
        toast._reposition()
        toast._fade_in()
        return toast

    def _fade_in(self) -> None:
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        QTimer.singleShot(self._duration, self.dismiss)

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if not parent:
            return
        self.adjustSize()
        width = min(480, max(300, self.sizeHint().width()))
        self.setFixedWidth(width)
        x = max(16, (parent.width() - self.width()) // 2)
        y = parent.height() - self.height() - 34
        self.move(x, y)

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._fade.stop()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.setDuration(220)
        try:
            self._fade.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        self._fade.finished.connect(self._finish_close)
        self._fade.start()

    def _finish_close(self) -> None:
        parent = self.parentWidget()
        if parent is not None and getattr(parent, "_lumora_toast", None) is self:
            parent.setProperty("_lumora_toast", None)
        self.deleteLater()

    def _force_remove(self) -> None:
        parent = self.parentWidget()
        if parent is not None and getattr(parent, "_lumora_toast", None) is self:
            parent.setProperty("_lumora_toast", None)
        self.hide()
        self.deleteLater()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)


def make_menu(parent: QWidget | None = None) -> QMenu:
    menu = QMenu(parent)
    menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.NoDropShadowWindowHint)
    return menu


def add_menu_action(
    menu: QMenu,
    text: str,
    *,
    icon_name: str | None = None,
    callback: Callable[[], None] | None = None,
    shortcut: str = "",
    checkable: bool = False,
    checked: bool = False,
    enabled: bool = True,
) -> None:
    action = menu.addAction(text)
    if icon_name:
        action.setIcon(icon(icon_name, "#A8A8A8", 15))
    if shortcut:
        action.setShortcut(shortcut)
    action.setCheckable(checkable)
    action.setChecked(checked)
    action.setEnabled(enabled)
    if callback:
        action.triggered.connect(lambda _=False, fn=callback: fn())


def menu_separator(menu: QMenu) -> None:
    menu.addSeparator()


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


class ClickableLabel(QLabel):
    clicked = Signal()

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)
