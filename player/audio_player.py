"""Lumora's music page.

The audio experience is built around a painted record sleeve rather than a
video canvas: metadata, artwork, a ten-band equalizer and an honest queue are
all part of the same black stage.  Playback still runs through the shared
libmpv/Qt Multimedia engine, with the MPV output attached to a tiny hidden
native window so audio-only playback never paints over the interface.
"""

from __future__ import annotations

import logging
import os
import random
from pathlib import Path
from typing import Any, Callable, Iterable

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from app.constants import AUDIO_EXTS
from app.icons import icon, pixmap
from app.utils import (
    clean_title,
    format_duration,
    format_duration_compact,
    kind_for_path,
    natural_key,
    normalize_path,
    path_key,
    reveal_in_explorer,
    short_path,
    supported_extension,
)
from player.artwork import AlbumArtwork
from player.engine import PlaybackEngine, create_engine, qt_available
from player.equalizer import EqualizerWidget, build_filter_string
from services.playback_history import PlaybackHistoryService, PlaybackSession
from ui.widgets import (
    ElidedLabel,
    HLine,
    IconButton,
    Pill,
    SeekSlider,
    Toast,
    add_menu_action,
    make_menu,
    menu_separator,
)

log = logging.getLogger(__name__)

SEEK_BUTTON_SECONDS = 10.0


def _accent_from(config) -> str:
    value = str(config.get("theme.accent", "#00D6A3") or "#00D6A3")
    return value if QColor(value).isValid() else "#00D6A3"


# ---------------------------------------------------------------------------
# Resume strip


class ResumeStrip(QFrame):
    action_requested = Signal()
    secondary_requested = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ResumeStrip")
        self.setStyleSheet(
            "QFrame#ResumeStrip{background:#07110E;border:1px solid #13261F;"
            "border-radius:9px;}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(10)

        self._icon = QLabel()
        self._icon.setFixedSize(16, 16)
        layout.addWidget(self._icon)
        self._label = QLabel("")
        self._label.setStyleSheet("color:#BFD8CF;font-size:11px;")
        layout.addWidget(self._label, 1)

        self._action = QPushButton("Resume")
        self._action.setObjectName("Primary")
        self._action.setCursor(Qt.CursorShape.PointingHandCursor)
        self._action.setFixedHeight(26)
        self._action.clicked.connect(self._trigger_action)
        layout.addWidget(self._action)

        self._secondary = QPushButton("Start over")
        self._secondary.setObjectName("Secondary")
        self._secondary.setCursor(Qt.CursorShape.PointingHandCursor)
        self._secondary.setFixedHeight(26)
        self._secondary.clicked.connect(self._trigger_secondary)
        layout.addWidget(self._secondary)

        self._close = IconButton(
            "x", "Dismiss", size=24, icon_size=12, color="#6F8A81", parent=self
        )
        self._close.clicked.connect(self._trigger_dismiss)
        layout.addWidget(self._close)
        self.hide()

    def show_resume(self, position: float, duration: float, title: str = "") -> None:
        self._icon.setPixmap(pixmap("history", "#00D6A3", 16))
        detail = f"Resume at {format_duration(position)}"
        if duration > position > 0:
            detail += f" · {format_duration(duration - position)} left"
        if title:
            detail = f"{title} · {detail}"
        self._label.setText(detail)
        self.show()

    def _trigger_action(self) -> None:
        self.hide()
        self.action_requested.emit()

    def _trigger_secondary(self) -> None:
        self.hide()
        self.secondary_requested.emit()

    def _trigger_dismiss(self) -> None:
        self.hide()
        self.dismissed.emit()


# ---------------------------------------------------------------------------
# Top bar


class AudioTopBar(QFrame):
    back_requested = Signal()
    favorite_toggled = Signal()
    queue_requested = Signal()
    mini_player_requested = Signal()
    palette_requested = Signal()
    more_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AudioTopBar")
        self.setStyleSheet(
            "QFrame#AudioTopBar{background:#000000;border-bottom:1px solid #161616;}"
        )
        self.setFixedHeight(56)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 14, 8)
        layout.setSpacing(10)

        self.back_button = IconButton(
            "arrow-left", "Back", size=32, icon_size=18, color="#B8B8B8", parent=self
        )
        self.back_button.clicked.connect(self.back_requested.emit)
        layout.addWidget(self.back_button)

        badge = QLabel()
        badge.setPixmap(pixmap("disc", "#00D6A3", 19))
        badge.setFixedSize(19, 19)
        layout.addWidget(badge)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(0)
        self.title_label = ElidedLabel("Now Playing", self)
        self.title_label.setStyleSheet("color:#F2F2F2;font-size:13px;font-weight:650;")
        self.subtitle_label = ElidedLabel("Choose a track to begin", self)
        self.subtitle_label.setStyleSheet("color:#6F6F6F;font-size:11px;")
        text_col.addWidget(self.title_label)
        text_col.addWidget(self.subtitle_label)
        layout.addLayout(text_col, 1)

        self.favorite_button = self._button("heart", "Favorite")
        self.favorite_button.setCheckable(True)
        self.favorite_button.clicked.connect(self.favorite_toggled.emit)
        layout.addWidget(self.favorite_button)

        self.queue_button = self._button("list-music", "Queue")
        self.queue_button.setCheckable(True)
        self.queue_button.clicked.connect(self.queue_requested.emit)
        layout.addWidget(self.queue_button)

        self.mini_button = self._button("picture-in-picture", "Mini player")
        self.mini_button.clicked.connect(self.mini_player_requested.emit)
        layout.addWidget(self.mini_button)

        self.palette_button = self._button("command", "Command palette")
        self.palette_button.clicked.connect(self.palette_requested.emit)
        layout.addWidget(self.palette_button)

        self.more_button = self._button("more-horizontal", "More")
        self.more_button.clicked.connect(self.more_requested.emit)
        layout.addWidget(self.more_button)

    def _button(self, icon_name: str, tooltip: str) -> IconButton:
        return IconButton(
            icon_name,
            tooltip,
            size=30,
            icon_size=17,
            color="#A9A9A9",
            parent=self,
        )

    def set_media(self, media: dict[str, Any] | None) -> None:
        if not media:
            self.title_label.setText("Now Playing")
            self.subtitle_label.setText("Choose a track to begin")
            return
        title = str(media.get("title") or clean_title(str(media.get("name") or "Untitled")))
        self.title_label.setText(title)
        artist = str(media.get("artist") or "")
        album = str(media.get("album") or "")
        detail = " · ".join(part for part in (artist, album) if part)
        self.subtitle_label.setText(detail or "Music")

    def set_favorite(self, favorite: bool) -> None:
        self.favorite_button.blockSignals(True)
        self.favorite_button.setChecked(bool(favorite))
        self.favorite_button.blockSignals(False)

    def set_queue_open(self, open_: bool) -> None:
        self.queue_button.blockSignals(True)
        self.queue_button.setChecked(bool(open_))
        self.queue_button.blockSignals(False)


# ---------------------------------------------------------------------------
# Transport chrome


class AudioTransport(QWidget):
    play_toggled = Signal()
    previous_requested = Signal()
    next_requested = Signal()
    seek_back_requested = Signal()
    seek_forward_requested = Signal()
    volume_changed = Signal(int)
    mute_toggled = Signal()
    loop_requested = Signal()
    shuffle_toggled = Signal()
    seek_preview = Signal(float)
    seek_committed = Signal(float)
    queue_requested = Signal()
    settings_requested = Signal()

    def __init__(self, accent: str = "#00D6A3", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = accent
        self._volume = 80
        self._muted = False
        self._updating = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self.seek = SeekSlider(self)
        self.seek.seek_preview.connect(self.seek_preview)
        self.seek.seek_committed.connect(self.seek_committed)
        outer.addWidget(self.seek)

        times = QHBoxLayout()
        times.setContentsMargins(2, 0, 2, 0)
        times.setSpacing(8)
        self.position_label = QLabel("0:00")
        self.position_label.setStyleSheet("color:#7E7E7E;font-size:10px;")
        self.position_label.setFixedWidth(52)
        self.duration_label = QLabel("0:00")
        self.duration_label.setStyleSheet("color:#5E5E5E;font-size:10px;")
        self.duration_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.duration_label.setFixedWidth(52)
        times.addWidget(self.position_label)
        times.addStretch(1)
        times.addWidget(self.duration_label)
        outer.addLayout(times)

        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(5)
        row.addStretch(1)

        self.shuffle_button = self._button("shuffle", "Shuffle")
        self.shuffle_button.setCheckable(True)
        self.shuffle_button.clicked.connect(self.shuffle_toggled.emit)
        row.addWidget(self.shuffle_button)

        self.previous_button = self._button("skip-back", "Previous")
        self.previous_button.clicked.connect(self.previous_requested.emit)
        row.addWidget(self.previous_button)

        self.back_button = self._button("rotate-ccw", "Back 10 seconds")
        self.back_button.clicked.connect(self.seek_back_requested.emit)
        row.addWidget(self.back_button)

        self.play_button = QPushButton(self)
        self.play_button.setObjectName("AudioPlay")
        self.play_button.setFixedSize(52, 52)
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.play_button.clicked.connect(self.play_toggled.emit)
        row.addWidget(self.play_button)

        self.forward_button = self._button("rotate-cw", "Forward 10 seconds")
        self.forward_button.clicked.connect(self.seek_forward_requested.emit)
        row.addWidget(self.forward_button)

        self.next_button = self._button("skip-forward", "Next")
        self.next_button.clicked.connect(self.next_requested.emit)
        row.addWidget(self.next_button)

        self.loop_button = self._button("repeat", "Repeat")
        self.loop_button.clicked.connect(self.loop_requested.emit)
        row.addWidget(self.loop_button)

        row.addSpacing(10)
        self.volume_icon = self._button("volume-2", "Mute")
        self.volume_icon.clicked.connect(self.mute_toggled.emit)
        row.addWidget(self.volume_icon)

        self.volume = QSlider(Qt.Orientation.Horizontal, self)
        self.volume.setRange(0, 130)
        self.volume.setValue(80)
        self.volume.setFixedWidth(98)
        self.volume.setCursor(Qt.CursorShape.PointingHandCursor)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.valueChanged.connect(self._on_volume_slider)
        row.addWidget(self.volume)

        row.addSpacing(8)
        self.queue_button = self._button("list-music", "Queue")
        self.queue_button.setCheckable(True)
        self.queue_button.clicked.connect(self.queue_requested.emit)
        row.addWidget(self.queue_button)

        self.settings_button = self._button("sliders", "Audio settings")
        self.settings_button.setCheckable(True)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        row.addWidget(self.settings_button)
        row.addStretch(1)

        outer.addLayout(row)
        self.set_accent(accent)
        self.set_paused(True)
        self.set_loop("off")

    def _button(self, icon_name: str, tooltip: str) -> IconButton:
        return IconButton(
            icon_name,
            tooltip,
            size=32,
            icon_size=17,
            color="#9E9E9E",
            object_name="PlayerIcon",
            parent=self,
        )

    def set_accent(self, accent: str) -> None:
        self._accent = accent or "#00D6A3"
        self.play_button.setStyleSheet(
            "QPushButton#AudioPlay{background:%s;border:none;border-radius:26px;}"
            "QPushButton#AudioPlay:hover{background:%s;}"
            "QPushButton#AudioPlay:pressed{background:%s;}"
            "QPushButton#AudioPlay:disabled{background:#1D2B27;}"
            % (self._accent, _lighten(self._accent, 0.16), _darken(self._accent, 0.12))
        )
        self.volume.setStyleSheet(
            "QSlider::groove:horizontal{height:3px;background:#262626;border-radius:1px;}"
            "QSlider::sub-page:horizontal{background:%s;border-radius:1px;}"
            "QSlider::add-page:horizontal{background:#262626;border-radius:1px;}"
            "QSlider::handle:horizontal{width:10px;height:10px;margin:-4px 0;"
            "border-radius:5px;background:#F2F2F2;}"
            "QSlider::handle:horizontal:hover{background:%s;}"
            % (self._accent, self._accent)
        )
        self._refresh_play_icon()

    def set_active(self, active: bool) -> None:
        for widget in (
            self.shuffle_button,
            self.previous_button,
            self.back_button,
            self.play_button,
            self.forward_button,
            self.next_button,
            self.loop_button,
            self.volume_icon,
            self.volume,
            self.queue_button,
            self.settings_button,
        ):
            widget.setEnabled(bool(active))
        self.seek.setEnabled(bool(active))

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._refresh_play_icon()

    def _refresh_play_icon(self) -> None:
        name = "play" if getattr(self, "_paused", True) else "pause"
        self.play_button.setIcon(icon(name, "#001912", 21))

    def set_times(self, position: float, duration: float) -> None:
        self.position_label.setText(format_duration(position))
        self.duration_label.setText(format_duration(duration))
        self.seek.set_duration(duration)
        self.seek.set_position(position)

    def preview_time(self, position: float) -> None:
        self.position_label.setText(format_duration(position))

    def set_volume(self, value: int, muted: bool = False) -> None:
        self._updating = True
        self._volume = max(0, min(130, int(value)))
        self._muted = bool(muted)
        self.volume.setValue(self._volume)
        self._updating = False
        self.volume_icon.set_icon_name("volume-x" if muted or self._volume <= 0 else
                                       ("volume-1" if self._volume < 45 else "volume-2"))

    def set_loop(self, mode: str) -> None:
        name = {"one": "repeat-1", "all": "repeat"}.get(mode, "repeat")
        self.loop_button.set_icon_name(name)
        self.loop_button.set_colors(
            "#00D6A3" if mode != "off" else "#9E9E9E", "#00D6A3"
        )

    def set_shuffle(self, enabled: bool) -> None:
        self.shuffle_button.blockSignals(True)
        self.shuffle_button.setChecked(bool(enabled))
        self.shuffle_button.blockSignals(False)

    def set_queue_open(self, open_: bool) -> None:
        self.queue_button.blockSignals(True)
        self.queue_button.setChecked(bool(open_))
        self.queue_button.blockSignals(False)

    def set_settings_open(self, open_: bool) -> None:
        self.settings_button.blockSignals(True)
        self.settings_button.setChecked(bool(open_))
        self.settings_button.blockSignals(False)

    def _on_volume_slider(self, value: int) -> None:
        if not self._updating:
            self.volume_changed.emit(int(value))


def _lighten(color: str, amount: float) -> str:
    qcolor = QColor(color)
    if not qcolor.isValid():
        return color
    return QColor(
        min(255, int(qcolor.red() + (255 - qcolor.red()) * amount)),
        min(255, int(qcolor.green() + (255 - qcolor.green()) * amount)),
        min(255, int(qcolor.blue() + (255 - qcolor.blue()) * amount)),
    ).name()


def _darken(color: str, amount: float) -> str:
    qcolor = QColor(color)
    if not qcolor.isValid():
        return color
    return QColor(
        max(0, int(qcolor.red() * (1.0 - amount))),
        max(0, int(qcolor.green() * (1.0 - amount))),
        max(0, int(qcolor.blue() * (1.0 - amount))),
    ).name()


# ---------------------------------------------------------------------------
# Queue


class QueueItemDelegate(QStyledItemDelegate):
    def __init__(self, accent: str = "#00D6A3", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = accent
        self._current_row = -1

    def set_accent(self, accent: str) -> None:
        self._accent = accent or "#00D6A3"

    def set_current_row(self, row: int) -> None:
        self._current_row = int(row)

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), 54)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: N802
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        media = index.data(Qt.ItemDataRole.UserRole) or {}
        row = index.row()
        rect = QRectF(option.rect)
        current = row == self._current_row
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if current:
            painter.fillRect(rect, QColor("#0C1814"))
            painter.fillRect(QRectF(rect.x(), rect.y() + 8, 2, rect.height() - 16), QColor(self._accent))
        elif hovered:
            painter.fillRect(rect, QColor("#131313"))

        left = rect.x() + 12
        if current:
            painter.setPen(Qt.PenStyle.NoPen)
            color = QColor(self._accent)
            for offset, height in ((0, 7), (5, 13), (10, 9)):
                painter.setBrush(color)
                painter.drawRoundedRect(
                    QRectF(left + offset, rect.center().y() - height / 2, 2.5, height), 1, 1
                )
        else:
            painter.setPen(QColor("#4F4F4F"))
            painter.setFont(_font(10, 600))
            painter.drawText(
                QRectF(left, rect.y(), 20, rect.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"{row + 1:02d}",
            )

        text_left = left + 24
        duration_text = format_duration(float(media.get("duration") or 0))
        duration_width = 40 if duration_text else 0
        title_width = max(20.0, rect.width() - (text_left - rect.x()) - duration_width - 20)

        title = str(media.get("title") or clean_title(str(media.get("name") or "Untitled")))
        title_font = _font(12, 650 if current else 500)
        painter.setFont(title_font)
        metrics = QFontMetrics(title_font)
        painter.setPen(QColor(self._accent if current else "#E4E4E4"))
        painter.drawText(
            QRectF(text_left, rect.y() + 8, title_width, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(title_width)),
        )

        artist = str(media.get("artist") or "")
        album = str(media.get("album") or "")
        detail = " · ".join(part for part in (artist, album) if part) or "Unknown artist"
        detail_font = _font(10, 400)
        painter.setFont(detail_font)
        painter.setPen(QColor("#6E6E6E"))
        painter.drawText(
            QRectF(text_left, rect.y() + 27, title_width, 15),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(detail_font).elidedText(
                detail, Qt.TextElideMode.ElideRight, int(title_width)
            ),
        )

        if duration_text:
            painter.setFont(_font(10, 400))
            painter.setPen(QColor("#5F5F5F"))
            painter.drawText(
                QRectF(rect.right() - duration_width - 10, rect.y(), duration_width, rect.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                duration_text,
            )
        painter.restore()


def _font(size: int, weight: int = 400) -> QFont:
    from app.theme import font

    return font(size, weight)


class QueueList(QListWidget):
    play_requested = Signal(int)
    remove_requested = Signal(int)
    reveal_requested = Signal(int)
    copy_requested = Signal(int)

    def __init__(self, accent: str = "#00D6A3", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = accent
        self.setObjectName("QueueList")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            "QListWidget#QueueList{background:transparent;border:none;}"
            "QListWidget#QueueList::item{background:transparent;border:none;}"
            "QListWidget#QueueList::item:selected{background:transparent;}"
        )
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.itemDoubleClicked.connect(self._on_activated)
        self.delegate = QueueItemDelegate(accent, self)
        self.setItemDelegate(self.delegate)

    def set_accent(self, accent: str) -> None:
        self._accent = accent or "#00D6A3"
        self.delegate.set_accent(self._accent)
        self.viewport().update()

    def set_items(self, queue: list[dict[str, Any]], current_path: str = "") -> None:
        self.blockSignals(True)
        self.clear()
        current_row = -1
        wanted = path_key(current_path) if current_path else ""
        for index, media in enumerate(queue):
            title = str(media.get("title") or clean_title(str(media.get("name") or "Untitled")))
            item = QListWidgetItem(title, self)
            item.setData(Qt.ItemDataRole.UserRole, dict(media))
            self.addItem(item)
            if wanted and path_key(str(media.get("path") or "")) == wanted:
                current_row = index
        self.blockSignals(False)
        self.set_playing_row(current_row)

    def set_playing_row(self, row: int) -> None:
        self.delegate.set_current_row(row)
        if 0 <= row < self.count():
            self.setCurrentRow(row)
        self.viewport().update()

    def media_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < self.count():
            data = self.item(row).data(Qt.ItemDataRole.UserRole)
            return dict(data) if isinstance(data, dict) else None
        return None

    def _on_activated(self, item: QListWidgetItem) -> None:
        self.play_requested.emit(self.row(item))

    def _on_context_menu(self, pos) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        row = self.row(item)
        media = self.media_at(row) or {}
        menu = make_menu(self)
        add_menu_action(
            menu,
            "Play now",
            icon_name="play",
            callback=lambda: self.play_requested.emit(row),
        )
        add_menu_action(
            menu,
            "Reveal in Explorer",
            icon_name="folder-open",
            callback=lambda: self.reveal_requested.emit(row),
            enabled=os.path.exists(str(media.get("path") or "")),
        )
        add_menu_action(
            menu,
            "Copy path",
            icon_name="copy",
            callback=lambda: self.copy_requested.emit(row),
        )
        menu_separator(menu)
        add_menu_action(
            menu,
            "Remove from queue",
            icon_name="x",
            callback=lambda: self.remove_requested.emit(row),
        )
        menu.exec(self.viewport().mapToGlobal(pos))


class QueuePanel(QFrame):
    close_requested = Signal()
    clear_requested = Signal()
    play_requested = Signal(int)
    remove_requested = Signal(int)
    reveal_requested = Signal(int)
    copy_requested = Signal(int)

    def __init__(self, accent: str = "#00D6A3", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Drawer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#Drawer{background:#080808;border-left:1px solid #1A1A1A;}"
        )
        self.setFixedWidth(330)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 12, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        mark = QLabel()
        mark.setPixmap(pixmap("list-music", "#8D8D8D", 16))
        mark.setFixedSize(16, 16)
        header.addWidget(mark)
        title = QLabel("Queue")
        title.setStyleSheet("color:#ECECEC;font-size:13px;font-weight:650;")
        header.addWidget(title)
        self.count = Pill("0", accent=True)
        header.addWidget(self.count)
        header.addStretch(1)
        self.clear_button = IconButton(
            "trash", "Clear queue", size=26, icon_size=14, color="#767676", parent=self
        )
        self.clear_button.clicked.connect(self.clear_requested.emit)
        header.addWidget(self.clear_button)
        close = IconButton("x", "Close queue", size=26, icon_size=13, color="#767676", parent=self)
        close.clicked.connect(self.close_requested.emit)
        header.addWidget(close)
        layout.addLayout(header)

        self.list = QueueList(accent, self)
        self.list.play_requested.connect(self.play_requested.emit)
        self.list.remove_requested.connect(self.remove_requested.emit)
        self.list.reveal_requested.connect(self.reveal_requested.emit)
        self.list.copy_requested.connect(self.copy_requested.emit)
        layout.addWidget(self.list, 1)

        self.footer = QLabel("Queue is empty")
        self.footer.setStyleSheet("color:#646464;font-size:10px;")
        layout.addWidget(self.footer)
        self.hide()

    def set_accent(self, accent: str) -> None:
        self.count.setStyleSheet(
            "color:%s;background:rgba(0,0,0,0);border:1px solid #1E332C;"
            "border-radius:9px;padding:1px 7px;font-size:10px;font-weight:700;"
            % (accent or "#00D6A3")
        )
        self.list.set_accent(accent)

    def set_queue(self, queue: list[dict[str, Any]], current_path: str = "") -> None:
        self.list.set_items(queue, current_path)
        self.count.setText(str(len(queue)))
        total = sum(float(item.get("duration") or 0) for item in queue)
        if queue:
            if total > 0:
                self.footer.setText(f"{len(queue)} tracks · {format_duration_compact(total)}")
            else:
                self.footer.setText(f"{len(queue)} tracks")
        else:
            self.footer.setText("Queue is empty")
        self.clear_button.setEnabled(bool(queue))

    def update_current(self, current_path: str) -> None:
        wanted = path_key(current_path) if current_path else ""
        row = -1
        if wanted:
            for index in range(self.list.count()):
                media = self.list.media_at(index) or {}
                if path_key(str(media.get("path") or "")) == wanted:
                    row = index
                    break
        self.list.set_playing_row(row)


# ---------------------------------------------------------------------------
# Audio settings drawer


class AudioDrawer(QFrame):
    close_requested = Signal()
    eq_changed = Signal(dict)
    speed_changed = Signal(float)
    device_changed = Signal(str)
    refresh_requested = Signal()

    def __init__(self, config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._engine: PlaybackEngine | None = None
        self.setObjectName("Drawer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#Drawer{background:#080808;border-left:1px solid #1A1A1A;}"
        )
        self.setFixedWidth(340)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 12, 12)
        outer.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        mark = QLabel()
        mark.setPixmap(pixmap("sliders", "#8D8D8D", 16))
        mark.setFixedSize(16, 16)
        header.addWidget(mark)
        title = QLabel("Audio settings")
        title.setStyleSheet("color:#ECECEC;font-size:13px;font-weight:650;")
        header.addWidget(title)
        header.addStretch(1)
        close = IconButton("x", "Close settings", size=26, icon_size=13, color="#767676", parent=self)
        close.clicked.connect(self.close_requested.emit)
        header.addWidget(close)
        outer.addLayout(header)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        content = QWidget()
        content.setStyleSheet("background:transparent;")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 4, 4, 4)
        content_layout.setSpacing(14)

        self.equalizer = EqualizerWidget(content)
        self.equalizer.changed.connect(self.eq_changed.emit)
        content_layout.addWidget(self.equalizer)

        content_layout.addWidget(HLine())

        speed_label = QLabel("Playback speed")
        speed_label.setStyleSheet("color:#B8B8B8;font-size:11px;font-weight:600;")
        content_layout.addWidget(speed_label)
        self.speed_combo = QComboBox()
        for label, value in (
            ("0.5×", 0.5),
            ("0.75×", 0.75),
            ("Normal · 1×", 1.0),
            ("1.25×", 1.25),
            ("1.5×", 1.5),
            ("1.75×", 1.75),
            ("2×", 2.0),
        ):
            self.speed_combo.addItem(label, value)
        self.speed_combo.setFixedHeight(30)
        self.speed_combo.currentIndexChanged.connect(self._on_speed)
        content_layout.addWidget(self.speed_combo)

        content_layout.addWidget(HLine())

        device_header = QHBoxLayout()
        device_header.setSpacing(8)
        device_label = QLabel("Output device")
        device_label.setStyleSheet("color:#B8B8B8;font-size:11px;font-weight:600;")
        device_header.addWidget(device_label)
        device_header.addStretch(1)
        self.refresh_button = IconButton(
            "refresh", "Refresh devices", size=24, icon_size=13, color="#777777", parent=self
        )
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        device_header.addWidget(self.refresh_button)
        content_layout.addLayout(device_header)
        self.device_combo = QComboBox()
        self.device_combo.setFixedHeight(30)
        self.device_combo.currentIndexChanged.connect(self._on_device)
        content_layout.addWidget(self.device_combo)

        self.engine_note = QLabel("")
        self.engine_note.setWordWrap(True)
        self.engine_note.setStyleSheet("color:#606060;font-size:10px;")
        content_layout.addWidget(self.engine_note)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        self.hide()

    # -------------------------------------------------------------------- api
    def set_engine(self, engine: PlaybackEngine) -> None:
        self._engine = engine
        self.refresh_devices()
        self.refresh(self.config)

    def refresh(self, config) -> None:
        self.config = config
        self.equalizer.set_from_config(
            enabled=bool(config.get("audio_eq.enabled", False)),
            preset=str(config.get("audio_eq.preset", "Flat")),
            bands=list(config.get("audio_eq.bands", [0.0] * 10)),
            preamp=float(config.get("audio_eq.preamp", 0.0)),
        )
        speed = float(config.get("playback.default_speed", 1.0))
        index = self.speed_combo.findData(speed)
        if index < 0:
            # Snap to the nearest available step.
            values = [self.speed_combo.itemData(i) for i in range(self.speed_combo.count())]
            index = min(range(len(values)), key=lambda i: abs(float(values[i]) - speed))
        self.speed_combo.blockSignals(True)
        self.speed_combo.setCurrentIndex(max(0, index))
        self.speed_combo.blockSignals(False)
        if self._engine is not None:
            available = bool(self._engine.info.is_mpv)
            self.equalizer.set_engine_available(available)
            if available:
                self.engine_note.setText(
                    "libmpv is active. The 10-band EQ and output routing are "
                    "rendered natively."
                )
            elif self._engine.info.name == "unavailable":
                self.engine_note.setText(
                    "No playback engine is available. Install libmpv with "
                    "scripts/install_mpv.py or install PySide6 Addons."
                )
            else:
                self.engine_note.setText(
                    "Qt Multimedia does not render the 10-band EQ. Install "
                    "libmpv for studio-grade filters."
                )
        self.refresh_devices()

    def refresh_devices(self) -> None:
        if self._engine is None:
            return
        current = str(self.config.get("playback.audio_output", "") or "")
        try:
            devices = self._engine.audio_devices()
        except Exception:
            devices = []
        if not devices:
            devices = [("auto", "Automatic")]
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for device_id, label in devices:
            self.device_combo.addItem(str(label or device_id or "Automatic"), str(device_id))
        if current in {"", "auto"} and self.device_combo.findData("auto") >= 0:
            self.device_combo.setCurrentIndex(self.device_combo.findData("auto"))
        else:
            index = self.device_combo.findData(current)
            if index < 0:
                self.device_combo.addItem(f"Unavailable · {short_path(current)}", current)
                index = self.device_combo.count() - 1
            self.device_combo.setCurrentIndex(index)
        self.device_combo.setEnabled(self.device_combo.count() > 1 or devices != [("auto", "Automatic")])
        self.device_combo.blockSignals(False)

    # --------------------------------------------------------------- handlers
    def _on_speed(self, index: int) -> None:
        value = self.speed_combo.itemData(index)
        if value is not None:
            self.speed_changed.emit(float(value))

    def _on_device(self, index: int) -> None:
        value = self.device_combo.itemData(index)
        if value is not None:
            self.device_changed.emit(str(value))


# ---------------------------------------------------------------------------
# The page


class AudioPage(QWidget):
    back_requested = Signal()
    mini_player_requested = Signal()
    browse_requested = Signal()
    files_dropped = Signal(list)
    command_palette_requested = Signal()
    media_changed = Signal(object)
    state_changed = Signal(str)

    def __init__(
        self,
        config,
        database,
        media_manager=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("AudioPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#AudioPage{background:#000000;}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)

        self.config = config
        self.db = database
        self.media_manager = media_manager
        self.history = PlaybackHistoryService(database, config)

        self._current: dict[str, Any] | None = None
        self._queue: list[dict[str, Any]] = []
        self._queue_index = -1
        self._session: PlaybackSession | None = None
        self._awaiting_media = False
        self._attached = False
        self._fallback_pending = False
        self._side = ""
        self._drag_active = False
        self._resume_position = 0.0
        self._banner_mode = ""
        self._last_volume = max(10, int(config.get("playback.volume", 80)))
        self._shortcuts: list[QShortcut] = []
        self._engine_links: list[tuple[Any, Any]] = []

        self._volume = max(0, min(130, int(config.get("playback.volume", 80))))
        self._muted = bool(config.get("playback.muted", False))
        self._speed = float(config.get("playback.default_speed", 1.0))
        self._loop_mode = str(config.get("playback.default_loop", "off"))
        self._shuffle = bool(config.get("playback.default_shuffle", False))
        self._accent = _accent_from(config)

        self.engine = create_engine(config, parent=self)
        self._attach_target = self._make_attach_target()

        self._build_ui()
        self._wire_ui()
        self._connect_engine(self.engine)

        self._action_map = self._build_action_map()
        self._refresh_shortcuts()
        self._apply_engine_settings()
        self._restore_ui_state()
        self.config.changed.connect(self._on_config_changed)
        if not self.engine.info.is_mpv and self.engine.info.name != "unavailable":
            self._ensure_attached()

    # ------------------------------------------------------------------- setup
    def _make_attach_target(self) -> QWidget:
        widget = QWidget(self)
        widget.setObjectName("AudioAttach")
        widget.setStyleSheet("QWidget#AudioAttach{background:#000000;}")
        widget.setFixedSize(2, 2)
        widget.move(-6, -6)
        widget.show()
        widget.lower()
        return widget

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = AudioTopBar(self)
        root.addWidget(self.topbar)

        body = QWidget(self)
        body.setObjectName("AudioBody")
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self.stage = QWidget(body)
        self.stage.setObjectName("AudioStage")
        self.stage.setStyleSheet("QWidget#AudioStage{background:#000000;}")
        stage = QVBoxLayout(self.stage)
        stage.setContentsMargins(30, 12, 30, 16)
        stage.setSpacing(10)

        self.art = AlbumArtwork(self.stage, accent=self._accent)
        stage.addWidget(self.art, 1)

        self.title_label = ElidedLabel("Nothing playing", self.stage)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet(
            "color:#F4F4F4;font-size:22px;font-weight:700;letter-spacing:-0.3px;"
        )
        self.title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        stage.addWidget(self.title_label)

        self.artist_label = ElidedLabel("", self.stage)
        self.artist_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artist_label.setStyleSheet("color:#A9A9A9;font-size:13px;")
        self.artist_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        stage.addWidget(self.artist_label)

        self.state_label = QLabel("READY", self.stage)
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_label.setStyleSheet(
            "color:#5E7A71;font-size:9px;font-weight:700;letter-spacing:1.4px;"
        )
        stage.addWidget(self.state_label)

        self.resume_strip = ResumeStrip(self.stage)
        stage.addWidget(self.resume_strip)

        self.transport = AudioTransport(self._accent, self.stage)
        stage.addWidget(self.transport)
        body_layout.addWidget(self.stage, 1)

        self.queue_panel = QueuePanel(self._accent, body)
        self.queue_panel.set_accent(self._accent)
        body_layout.addWidget(self.queue_panel)

        self.drawer = AudioDrawer(self.config, body)
        body_layout.addWidget(self.drawer)
        root.addWidget(body, 1)

        self.transport.set_active(False)

    def _wire_ui(self) -> None:
        self.topbar.back_requested.connect(self._handle_back)
        self.topbar.favorite_toggled.connect(self._toggle_favorite)
        self.topbar.queue_requested.connect(self._toggle_queue)
        self.topbar.mini_player_requested.connect(self.mini_player_requested.emit)
        self.topbar.palette_requested.connect(self.command_palette_requested.emit)
        self.topbar.more_requested.connect(self._show_more_menu)

        self.transport.play_toggled.connect(self.toggle_pause)
        self.transport.previous_requested.connect(self.previous_media)
        self.transport.next_requested.connect(self.next_media)
        self.transport.seek_back_requested.connect(
            lambda: self.seek_relative(-SEEK_BUTTON_SECONDS)
        )
        self.transport.seek_forward_requested.connect(
            lambda: self.seek_relative(SEEK_BUTTON_SECONDS)
        )
        self.transport.volume_changed.connect(self._set_volume)
        self.transport.mute_toggled.connect(self.toggle_mute)
        self.transport.loop_requested.connect(self.cycle_loop)
        self.transport.shuffle_toggled.connect(self.toggle_shuffle)
        self.transport.seek_preview.connect(self._on_seek_preview)
        self.transport.seek_committed.connect(self._on_seek_committed)
        self.transport.queue_requested.connect(self._toggle_queue)
        self.transport.settings_requested.connect(self._toggle_settings)

        self.resume_strip.action_requested.connect(self._on_resume_action)
        self.resume_strip.secondary_requested.connect(self._on_resume_secondary)
        self.resume_strip.dismissed.connect(self._on_resume_dismissed)

        self.queue_panel.close_requested.connect(self._close_side)
        self.queue_panel.clear_requested.connect(self._clear_queue)
        self.queue_panel.play_requested.connect(self._play_queue_index)
        self.queue_panel.remove_requested.connect(self._remove_queue_index)
        self.queue_panel.reveal_requested.connect(self._reveal_queue_index)
        self.queue_panel.copy_requested.connect(self._copy_queue_index)

        self.drawer.close_requested.connect(self._close_side)
        self.drawer.eq_changed.connect(self._on_eq_changed)
        self.drawer.speed_changed.connect(self._set_speed)
        self.drawer.device_changed.connect(self._on_device_changed)
        self.drawer.refresh_requested.connect(self.drawer.refresh_devices)

    # ------------------------------------------------------------------ engine
    def _connect_engine(self, engine: PlaybackEngine) -> None:
        links = [
            (engine.position_changed, self._on_position),
            (engine.duration_changed, self._on_duration),
            (engine.paused_changed, self._on_paused),
            (engine.volume_changed, self._on_volume),
            (engine.muted_changed, self._on_muted),
            (engine.speed_changed, self._on_speed),
            (engine.state_changed, self._on_engine_state),
            (engine.media_loaded, self._on_media_loaded),
            (engine.playback_ended, self._on_playback_ended),
            (engine.error, self._on_engine_error),
            (engine.buffering_changed, self._on_buffering),
            (engine.engine_failed, self._on_engine_failed),
        ]
        for signal, slot in links:
            try:
                signal.connect(slot)
                self._engine_links.append((signal, slot))
            except (RuntimeError, TypeError):
                log.debug("Could not connect audio engine signal", exc_info=True)

    def _disconnect_engine(self) -> None:
        for signal, slot in self._engine_links:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._engine_links.clear()

    def _ensure_attached(self) -> None:
        if self._attached or self.engine.info.name == "unavailable":
            return
        self._attached = True
        try:
            self.engine.attach(self._attach_target)
        except Exception:  # noqa: BLE001 - engine_failed is the normal path
            log.exception("Audio engine attach failed")
        self._apply_engine_settings()
        self.drawer.refresh(self.config)

    def _replace_engine(self, engine: PlaybackEngine) -> None:
        if engine is self.engine:
            return
        old = self.engine
        self._disconnect_engine()
        try:
            old.shutdown()
        except Exception:
            pass
        old.deleteLater()
        self.engine = engine
        self._attached = False
        self.drawer.set_engine(engine)
        self._connect_engine(engine)
        if not engine.info.is_mpv and engine.info.name != "unavailable":
            self._attached = True
            try:
                engine.attach(self._attach_target)
            except Exception:
                log.exception("Audio fallback attach failed")
        self._apply_engine_settings()
        self.drawer.refresh(self.config)

    def _apply_engine_settings(self) -> None:
        engine = self.engine
        engine.set_volume(self._volume)
        engine.set_muted(self._muted)
        engine.set_speed(self._speed)
        engine.set_loop_mode(self._loop_mode)
        try:
            engine.set_audio_filters(
                build_filter_string(
                    list(self.config.get("audio_eq.bands", [0.0] * 10)),
                    float(self.config.get("audio_eq.preamp", 0.0)),
                    bool(self.config.get("audio_eq.enabled", False)),
                )
            )
        except Exception:
            log.debug("EQ apply failed", exc_info=True)
        try:
            engine.set_audio_device(
                str(self.config.get("playback.audio_output", "") or "")
            )
        except Exception:
            log.debug("Audio device apply failed", exc_info=True)

    def _restore_ui_state(self) -> None:
        self.transport.set_paused(True)
        self.transport.set_volume(self._volume, self._muted)
        self.transport.set_loop(self._loop_mode)
        self.transport.set_shuffle(self._shuffle)
        self.transport.set_times(0.0, 0.0)
        self.topbar.set_queue_open(False)
        self.transport.set_queue_open(False)
        self.transport.set_settings_open(False)
        self.art.set_playing(False)
        self.drawer.set_engine(self.engine)

    # --------------------------------------------------------------- lifecycle
    def open_media(
        self,
        media: Any,
        start: float | None = None,
        autoplay: bool = True,
        queue: Iterable[Any] | None = None,
        queue_index: int | None = None,
    ) -> None:
        resolved = self._resolve_media(media)
        path = str(resolved.get("path") or "")
        if not path:
            return

        if queue is not None:
            self._queue = [self._resolve_queue_item(item) for item in queue]
            if queue_index is not None:
                self._queue_index = int(queue_index)
            else:
                self._queue_index = self._find_queue_index(path)
            if self._queue and not 0 <= self._queue_index < len(self._queue):
                self._queue_index = self._find_queue_index(path)
            if self._queue and self._queue_index < 0:
                self._queue_index = 0
        else:
            folder_queue = self._folder_queue(path)
            if len(folder_queue) > 1:
                self._queue = folder_queue
                self._queue_index = self._find_queue_index(path)
                if self._queue_index < 0:
                    self._queue_index = 0
            else:
                self._queue = []
                self._queue_index = -1

        resume = self.history.resume.offer(resolved) if start is None else None
        if start is not None:
            load_position = max(0.0, float(start))
        elif resume is not None:
            load_position = max(0.0, float(resume.position))
        else:
            load_position = 0.0
        pause = not bool(autoplay)
        if resume is not None and resume.ask:
            pause = True

        self._finish_session(completed=False)
        self._banner_mode = ""
        self._resume_position = load_position
        self.resume_strip.hide()

        self._current = resolved
        self._session = self.history.begin(resolved, load_position)
        self._current["duration"] = float(self._current.get("duration") or 0.0)
        self._update_media_ui()
        self.transport.set_active(True)
        self.transport.set_times(load_position, float(resolved.get("duration") or 0.0))
        self.transport.set_paused(bool(pause))
        self.art.set_media(self._current)
        self.art.set_playing(not pause)
        self._set_state_label("loading")

        if self.engine.info.name == "unavailable":
            self._session = None
            detail = self.engine.info.detail or "No playback engine is available."
            self.transport.set_active(False)
            self.transport.set_times(0.0, 0.0)
            self._set_state_label("error")
            Toast.show_message(self, detail, "alert-circle", 5200)
            self.media_changed.emit(resolved)
            return

        if self.engine.info.is_mpv:
            self._ensure_attached()
        self._apply_engine_settings()
        self._awaiting_media = True
        try:
            self.engine.load(path, load_position, pause)
        except Exception as exc:  # noqa: BLE001
            log.exception("Could not load audio %s", path)
            self._on_engine_error(str(exc))

        if resume is not None and resume.ask:
            self._banner_mode = "resume"
            self.resume_strip.show_resume(
                resume.position, resume.duration or float(resolved.get("duration") or 0.0)
            )

        self._refresh_queue_panel()
        self.media_changed.emit(resolved)

    def _resolve_media(self, media: Any) -> dict[str, Any]:
        if isinstance(media, dict):
            resolved = dict(media)
        else:
            path = normalize_path(str(media))
            resolved = {}
            if self.media_manager is not None:
                try:
                    resolved = dict(self.media_manager.ensure_media(path) or {})
                except Exception:
                    log.debug("Library lookup failed for %s", path, exc_info=True)
            if not resolved:
                try:
                    resolved = dict(self.db.media_by_path(path) or {})
                except Exception:
                    resolved = {}
            if not resolved:
                resolved = {
                    "id": 0,
                    "path": path,
                    "title": clean_title(Path(path).name),
                    "kind": kind_for_path(path) or "audio",
                    "duration": 0.0,
                }

        path = normalize_path(str(resolved.get("path") or ""))
        if not resolved.get("id") and path:
            row: dict[str, Any] | None = None
            try:
                row = self.db.media_by_path(path)
            except Exception:
                row = None
            if row:
                resolved = dict(row)
        resolved["path"] = path
        resolved.setdefault("kind", kind_for_path(path) or "audio")
        resolved.setdefault("title", clean_title(Path(path).name))
        resolved.setdefault("duration", 0.0)
        resolved.setdefault("favorite", 0)
        return resolved

    def _resolve_queue_item(self, item: Any) -> dict[str, Any]:
        if isinstance(item, dict):
            resolved = dict(item)
            resolved["path"] = normalize_path(str(resolved.get("path") or ""))
        else:
            path = normalize_path(str(item))
            resolved = {}
            try:
                resolved = dict(self.db.media_by_path(path) or {})
            except Exception:
                resolved = {}
            resolved["path"] = path
        resolved.setdefault("title", clean_title(Path(resolved["path"]).name))
        resolved.setdefault("kind", kind_for_path(resolved["path"]) or "audio")
        resolved.setdefault("duration", 0.0)
        return resolved

    def _folder_queue(self, path: str) -> list[dict[str, Any]]:
        folder = Path(path).parent
        candidates: list[str] = []
        try:
            with os.scandir(folder) as iterator:
                for entry in iterator:
                    if entry.is_file(follow_symlinks=False) and kind_for_path(entry.path) == "audio":
                        candidates.append(entry.path)
        except OSError:
            return []
        candidates.sort(key=lambda value: natural_key(Path(value).name))
        return [self._resolve_queue_item(candidate) for candidate in candidates]

    def _find_queue_index(self, path: str) -> int:
        wanted = path_key(path)
        for index, item in enumerate(self._queue):
            if path_key(str(item.get("path") or "")) == wanted:
                return index
        return -1

    def _update_media_ui(self) -> None:
        media = self._current
        self.topbar.set_media(media)
        if not media:
            self.title_label.setText("Nothing playing")
            self.artist_label.setText("")
            self.topbar.set_favorite(False)
            return
        title = str(media.get("title") or clean_title(str(media.get("name") or "Untitled")))
        artist = str(media.get("artist") or "")
        album = str(media.get("album") or "")
        self.title_label.setText(title)
        self.artist_label.setText(" · ".join(part for part in (artist, album) if part) or "Unknown artist")
        self.topbar.set_favorite(bool(media.get("favorite")))

    def _refresh_queue_panel(self) -> None:
        current_path = str((self._current or {}).get("path") or "")
        self.queue_panel.set_queue(self._queue, current_path)

    # -------------------------------------------------------------- transport
    def toggle_pause(self) -> None:
        if not self._current:
            self._open_file_dialog()
            return
        if self.engine.state in {"ended", "error"}:
            self.seek_to(0.0)
            try:
                self.engine.play()
            except Exception:
                pass
            return
        try:
            self.engine.toggle_pause()
        except Exception:
            log.debug("Audio toggle pause failed", exc_info=True)

    def seek_to(self, seconds: float) -> None:
        if not self._current:
            return
        duration = self.engine.duration or float(self._current.get("duration") or 0.0)
        target = max(0.0, float(seconds))
        if duration > 0:
            target = min(target, duration)
        try:
            self.engine.seek(target)
        except Exception:
            log.debug("Audio seek failed", exc_info=True)
            return
        self.transport.set_times(target, duration)
        if self._session is not None:
            self.history.update(self._session, target, duration, force=True)

    def seek_relative(self, delta: float) -> None:
        if not self._current:
            return
        self.seek_to(self.engine.position + float(delta))

    def _on_seek_preview(self, position: float) -> None:
        self._drag_active = True
        self.transport.preview_time(position)

    def _on_seek_committed(self, position: float) -> None:
        self._drag_active = False
        self.seek_to(position)

    def _seek_small(self) -> float:
        return float(self.config.get("playback.seek_small", 5))

    # ------------------------------------------------------------------ queue
    def next_media(self) -> None:
        if not self._current:
            self._open_file_dialog()
            return
        if self._queue:
            if self._shuffle and len(self._queue) > 1:
                choices = [i for i in range(len(self._queue)) if i != self._queue_index]
                index = random.choice(choices) if choices else self._queue_index
            else:
                index = self._queue_index + 1
                if index >= len(self._queue):
                    if self._loop_mode == "all":
                        index = 0
                    else:
                        self._set_state_label("end of queue")
                        Toast.show_message(self, "End of queue.", "info", 2200)
                        return
            self._play_queue_index(index)
            return
        self._set_state_label("no queue")
        Toast.show_message(self, "This file is not part of an album or queue.", "info", 2400)

    def previous_media(self) -> None:
        if not self._current:
            self._open_file_dialog()
            return
        if self.engine.position > 4.0:
            self.seek_to(0.0)
            return
        if self._queue:
            index = self._queue_index - 1
            if index < 0:
                if self._loop_mode == "all":
                    index = len(self._queue) - 1
                else:
                    self.seek_to(0.0)
                    return
            self._play_queue_index(index)
            return
        self.seek_to(0.0)

    def _play_queue_index(self, index: int) -> None:
        if not 0 <= index < len(self._queue):
            return
        self.open_media(
            self._queue[index],
            autoplay=True,
            queue=self._queue,
            queue_index=index,
        )

    def _remove_queue_index(self, index: int) -> None:
        if not 0 <= index < len(self._queue):
            return
        if index == self._queue_index:
            Toast.show_message(
                self,
                "The playing track stays in the queue. Skip first to remove it.",
                "info",
                3000,
            )
            return
        self._queue.pop(index)
        if index < self._queue_index:
            self._queue_index -= 1
        self._refresh_queue_panel()

    def _reveal_queue_index(self, index: int) -> None:
        if 0 <= index < len(self._queue):
            reveal_in_explorer(str(self._queue[index].get("path") or ""))

    def _copy_queue_index(self, index: int) -> None:
        if 0 <= index < len(self._queue):
            QApplication.clipboard().setText(str(self._queue[index].get("path") or ""))
            Toast.show_message(self, "Path copied", "copy", 2200)

    def _clear_queue(self) -> None:
        if not self._queue:
            return
        self._queue = []
        self._queue_index = -1
        self._refresh_queue_panel()
        Toast.show_message(self, "Queue cleared. The current track keeps playing.", "check-circle", 2600)

    # ------------------------------------------------------------------- side
    def _toggle_queue(self) -> None:
        self._set_side("" if self._side == "queue" else "queue")

    def _toggle_settings(self) -> None:
        self._set_side("" if self._side == "settings" else "settings")

    def _set_side(self, side: str) -> None:
        if side not in {"", "queue", "settings"}:
            side = ""
        self._side = side
        self.queue_panel.setVisible(side == "queue")
        self.drawer.setVisible(side == "settings")
        self.topbar.set_queue_open(side == "queue")
        self.transport.set_queue_open(side == "queue")
        self.transport.set_settings_open(side == "settings")
        if side == "settings":
            self.drawer.refresh(self.config)

    def _close_side(self) -> None:
        self._set_side("")

    # ------------------------------------------------------------------ files
    def _open_file_dialog(self) -> None:
        start_dir = str(self.config.get("library.last_import_dir", "") or "")
        if not start_dir or not os.path.isdir(start_dir):
            if self._current and self._current.get("path"):
                start_dir = os.path.dirname(str(self._current["path"]))
            else:
                start_dir = os.path.expanduser("~")
        audio_filter = "Audio (" + " ".join(
            f"*{ext}" for ext in sorted(AUDIO_EXTS)
        ) + ")"
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Open audio",
            start_dir,
            f"{audio_filter};;All files (*.*)",
        )
        if not paths:
            return
        self.config.set("library.last_import_dir", os.path.dirname(paths[0]))
        self.open_media(paths[0], autoplay=True, queue=paths, queue_index=0)
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_more_menu(self) -> None:
        menu = make_menu(self)
        add_menu_action(menu, "Open audio file…", icon_name="file-plus", shortcut="Ctrl+O", callback=self._open_file_dialog)
        add_menu_action(menu, "Browse library", icon_name="folder-open", callback=self.browse_requested.emit)
        menu_separator(menu)
        has_current = bool(self._current)
        add_menu_action(
            menu, "Reveal in Explorer", icon_name="external-link", callback=self._reveal_current,
            enabled=has_current and os.path.exists(str((self._current or {}).get("path") or "")),
        )
        add_menu_action(menu, "Copy file path", icon_name="copy", callback=self._copy_current, enabled=has_current)
        add_menu_action(menu, "Toggle favorite", icon_name="heart", callback=self._toggle_favorite, enabled=has_current)
        menu_separator(menu)
        add_menu_action(menu, "Mini player", icon_name="picture-in-picture", callback=self.mini_player_requested.emit)
        add_menu_action(menu, "Audio settings", icon_name="sliders", callback=lambda: self._set_side("settings"))
        add_menu_action(menu, "Show queue", icon_name="list-music", callback=lambda: self._set_side("queue"))
        menu_separator(menu)
        add_menu_action(menu, "Clear queue", icon_name="trash", callback=self._clear_queue, enabled=bool(self._queue))
        menu.exec(QCursor.pos())

    def _reveal_current(self) -> None:
        if self._current:
            reveal_in_explorer(str(self._current.get("path") or ""))

    def _copy_current(self) -> None:
        if self._current:
            QApplication.clipboard().setText(str(self._current.get("path") or ""))
            Toast.show_message(self, "Path copied", "copy", 2200)

    # ---------------------------------------------------------------- settings
    def _on_eq_changed(self, values: dict[str, Any]) -> None:
        enabled = bool(values.get("enabled", False))
        bands = list(values.get("bands", [0.0] * 10))
        preamp = float(values.get("preamp", 0.0))
        preset = str(values.get("preset", "Flat"))
        try:
            self.config.update(
                {
                    "audio_eq.enabled": enabled,
                    "audio_eq.bands": bands,
                    "audio_eq.preamp": preamp,
                    "audio_eq.preset": preset,
                }
            )
        except Exception:
            log.debug("Could not persist EQ", exc_info=True)
        try:
            self.engine.set_audio_filters(build_filter_string(bands, preamp, enabled))
        except Exception:
            log.debug("Could not apply EQ", exc_info=True)

    def _on_device_changed(self, device: str) -> None:
        try:
            self.config.set("playback.audio_output", device)
        except Exception:
            log.debug("Could not persist audio device", exc_info=True)
        try:
            self.engine.set_audio_device(device)
        except Exception:
            log.debug("Could not switch audio device", exc_info=True)

    def _set_volume(self, value: float, persist: bool = True) -> None:
        volume = max(0, min(130, int(value)))
        if volume > 0:
            self._last_volume = volume
        if self._muted and volume > 0:
            self._muted = False
            try:
                self.engine.set_muted(False)
            except Exception:
                pass
            if persist:
                self._write_config("playback.muted", False)
        self._volume = volume
        try:
            self.engine.set_volume(volume)
        except Exception:
            log.debug("Audio volume change failed", exc_info=True)
        self.transport.set_volume(volume, self._muted)
        if (
            persist
            and bool(self.config.get("playback.remember_volume", True))
            and int(self.config.get("playback.volume", 80)) != volume
        ):
            self._write_config("playback.volume", volume)

    def _set_muted(self, muted: bool, persist: bool = True) -> None:
        self._muted = bool(muted)
        try:
            self.engine.set_muted(self._muted)
        except Exception:
            log.debug("Audio mute change failed", exc_info=True)
        self.transport.set_volume(self._volume, self._muted)
        if (
            persist
            and bool(self.config.get("playback.remember_volume", True))
            and bool(self.config.get("playback.muted", False)) != self._muted
        ):
            self._write_config("playback.muted", self._muted)

    def _change_volume(self, delta: int) -> None:
        if not bool(self.config.get("gestures.wheel_volume", True)):
            return
        self._set_volume(self._volume + int(delta))

    def toggle_mute(self) -> None:
        if self._muted or self._volume <= 0:
            if self._volume <= 0:
                self._set_volume(max(10, self._last_volume))
            self._set_muted(False)
        else:
            self._last_volume = max(10, self._volume)
            self._set_muted(True)

    def _set_speed(self, value: float, persist: bool = True) -> None:
        speed = max(0.25, min(3.0, round(float(value) * 4) / 4))
        self._speed = speed
        try:
            self.engine.set_speed(speed)
        except Exception:
            log.debug("Audio speed change failed", exc_info=True)
        if (
            persist
            and abs(float(self.config.get("playback.default_speed", 1.0)) - speed)
            > 0.001
        ):
            self._write_config("playback.default_speed", speed)

    def _set_loop_mode(self, mode: str, persist: bool = True) -> None:
        mode = mode if mode in {"off", "one", "all"} else "off"
        self._loop_mode = mode
        self.transport.set_loop(mode)
        try:
            self.engine.set_loop_mode(mode)
        except Exception:
            log.debug("Audio loop change failed", exc_info=True)
        if persist and str(self.config.get("playback.default_loop", "off")) != mode:
            self._write_config("playback.default_loop", mode)

    def cycle_loop(self) -> None:
        order = {"off": "all", "all": "one", "one": "off"}
        self._set_loop_mode(order.get(self._loop_mode, "off"))
        label = {"off": "Loop off", "all": "Repeat all", "one": "Repeat one"}.get(
            self._loop_mode, "Loop off"
        )
        Toast.show_message(self, label, "repeat", 1600)

    def toggle_shuffle(self) -> None:
        self._shuffle = not self._shuffle
        self.transport.set_shuffle(self._shuffle)
        Toast.show_message(
            self, "Shuffle on" if self._shuffle else "Shuffle off", "shuffle", 1600
        )
        if bool(self.config.get("playback.default_shuffle", False)) != self._shuffle:
            self._write_config("playback.default_shuffle", self._shuffle)

    # ---------------------------------------------------------------- favorite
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
            Toast.show_message(
                self,
                "This track is not in your library yet, so it cannot be favorited.",
                "info",
            )
            return
        try:
            if self.media_manager is not None:
                favorite = bool(self.media_manager.toggle_favorite(media_id))
            else:
                favorite = bool(self.db.toggle_favorite(media_id))
        except Exception:
            log.exception("Favorite toggle failed")
            return
        self._current["favorite"] = 1 if favorite else 0
        self.topbar.set_favorite(favorite)
        Toast.show_message(
            self,
            "Added to favorites" if favorite else "Removed from favorites",
            "heart" if favorite else "check-circle",
        )

    # ---------------------------------------------------------------- handlers
    def _on_position(self, value: float) -> None:
        if not self._current:
            return
        duration = self.engine.duration or float(self._current.get("duration") or 0.0)
        if not self._drag_active:
            self.transport.set_times(value, duration)
        if self._session is not None:
            self.history.update(self._session, value, duration)

    def _on_duration(self, value: float) -> None:
        if value <= 0 or not self._current:
            return
        self._current["duration"] = float(value)
        if self._session is not None:
            self._session.duration = float(value)
        self.transport.set_times(self.engine.position, float(value))

    def _on_paused(self, paused: bool) -> None:
        self.transport.set_paused(bool(paused))
        self.art.set_playing(not paused and bool(self._current))
        if paused:
            if self._session is not None:
                duration = self.engine.duration or self._session.duration
                self.history.pause(self._session, self.engine.position, duration)
        else:
            if self._banner_mode == "resume":
                self.resume_strip.hide()
                self._banner_mode = ""

    def _on_volume(self, value: int) -> None:
        self._volume = max(0, min(130, int(value)))
        if self._volume > 0:
            self._last_volume = self._volume
        self.transport.set_volume(self._volume, self._muted)
        if (
            bool(self.config.get("playback.remember_volume", True))
            and int(self.config.get("playback.volume", 80)) != self._volume
        ):
            self._write_config("playback.volume", self._volume)

    def _on_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.transport.set_volume(self._volume, self._muted)
        if (
            bool(self.config.get("playback.remember_volume", True))
            and bool(self.config.get("playback.muted", False)) != self._muted
        ):
            self._write_config("playback.muted", self._muted)

    def _on_speed(self, value: float) -> None:
        self._speed = max(0.25, min(3.0, float(value)))

    def _on_engine_state(self, state: str) -> None:
        self.state_changed.emit(state)
        labels = {
            "loading": "loading",
            "playing": "playing",
            "paused": "paused",
            "ended": "ended",
            "error": "error",
            "idle": "ready",
        }
        self._set_state_label(labels.get(state, state))
        if state == "playing":
            self.art.set_playing(True)
        elif state in {"paused", "ended", "idle", "error"}:
            self.art.set_playing(False)

    def _on_media_loaded(self) -> None:
        self._awaiting_media = False
        if not self._current:
            return
        duration = self.engine.duration or float(self._current.get("duration") or 0.0)
        if duration > 0:
            self._current["duration"] = duration
            if self._session is not None:
                self._session.duration = duration
        self._apply_engine_settings()
        self.transport.set_times(self.engine.position, duration)
        self.transport.set_paused(self.engine.paused)
        self.transport.set_active(True)
        self.art.set_playing(not self.engine.paused)
        self._refresh_queue_panel()
        self.drawer.refresh(self.config)

    def _on_buffering(self, buffering: bool) -> None:
        if buffering:
            self._set_state_label("buffering")

    def _on_engine_error(self, message: str) -> None:
        self._awaiting_media = False
        self._set_state_label("error")
        Toast.show_message(
            self,
            str(message) or "Playback could not continue.",
            "alert-circle",
            5200,
        )

    def _on_engine_failed(self, message: str) -> None:
        log.error("Audio engine failed: %s", message)
        if self._fallback_pending:
            return
        if not (self.engine.info.is_mpv and qt_available()):
            self._set_state_label("error")
            Toast.show_message(
                self,
                str(message) or self.engine.info.detail or "Playback is unavailable.",
                "alert-circle",
                6200,
            )
            return
        state = self.export_playback()
        self._fallback_pending = True
        try:
            self._finish_session(completed=False)
            fallback = create_engine(self.config, force="qt", parent=self)
            if fallback.info.name == "unavailable":
                fallback.deleteLater()
                self._set_state_label("error")
                return
            self._replace_engine(fallback)
            Toast.show_message(
                self,
                "libmpv could not start, so playback switched to Qt Multimedia. "
                "The 10-band EQ is unavailable in this mode.",
                "alert-circle",
                6200,
            )
            if state:
                self.restore_playback(state, autoplay=not bool(state.get("paused", True)))
            else:
                self.stop_playback()
        except Exception:
            log.exception("Audio engine fallback failed")
            self._set_state_label("error")
        finally:
            self._fallback_pending = False

    def _on_playback_ended(self) -> None:
        if not self._current:
            return
        if self.engine.state == "error":
            return
        self._finish_session(completed=True)
        self.art.set_playing(False)
        if self._loop_mode == "one":
            self.seek_to(0.0)
            try:
                self.engine.play()
            except Exception:
                pass
            return

        auto_next = bool(self.config.get("playback.auto_next", True))
        if self._queue and (auto_next or self._loop_mode == "all"):
            if self._shuffle and len(self._queue) > 1:
                choices = [i for i in range(len(self._queue)) if i != self._queue_index]
                index = random.choice(choices) if choices else self._queue_index
            else:
                index = self._queue_index + 1
                if index >= len(self._queue):
                    index = 0 if self._loop_mode == "all" else -1
            if index >= 0:
                self._play_queue_index(index)
                return
        self._set_state_label("ended")
        self.transport.set_paused(True)

    # -------------------------------------------------------------- resume bar
    def _on_resume_action(self) -> None:
        if self._resume_position > 0:
            self.seek_to(self._resume_position)
        try:
            self.engine.play()
        except Exception:
            pass
        self._banner_mode = ""
        self._set_state_label("playing")

    def _on_resume_secondary(self) -> None:
        self.seek_to(0.0)
        try:
            self.engine.play()
        except Exception:
            pass
        self._banner_mode = ""
        self._set_state_label("playing")

    def _on_resume_dismissed(self) -> None:
        self._banner_mode = ""

    # ---------------------------------------------------------------- handoff
    def export_playback(self) -> dict[str, Any] | None:
        if not self._current:
            return None
        duration = self.engine.duration or float(self._current.get("duration") or 0.0)
        return {
            "media": dict(self._current),
            "path": str(self._current.get("path") or ""),
            "position": self.engine.position,
            "duration": duration,
            "paused": self.engine.paused,
            "volume": self._volume,
            "muted": self._muted,
            "speed": self._speed,
            "loop": self._loop_mode,
            "shuffle": self._shuffle,
            "queue": [str(item.get("path") or "") for item in self._queue if item.get("path")],
            "queue_index": self._queue_index,
            "kind": "audio",
        }

    def restore_playback(
        self, state: dict[str, Any] | None, autoplay: bool | None = None
    ) -> None:
        if not state:
            return
        media = state.get("media") or state.get("path")
        if not media:
            return
        self._volume = max(0, min(130, int(state.get("volume", self._volume))))
        self._muted = bool(state.get("muted", self._muted))
        self._speed = max(0.25, min(3.0, float(state.get("speed", self._speed))))
        self._loop_mode = str(state.get("loop", self._loop_mode))
        self._shuffle = bool(state.get("shuffle", self._shuffle))
        self._last_volume = max(10, self._volume)
        self._set_loop_mode(self._loop_mode, persist=False)
        self.transport.set_shuffle(self._shuffle)
        self.transport.set_volume(self._volume, self._muted)
        if autoplay is None:
            autoplay = not bool(state.get("paused", True))
        queue = list(state.get("queue") or []) or None
        self.open_media(
            media,
            start=float(state.get("position") or 0.0),
            autoplay=bool(autoplay),
            queue=queue,
            queue_index=state.get("queue_index"),
        )
        self._set_volume(self._volume, persist=False)
        self._set_muted(self._muted, persist=False)
        self._set_speed(self._speed, persist=False)

    def stop_playback(self) -> None:
        self._finish_session(completed=False)
        try:
            self.engine.stop()
        except Exception:
            log.debug("Audio engine stop failed", exc_info=True)
        self._current = None
        self._queue = []
        self._queue_index = -1
        self._awaiting_media = False
        self._banner_mode = ""
        self.resume_strip.hide()
        self.art.clear()
        self.title_label.setText("Nothing playing")
        self.artist_label.setText("")
        self._set_state_label("ready")
        self.transport.set_active(False)
        self.transport.set_times(0.0, 0.0)
        self.transport.set_paused(True)
        self.topbar.set_media(None)
        self.topbar.set_favorite(False)
        self._refresh_queue_panel()
        self.media_changed.emit(None)
        self.state_changed.emit("idle")

    def _finish_session(self, completed: bool = False) -> None:
        if self._session is None:
            return
        duration = self.engine.duration or self._session.duration
        self.history.finish(
            self._session, self.engine.position, duration, completed=completed
        )
        self._session = None

    # ---------------------------------------------------------------- shortcuts
    def _build_action_map(self) -> dict[str, Callable[[], None]]:
        return {
            "play_pause": self.toggle_pause,
            "seek_forward": lambda: self.seek_relative(self._seek_small()),
            "seek_back": lambda: self.seek_relative(-self._seek_small()),
            "volume_up": lambda: self._change_volume(5),
            "volume_down": lambda: self._change_volume(-5),
            "mute": self.toggle_mute,
            "settings_drawer": self._toggle_settings,
            "next_media": self.next_media,
            "prev_media": self.previous_media,
            "mini_player": self.mini_player_requested.emit,
            "loop": self.cycle_loop,
            "shuffle": self.toggle_shuffle,
            "speed_up": lambda: self._set_speed(self._speed + 0.25),
            "speed_down": lambda: self._set_speed(self._speed - 0.25),
            "open_file": self._open_file_dialog,
            "open_folder": self.browse_requested.emit,
            "favorite": self._toggle_favorite,
            "focus_search": self.command_palette_requested.emit,
            "command_palette": self.command_palette_requested.emit,
            "back": self._handle_back,
            "escape": self._handle_escape,
        }

    def _refresh_shortcuts(self) -> None:
        if not hasattr(self, "_action_map"):
            return
        for shortcut in self._shortcuts:
            try:
                shortcut.setEnabled(False)
                shortcut.setParent(None)
                shortcut.deleteLater()
            except RuntimeError:
                pass
        self._shortcuts.clear()
        configured = self.config.get("shortcuts", {})
        if not isinstance(configured, dict):
            configured = {}
        for action, sequence in configured.items():
            handler = self._action_map.get(str(action))
            if handler is None or not isinstance(sequence, str):
                continue
            sequence = sequence.strip()
            if not sequence:
                continue
            key = QKeySequence(sequence)
            if key.isEmpty():
                continue
            shortcut = QShortcut(key, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(handler)
            self._shortcuts.append(shortcut)
        try:
            self.engine.refresh_shortcuts()
        except Exception:
            log.debug("Could not refresh engine shortcuts", exc_info=True)

    def _on_config_changed(self, key: str) -> None:
        if key == "*" or key.startswith("shortcuts"):
            self._refresh_shortcuts()
        if key == "*" or key.startswith("theme."):
            self._accent = _accent_from(self.config)
            self.art.set_accent(self._accent)
            self.transport.set_accent(self._accent)
            self.queue_panel.set_accent(self._accent)
        if key in {"*", "playback.default_loop"}:
            self._set_loop_mode(
                str(self.config.get("playback.default_loop", "off")), persist=False
            )
        if key in {"*", "playback.default_shuffle"}:
            self._shuffle = bool(self.config.get("playback.default_shuffle", False))
            self.transport.set_shuffle(self._shuffle)
        if key in {"*", "playback.volume"}:
            self._volume = max(0, min(130, int(self.config.get("playback.volume", 80))))
            self.transport.set_volume(self._volume, self._muted)
        if key in {"*", "playback.muted"}:
            self._muted = bool(self.config.get("playback.muted", False))
            self.transport.set_volume(self._volume, self._muted)
        if key in {"*", "audio_eq.enabled", "audio_eq.bands", "audio_eq.preamp"}:
            if not self._fallback_pending:
                try:
                    self.engine.set_audio_filters(
                        build_filter_string(
                            list(self.config.get("audio_eq.bands", [0.0] * 10)),
                            float(self.config.get("audio_eq.preamp", 0.0)),
                            bool(self.config.get("audio_eq.enabled", False)),
                        )
                    )
                except Exception:
                    log.debug("Could not apply EQ from config", exc_info=True)
            if self._side == "settings":
                self.drawer.refresh(self.config)
        if key in {"*", "playback.audio_output"}:
            if self._side == "settings":
                self.drawer.refresh_devices()

    # ------------------------------------------------------------------ events
    def _handle_back(self) -> None:
        if self._side:
            self._close_side()
            return
        self.back_requested.emit()

    def _handle_escape(self) -> None:
        if self._side:
            self._close_side()
            return
        self.back_requested.emit()

    def _set_state_label(self, text: str) -> None:
        self.state_label.setText(str(text).upper())

    def _write_config(self, dotted: str, value: Any) -> None:
        try:
            if self.config.get(dotted) != value:
                self.config.set(dotted, value)
        except Exception:
            log.debug("Could not persist %s", dotted, exc_info=True)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        urls = [url for url in event.mimeData().urls() if url.isLocalFile()]
        if not urls:
            super().dropEvent(event)
            return
        paths = [normalize_path(url.toLocalFile()) for url in urls]
        self.files_dropped.emit(paths)
        if self.media_manager is not None:
            try:
                self.media_manager.import_dropped(paths)
            except Exception:
                log.debug("Dropped audio import failed", exc_info=True)
        audio_files: list[str] = []
        for path in paths:
            if os.path.isdir(path):
                first = self._first_audio_in_folder(path)
                if first:
                    audio_files.append(first)
            elif supported_extension(path) and kind_for_path(path) == "audio":
                audio_files.append(path)
        if not audio_files:
            Toast.show_message(self, "No playable audio was dropped.", "info", 3600)
            event.acceptProposedAction()
            return
        self.open_media(
            audio_files[0],
            autoplay=True,
            queue=audio_files if len(audio_files) > 1 else None,
            queue_index=0 if len(audio_files) > 1 else None,
        )
        event.acceptProposedAction()

    @staticmethod
    def _first_audio_in_folder(folder: str) -> str:
        candidates: list[str] = []
        try:
            with os.scandir(folder) as iterator:
                for entry in iterator:
                    if entry.is_file(follow_symlinks=False) and kind_for_path(entry.path) == "audio":
                        candidates.append(entry.path)
        except OSError:
            return ""
        if not candidates:
            return ""
        candidates.sort(key=lambda value: natural_key(Path(value).name))
        return candidates[0]

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.art.set_animate(not bool(self.config.get("theme.reduce_motion", False)))

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._session is not None:
            duration = self.engine.duration or self._session.duration
            self.history.update(self._session, self.engine.position, duration, force=True)
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == getattr(Qt.Key, "Key_MediaTogglePlayPause", None):
            self.toggle_pause()
            return
        if key == getattr(Qt.Key, "Key_MediaPlay", None):
            if self.engine.paused:
                self.toggle_pause()
            return
        if key == getattr(Qt.Key, "Key_MediaPause", None):
            if not self.engine.paused:
                self.toggle_pause()
            return
        if key == getattr(Qt.Key, "Key_MediaNext", None):
            self.next_media()
            return
        if key == getattr(Qt.Key, "Key_MediaPrevious", None):
            self.previous_media()
            return
        if key == getattr(Qt.Key, "Key_MediaStop", None):
            self.stop_playback()
            return
        super().keyPressEvent(event)

    def shutdown(self) -> None:
        self._finish_session(completed=False)
        self.config.changed.disconnect(self._on_config_changed)
        self._disconnect_engine()
        try:
            self.engine.shutdown()
        except Exception:
            pass
        try:
            self.engine.deleteLater()
        except Exception:
            pass
        try:
            self._attach_target.deleteLater()
        except Exception:
            pass
