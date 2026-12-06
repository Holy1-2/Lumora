"""The full Lumora playback surface.

The page owns a playback engine, the video surface, the docked settings
drawer, the transport chrome and the resume/auto-next logic.  Player chrome is
docked above and below the video rather than overlaid: libmpv paints into a
native child window that would cover any translucent Qt overlay, so docking is
what keeps every control genuinely clickable in both engines.
"""

from __future__ import annotations

import logging
import os
import random
from pathlib import Path
from typing import Any, Callable, Iterable

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from app.constants import (
    AUDIO_EXTS,
    DOCUMENT_EXTS,
    IMAGE_EXTS,
    KIND_LABELS,
    VIDEO_EXTS,
)
from app.icons import icon, pixmap
from app.paths import screenshots_dir
from app.utils import (
    clean_title,
    ext_label,
    format_duration,
    kind_for_path,
    natural_key,
    normalize_path,
    path_key,
    reveal_in_explorer,
    safe_filename,
    screenshot_name,
    short_path,
    supported_extension,
    unique_path,
)
from player.engine import (
    PlaybackEngine,
    create_engine,
    engine_diagnostics,
    qt_available,
)
from player.equalizer import build_filter_string
from player.settings_drawer import SettingsDrawer
from player.subtitle_manager import SubtitleFile, SubtitleManager
from player.surface import VideoSurface
from services.playback_history import PlaybackHistoryService, PlaybackSession
from services.auto_next import episode_display_name, find_next_episode
from ui.widgets import (
    ElidedLabel,
    IconButton,
    SeekSlider,
    Toast,
    add_menu_action,
    make_menu,
    menu_separator,
)

log = logging.getLogger(__name__)

SEEK_BUTTON_SECONDS = 10.0


# ---------------------------------------------------------------------------
# Resume / up-next banner


class PlayerBanner(QFrame):
    """A slim strip above the video for resume and auto-next decisions."""

    action_requested = Signal()
    secondary_requested = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerBanner")
        self.setStyleSheet(
            "QFrame#PlayerBanner{background:#07110E;border-bottom:1px solid #12251F;}"
        )
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 9, 10, 9)
        layout.setSpacing(12)

        self._icon = QLabel()
        self._icon.setFixedSize(18, 18)
        layout.addWidget(self._icon)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        self._title = QLabel("Resume")
        self._title.setStyleSheet("color:#EAF7F2;font-size:12px;font-weight:650;")
        self._description = QLabel("")
        self._description.setStyleSheet("color:#7C9C92;font-size:11px;")
        text_col.addWidget(self._title)
        text_col.addWidget(self._description)
        layout.addLayout(text_col, 1)

        self._action = QPushButton("Resume")
        self._action.setObjectName("Primary")
        self._action.setCursor(Qt.CursorShape.PointingHandCursor)
        self._action.clicked.connect(self._trigger_action)
        layout.addWidget(self._action)

        self._secondary = QPushButton("Start over")
        self._secondary.setObjectName("Secondary")
        self._secondary.setCursor(Qt.CursorShape.PointingHandCursor)
        self._secondary.clicked.connect(self._trigger_secondary)
        layout.addWidget(self._secondary)

        self._close = IconButton(
            "x", "Dismiss", size=26, icon_size=13, color="#6F8A81", parent=self
        )
        self._close.clicked.connect(self._trigger_dismiss)
        layout.addWidget(self._close)
        self.hide()

    # ------------------------------------------------------------------ modes
    def show_resume(
        self,
        position: float,
        duration: float,
        *,
        title: str = "",
        remaining: bool = True,
    ) -> None:
        self._icon.setPixmap(pixmap("history", "#00D6A3", 18))
        self._title.setText("Pick up where you left off")
        if remaining and duration > position:
            detail = f"{format_duration(duration - position)} left · paused at {format_duration(position)}"
        else:
            detail = f"Saved position {format_duration(position)}"
        if title:
            detail = f"{title} · {detail}"
        self._description.setText(detail)
        self._action.setText("Resume")
        self._secondary.setText("Start over")
        self.show()

    def show_up_next(
        self, title: str, seconds: int, *, subtitle: str = "Next in this folder"
    ) -> None:
        self._icon.setPixmap(pixmap("skip-forward", "#00D6A3", 18))
        self._title.setText("Up next")
        self._description.setText(f"{subtitle} · {title}")
        self._action.setText("Play now")
        self._secondary.setText("Dismiss")
        self._countdown = max(0, int(seconds))
        self._up_next_title = title
        self.show()

    def set_countdown(self, seconds: int, title: str = "") -> None:
        self._countdown = max(0, int(seconds))
        name = title or getattr(self, "_up_next_title", "")
        if self._countdown > 0:
            self._description.setText(f"Starting in {self._countdown}s · {name}")
        else:
            self._description.setText(f"Starting now · {name}")

    # ----------------------------------------------------------------- events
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
# Idle stage


class StagePlaceholder(QWidget):
    """The calm idle stage shown before anything is playing."""

    open_requested = Signal()
    browse_requested = Signal()

    def __init__(self, accent: str = "#00D6A3", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StagePlaceholder")
        self._accent = QColor(accent if QColor(accent).isValid() else "#00D6A3")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(34, 24, 34, 34)
        outer.setSpacing(0)

        wordmark = QLabel("LUMORA")
        wordmark.setStyleSheet(
            "color:#2A2A2A;font-size:11px;font-weight:700;letter-spacing:5px;"
        )
        outer.addWidget(wordmark, 0, Qt.AlignmentFlag.AlignLeft)
        outer.addStretch(1)

        center = QVBoxLayout()
        center.setSpacing(14)
        center.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self._icon = QLabel()
        self._icon.setFixedSize(74, 74)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setPixmap(pixmap("play", accent, 30))
        self._icon.setStyleSheet(
            f"background:{_rgba(accent, 0.08)};border:1px solid {_rgba(accent, 0.20)};"
            "border-radius:22px;"
        )
        center.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)

        self._title = QLabel("Nothing playing")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setStyleSheet("color:#F1F1F1;font-size:21px;font-weight:600;letter-spacing:-0.2px;")
        center.addWidget(self._title)

        self._description = QLabel(
            "Open a film, a record or a clip. Drop a file anywhere on this stage to begin."
        )
        self._description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._description.setWordWrap(True)
        self._description.setMaximumWidth(430)
        self._description.setStyleSheet("color:#777777;font-size:12px;line-height:1.5;")
        center.addWidget(self._description, 0, Qt.AlignmentFlag.AlignHCenter)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.setContentsMargins(0, 6, 0, 0)
        buttons.addStretch(1)
        open_button = QPushButton("Open file")
        open_button.setObjectName("Primary")
        open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        open_button.clicked.connect(self.open_requested.emit)
        buttons.addWidget(open_button)
        browse_button = QPushButton("Browse library")
        browse_button.setObjectName("Secondary")
        browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_button.clicked.connect(self.browse_requested.emit)
        buttons.addWidget(browse_button)
        buttons.addStretch(1)
        center.addLayout(buttons)

        outer.addLayout(center)
        outer.addStretch(2)

        hint = QLabel("Space  Play / pause     ·     F  Fullscreen     ·     Ctrl K  Command palette")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color:#3D3D3D;font-size:10px;letter-spacing:0.3px;")
        outer.addWidget(hint)

    def set_accent(self, accent: str) -> None:
        color = QColor(accent)
        if not color.isValid():
            return
        self._accent = color
        self._icon.setPixmap(pixmap("play", accent, 30))
        self._icon.setStyleSheet(
            f"background:{_rgba(accent, 0.08)};border:1px solid {_rgba(accent, 0.20)};"
            "border-radius:22px;"
        )
        self.update()

    def set_message(self, title: str, description: str) -> None:
        self._title.setText(title)
        self._description.setText(description)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#000000"))
        center_x = self.width() / 2
        center_y = self.height() * 0.42
        radius = max(260.0, min(self.width(), self.height()) * 0.55)
        gradient = QRadialGradient(center_x, center_y, radius)
        glow = QColor(self._accent)
        glow.setAlpha(20)
        gradient.setColorAt(0.0, glow)
        mid = QColor(self._accent)
        mid.setAlpha(7)
        gradient.setColorAt(0.55, mid)
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(self.rect(), gradient)

        ring_rect = QRectF(center_x - 128, center_y - 128, 256, 256)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 12), 1))
        painter.drawEllipse(ring_rect)
        ring_rect = QRectF(center_x - 168, center_y - 168, 336, 336)
        painter.setPen(QPen(QColor(255, 255, 255, 7), 1))
        painter.drawEllipse(ring_rect)
        arc = QColor(self._accent)
        arc.setAlpha(80)
        painter.setPen(QPen(arc, 1.4))
        painter.drawArc(ring_rect, 28 * 16, 84 * 16)
        painter.end()


def _rgba(color: str | QColor, alpha: float) -> str:
    value = QColor(color)
    if not value.isValid():
        value = QColor("#00D6A3")
    return f"rgba({value.red()}, {value.green()}, {value.blue()}, {max(0.0, min(1.0, alpha))})"


# ---------------------------------------------------------------------------
# Top bar


class PlayerTopBar(QFrame):
    back_requested = Signal()
    favorite_toggled = Signal()
    command_palette_requested = Signal()
    drawer_requested = Signal()
    mini_player_requested = Signal()
    fullscreen_requested = Signal()
    more_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerTopBar")
        self.setStyleSheet(
            "QFrame#PlayerTopBar{background:#000000;border-bottom:1px solid #141414;}"
        )
        self.setFixedHeight(62)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        back = IconButton(
            "arrow-left",
            "Back to library (Alt+Left)",
            size=36,
            icon_size=18,
            color="#8E8E8E",
            object_name="PlayerIcon",
            parent=self,
        )
        back.clicked.connect(self.back_requested.emit)
        layout.addWidget(back)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(2, 0, 0, 0)
        text_col.setSpacing(1)
        self.title = ElidedLabel("Nothing playing")
        self.title.setStyleSheet("color:#F3F3F3;font-size:14px;font-weight:600;")
        self.title.setMinimumWidth(100)
        self.subtitle = ElidedLabel("Choose something from your library")
        self.subtitle.setStyleSheet("color:#737373;font-size:11px;")
        self.subtitle.setMinimumWidth(100)
        text_col.addWidget(self.title)
        text_col.addWidget(self.subtitle)
        layout.addLayout(text_col, 1)

        self.kind_badge = QLabel("")
        self.kind_badge.setObjectName("Badge")
        self.kind_badge.hide()
        layout.addWidget(self.kind_badge)

        self.format_badge = QLabel("")
        self.format_badge.setObjectName("Badge")
        self.format_badge.hide()
        layout.addWidget(self.format_badge)

        layout.addSpacing(4)
        self.favorite_button = self._button("heart", "Favorite (Ctrl+D)")
        self.favorite_button.setCheckable(True)
        self.favorite_button.clicked.connect(self.favorite_toggled.emit)
        layout.addWidget(self.favorite_button)

        palette_button = self._button("search", "Command palette (Ctrl K)")
        palette_button.clicked.connect(self.command_palette_requested.emit)
        layout.addWidget(palette_button)

        self.drawer_button = self._button("sliders", "Player settings (Tab)")
        self.drawer_button.setCheckable(True)
        self.drawer_button.clicked.connect(self.drawer_requested.emit)
        layout.addWidget(self.drawer_button)

        mini_button = self._button("picture-in-picture", "Mini player (Ctrl+Shift+P)")
        mini_button.clicked.connect(self.mini_player_requested.emit)
        layout.addWidget(mini_button)

        self.fullscreen_button = self._button("maximize-2", "Fullscreen (F)")
        self.fullscreen_button.clicked.connect(self.fullscreen_requested.emit)
        layout.addWidget(self.fullscreen_button)

        more_button = self._button("more-horizontal", "More actions")
        more_button.clicked.connect(self.more_requested.emit)
        layout.addWidget(more_button)

    def _button(self, icon_name: str, tooltip: str) -> IconButton:
        return IconButton(
            icon_name,
            tooltip,
            size=34,
            icon_size=17,
            color="#8E8E8E",
            object_name="PlayerIcon",
            parent=self,
        )

    # ------------------------------------------------------------------ state
    def set_media(self, media: dict) -> None:
        path = str(media.get("path") or "")
        kind = str(media.get("kind") or kind_for_path(path) or "video")
        title = str(media.get("title") or "").strip() or clean_title(
            str(media.get("name") or path)
        )
        self.title.setText(title)
        if kind == "audio":
            artist = str(media.get("artist") or "").strip()
            album = str(media.get("album") or "").strip()
            detail = " · ".join(part for part in (artist, album) if part)
            self.subtitle.setText(detail or short_path(path))
        else:
            self.subtitle.setText(short_path(path))
        self.subtitle.setToolTip(path)
        self.kind_badge.setText(KIND_LABELS.get(kind, "Media"))
        self.kind_badge.show()
        ext = ext_label(path)
        self.format_badge.setText(ext)
        self.format_badge.setVisible(bool(ext))
        self.favorite_button.setChecked(bool(media.get("favorite")))

    def clear_media(self) -> None:
        self.title.setText("Nothing playing")
        self.subtitle.setText("Choose something from your library")
        self.subtitle.setToolTip("")
        self.kind_badge.hide()
        self.format_badge.hide()
        self.favorite_button.setChecked(False)

    def set_fullscreen(self, fullscreen: bool) -> None:
        self.fullscreen_button.set_icon_name("minimize-2" if fullscreen else "maximize-2")
        self.fullscreen_button.setToolTip(
            "Exit fullscreen (Esc)" if fullscreen else "Fullscreen (F)"
        )

    def set_drawer_open(self, open_: bool) -> None:
        self.drawer_button.setChecked(bool(open_))


# ---------------------------------------------------------------------------
# Transport chrome


class PlayerChrome(QFrame):
    play_toggled = Signal()
    seek_back_requested = Signal()
    seek_forward_requested = Signal()
    previous_requested = Signal()
    next_requested = Signal()
    seek_preview = Signal(float)
    seek_committed = Signal(float)
    volume_changed = Signal(int)
    mute_toggled = Signal()
    speed_requested = Signal()
    audio_requested = Signal()
    subtitles_requested = Signal()
    loop_requested = Signal()
    shuffle_requested = Signal()
    screenshot_requested = Signal()
    settings_requested = Signal()
    more_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerChrome")
        self.setStyleSheet(
            "QFrame#PlayerChrome{background:#050505;border-top:1px solid #151515;}"
            "QLabel#ChromeTime{color:#A8A8A8;font-size:11px;font-weight:500;}"
            "QLabel#ChromeStatus{color:#676767;font-size:11px;}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 6, 18, 12)
        layout.setSpacing(5)

        seek_row = QHBoxLayout()
        seek_row.setContentsMargins(0, 0, 0, 0)
        seek_row.setSpacing(12)
        self.current_time = QLabel("0:00")
        self.current_time.setObjectName("ChromeTime")
        self.current_time.setFixedWidth(56)
        self.current_time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.seek = SeekSlider()
        self.seek.setToolTip("Seek")
        self.seek.seek_preview.connect(self.seek_preview.emit)
        self.seek.seek_committed.connect(self.seek_committed.emit)
        self.duration_time = QLabel("0:00")
        self.duration_time.setObjectName("ChromeTime")
        self.duration_time.setFixedWidth(56)
        seek_row.addWidget(self.current_time)
        seek_row.addWidget(self.seek, 1)
        seek_row.addWidget(self.duration_time)
        layout.addLayout(seek_row)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self.previous_button = self._button("skip-back", "Previous (Ctrl+Left)", 34)
        self.previous_button.clicked.connect(self.previous_requested.emit)
        row.addWidget(self.previous_button)

        self.back_button = self._button(
            "rotate-ccw", f"Back {int(SEEK_BUTTON_SECONDS)} seconds", 34
        )
        self.back_button.clicked.connect(self.seek_back_requested.emit)
        row.addWidget(self.back_button)

        self.play_button = self._button("play", "Play / pause (Space)", 42, 20)
        self.play_button.clicked.connect(self.play_toggled.emit)
        row.addWidget(self.play_button)

        self.forward_button = self._button(
            "rotate-cw", f"Forward {int(SEEK_BUTTON_SECONDS)} seconds", 34
        )
        self.forward_button.clicked.connect(self.seek_forward_requested.emit)
        row.addWidget(self.forward_button)

        self.next_button = self._button("skip-forward", "Next (Ctrl+Right)", 34)
        self.next_button.clicked.connect(self.next_requested.emit)
        row.addWidget(self.next_button)

        row.addSpacing(10)
        self.status = QLabel("Ready")
        self.status.setObjectName("ChromeStatus")
        self.status.setMinimumWidth(55)
        row.addWidget(self.status)
        row.addStretch(1)

        self.speed_button = QPushButton("1×")
        self.speed_button.setObjectName("Ghost")
        self.speed_button.setFixedWidth(48)
        self.speed_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speed_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.speed_button.setToolTip("Playback speed")
        self.speed_button.clicked.connect(self.speed_requested.emit)
        row.addWidget(self.speed_button)

        self.subtitle_button = self._button("subtitles", "Subtitle track (V)", 34)
        self.subtitle_button.clicked.connect(self.subtitles_requested.emit)
        row.addWidget(self.subtitle_button)

        self.audio_button = self._button("audio-lines", "Audio track (A)", 34)
        self.audio_button.clicked.connect(self.audio_requested.emit)
        row.addWidget(self.audio_button)

        self.loop_button = self._button("repeat", "Loop (L)", 34)
        self.loop_button.setCheckable(True)
        self.loop_button.clicked.connect(self.loop_requested.emit)
        row.addWidget(self.loop_button)

        self.shuffle_button = self._button("shuffle", "Shuffle queue (H)", 34)
        self.shuffle_button.setCheckable(True)
        self.shuffle_button.clicked.connect(self.shuffle_requested.emit)
        row.addWidget(self.shuffle_button)

        row.addSpacing(6)
        self.mute_button = self._button("volume-2", "Mute (M)", 32)
        self.mute_button.clicked.connect(self.mute_toggled.emit)
        row.addWidget(self.mute_button)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 130)
        self.volume_slider.setValue(80)
        self.volume_slider.setFixedWidth(86)
        self.volume_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.volume_slider.setToolTip("Volume")
        self.volume_slider.valueChanged.connect(self.volume_changed.emit)
        row.addWidget(self.volume_slider)

        row.addSpacing(6)
        self.screenshot_button = self._button("camera", "Capture frame (S)", 34)
        self.screenshot_button.clicked.connect(self.screenshot_requested.emit)
        row.addWidget(self.screenshot_button)

        self.settings_button = self._button("settings", "Playback settings (Tab)", 34)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        row.addWidget(self.settings_button)

        more = self._button("more-horizontal", "More actions", 34)
        more.clicked.connect(self.more_requested.emit)
        row.addWidget(more)
        layout.addLayout(row)

    def _button(
        self, icon_name: str, tooltip: str, size: int = 34, icon_size: int = 18
    ) -> IconButton:
        return IconButton(
            icon_name,
            tooltip,
            size=size,
            icon_size=icon_size,
            color="#B4B4B4",
            object_name="PlayerIcon",
            parent=self,
        )

    # ------------------------------------------------------------------ state
    def set_active(self, active: bool) -> None:
        for widget in (
            self.previous_button,
            self.back_button,
            self.play_button,
            self.forward_button,
            self.next_button,
            self.speed_button,
            self.subtitle_button,
            self.audio_button,
            self.loop_button,
            self.shuffle_button,
            self.screenshot_button,
            self.settings_button,
        ):
            widget.setEnabled(bool(active))
        self.seek.setEnabled(bool(active))
        self.seek.setToolTip("Seek" if active else "Nothing is playing")

    def set_paused(self, paused: bool) -> None:
        self.play_button.set_icon_name("play" if paused else "pause")
        self.play_button.setToolTip(
            "Play (Space)" if paused else "Pause (Space)"
        )

    def set_times(self, position: float, duration: float) -> None:
        self.seek.set_duration(duration)
        self.seek.set_position(position)
        self.current_time.setText(format_duration(position, zero_as_dash=True))
        self.duration_time.setText(format_duration(duration, zero_as_dash=True))

    def preview_position(self, position: float) -> None:
        self.current_time.setText(format_duration(max(0.0, float(position))))

    def set_volume(self, value: int, muted: bool) -> None:
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(max(0, min(130, int(value))))
        self.volume_slider.blockSignals(False)
        if muted or value <= 0:
            self.mute_button.set_icon_name("volume-x")
        elif value < 45:
            self.mute_button.set_icon_name("volume-1")
        else:
            self.mute_button.set_icon_name("volume-2")
        self.mute_button.setToolTip(
            "Unmute (M)" if muted else f"Mute (M) · {int(value)}%"
        )

    def set_speed(self, speed: float) -> None:
        self.speed_button.setText(f"{speed:g}×")

    def set_loop(self, mode: str) -> None:
        if mode == "one":
            self.loop_button.set_icon_name("repeat-1")
            self.loop_button.setChecked(True)
            self.loop_button.setToolTip("Repeat one (L)")
        elif mode == "all":
            self.loop_button.set_icon_name("repeat")
            self.loop_button.setChecked(True)
            self.loop_button.setToolTip("Repeat all (L)")
        else:
            self.loop_button.set_icon_name("repeat")
            self.loop_button.setChecked(False)
            self.loop_button.setToolTip("Loop off (L)")

    def set_shuffle(self, enabled: bool) -> None:
        self.shuffle_button.setChecked(bool(enabled))
        self.shuffle_button.setToolTip(
            "Shuffle on (H)" if enabled else "Shuffle off (H)"
        )

    def set_status(self, text: str) -> None:
        self.status.setText(text)


# ---------------------------------------------------------------------------
# Player page


class PlayerPage(QWidget):
    back_requested = Signal()
    fullscreen_changed = Signal(bool)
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
        self.setObjectName("PlayerPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#PlayerPage{background:#000000;}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)

        self.config = config
        self.db = database
        self.media_manager = media_manager
        self.history = PlaybackHistoryService(database, config)
        self.subtitles = SubtitleManager(
            str(config.get("subtitles.encoding", "UTF-8"))
        )

        self._current: dict[str, Any] | None = None
        self._queue: list[dict[str, Any]] = []
        self._queue_index = -1
        self._session: PlaybackSession | None = None
        self._session_start = 0.0
        self._awaiting_media = False
        self._attached = False
        self._fallback_pending = False

        self._fullscreen = False
        self._chrome_visible = True
        self._volume = int(config.get("playback.volume", 80))
        self._muted = bool(config.get("playback.muted", False))
        self._speed = float(config.get("playback.default_speed", 1.0))
        self._loop_mode = str(config.get("playback.default_loop", "off"))
        self._shuffle = bool(config.get("playback.default_shuffle", False))
        self._auto_hide_ms = int(config.get("playback.auto_hide_ms", 1500))

        self._drag_base = 0.0
        self._drag_delta = 0.0
        self._drag_active = False
        self._banner_mode = ""
        self._resume_position = 0.0
        self._last_volume = max(10, self._volume)
        self._subtitle_add_pending = False
        self._pending_next_path = ""
        self._pending_next_title = ""
        self._pending_next_index: int | None = None
        self._countdown = 0
        self._shortcuts: list[QShortcut] = []
        self._engine_links: list[tuple[Any, Any]] = []

        self.surface = VideoSurface(self)
        self.engine = create_engine(config, parent=self)
        self.surface.bind_engine(self.engine)

        self._build_ui()
        self._wire_ui()
        self._connect_engine(self.engine)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._maybe_hide_chrome)

        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._on_countdown_tick)

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._restore_status)

        self._action_map = self._build_action_map()
        self._refresh_shortcuts()
        self._restore_chrome_state()
        self._apply_engine_settings()
        if not self.engine.info.is_mpv and self.engine.info.name != "unavailable":
            self._ensure_attached()
        self.config.changed.connect(self._on_config_changed)
        self._show_chrome()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = PlayerTopBar(self)
        root.addWidget(self.topbar)

        body = QWidget(self)
        body.setObjectName("PlayerBody")
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self.stage_container = QWidget(body)
        self.stage_container.setObjectName("PlayerStage")
        self.stage_container.setStyleSheet("QWidget#PlayerStage{background:#000000;}")
        stage_layout = QVBoxLayout(self.stage_container)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)

        self.banner = PlayerBanner(self.stage_container)
        stage_layout.addWidget(self.banner)

        self.stage_stack = QStackedLayout()
        self.stage_stack.setStackingMode(QStackedLayout.StackingMode.StackOne)
        accent = str(self.config.get("theme.accent", "#00D6A3"))
        self.placeholder = StagePlaceholder(accent, self.stage_container)
        self.stage_stack.addWidget(self.placeholder)
        self.stage_stack.addWidget(self.surface)
        stage_layout.addLayout(self.stage_stack, 1)
        body_layout.addWidget(self.stage_container, 1)

        self.drawer = SettingsDrawer(
            self.config, self.engine, self.surface, self.subtitles, body
        )
        body_layout.addWidget(self.drawer)
        root.addWidget(body, 1)

        self.chrome = PlayerChrome(self)
        root.addWidget(self.chrome)

        self.stage_stack.setCurrentWidget(self.placeholder)
        self.chrome.set_active(False)
        self.chrome.set_times(0.0, 0.0)

    def _wire_ui(self) -> None:
        self.topbar.back_requested.connect(self._handle_back)
        self.topbar.favorite_toggled.connect(self._toggle_favorite)
        self.topbar.command_palette_requested.connect(
            self.command_palette_requested.emit
        )
        self.topbar.drawer_requested.connect(self._toggle_drawer)
        self.topbar.mini_player_requested.connect(self.mini_player_requested.emit)
        self.topbar.fullscreen_requested.connect(self.toggle_fullscreen)
        self.topbar.more_requested.connect(lambda: self._show_more_menu())

        self.placeholder.open_requested.connect(self._open_file_dialog)
        self.placeholder.browse_requested.connect(self.browse_requested.emit)

        self.banner.action_requested.connect(self._on_banner_action)
        self.banner.secondary_requested.connect(self._on_banner_secondary)
        self.banner.dismissed.connect(self._on_banner_dismissed)

        self.chrome.play_toggled.connect(self.toggle_pause)
        self.chrome.seek_back_requested.connect(
            lambda: self.seek_relative(-SEEK_BUTTON_SECONDS)
        )
        self.chrome.seek_forward_requested.connect(
            lambda: self.seek_relative(SEEK_BUTTON_SECONDS)
        )
        self.chrome.previous_requested.connect(self.previous_media)
        self.chrome.next_requested.connect(self.next_media)
        self.chrome.seek_preview.connect(self.chrome.preview_position)
        self.chrome.seek_committed.connect(self.seek_to)
        self.chrome.volume_changed.connect(self._set_volume)
        self.chrome.mute_toggled.connect(self.toggle_mute)
        self.chrome.speed_requested.connect(self._show_speed_menu)
        self.chrome.audio_requested.connect(self._show_audio_menu)
        self.chrome.subtitles_requested.connect(self._show_subtitle_menu)
        self.chrome.loop_requested.connect(self.cycle_loop)
        self.chrome.shuffle_requested.connect(self.toggle_shuffle)
        self.chrome.screenshot_requested.connect(self.capture_screenshot)
        self.chrome.settings_requested.connect(self._toggle_drawer)
        self.chrome.more_requested.connect(lambda: self._show_more_menu())

        self.surface.clicked.connect(self._on_surface_clicked)
        self.surface.double_clicked.connect(self.toggle_fullscreen)
        self.surface.right_clicked.connect(self._on_surface_right_click)
        self.surface.wheel_step.connect(self._on_wheel_step)
        self.surface.wheel_seek.connect(self._on_wheel_seek)
        self.surface.mouse_activity.connect(self._on_activity)
        self.surface.seek_drag_started.connect(self._on_seek_drag_started)
        self.surface.seek_dragged.connect(self._on_seek_dragged)
        self.surface.seek_committed.connect(self._on_seek_committed)

        self.drawer.close_requested.connect(self._on_drawer_closed)
        self.drawer.screenshot_requested.connect(self.capture_screenshot)
        self.drawer.subtitle_file_requested.connect(self._load_subtitle_file)
        self.drawer.setup_requested.connect(self._show_setup_hint)
        self.drawer.playback_options_changed.connect(self._sync_playback_options)
        self.drawer.subtitles_reloaded.connect(self._on_subtitles_reloaded)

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
            (engine.tracks_changed, self._on_tracks_changed),
            (engine.buffering_changed, self._on_buffering),
            (engine.screenshot_saved, self._on_screenshot_saved),
            (engine.engine_failed, self._on_engine_failed),
            (engine.input_gesture, self._on_input_gesture),
        ]
        for signal, slot in links:
            try:
                signal.connect(slot)
                self._engine_links.append((signal, slot))
            except (RuntimeError, TypeError):
                log.debug("Could not connect engine signal", exc_info=True)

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
            self.engine.attach(self.surface)
        except Exception:  # noqa: BLE001 - engine_failed is the normal path
            log.exception("Playback engine attach failed")
        self._apply_engine_settings()
        self.drawer.refresh()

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
        self.surface.bind_engine(engine)
        self.drawer.set_engine(engine)
        self._connect_engine(engine)
        if not engine.info.is_mpv and engine.info.name != "unavailable":
            self._attached = True
            try:
                engine.attach(self.surface)
            except Exception:
                log.exception("Fallback engine attach failed")
        self._apply_engine_settings()
        self.drawer.refresh()

    # -------------------------------------------------------------- settings
    def _subtitle_style(self) -> dict[str, Any]:
        return {
            "font_size": int(self.config.get("subtitles.font_size", 42)),
            "font_family": str(self.config.get("subtitles.font_family", "Segoe UI")),
            "color": str(self.config.get("subtitles.color", "#F5F5F5")),
            "border_color": str(
                self.config.get("subtitles.border_color", "#000000")
            ),
            "border_size": float(self.config.get("subtitles.border_size", 2.0)),
            "position": int(self.config.get("subtitles.position", 95)),
            "bold": bool(self.config.get("subtitles.bold", False)),
        }

    def _apply_subtitle_config(self) -> None:
        visible = bool(self.config.get("subtitles.visible", True))
        delay = float(self.config.get("subtitles.delay", 0.0))
        self.subtitles.encoding = str(
            self.config.get("subtitles.encoding", "UTF-8")
        )
        self.subtitles.visible = visible
        self.subtitles.delay = delay
        style = self._subtitle_style()
        self.surface.set_subtitle_style(style)
        self.engine.set_subtitle_style(style)
        self.engine.set_subtitle_visibility(visible)
        self.engine.set_subtitle_delay(delay)
        natively_rendered = self.engine.info.is_mpv
        self.surface.set_subtitles_visible(visible and not natively_rendered)
        if natively_rendered or not visible:
            self.surface.set_subtitle("")
        else:
            self.surface.set_subtitle(
                self.subtitles.text_at(self.engine.position)
            )

    def _apply_engine_settings(self) -> None:
        engine = self.engine
        engine.set_volume(self._volume)
        engine.set_muted(self._muted)
        engine.set_speed(self._speed)
        engine.set_loop_mode(self._loop_mode)
        engine.set_aspect(str(self.config.get("video.aspect", "Default")))
        engine.set_shader(str(self.config.get("video.effect", "None")))
        engine.set_deband(bool(self.config.get("video.deband", False)))
        engine.set_hwdec(str(self.config.get("playback.hwdec", "auto-safe")))
        engine.set_video_adjustments(
            {
                "brightness": self.config.get("video.brightness", 0),
                "contrast": self.config.get("video.contrast", 0),
                "saturation": self.config.get("video.saturation", 0),
                "gamma": self.config.get("video.gamma", 0),
            }
        )
        engine.set_audio_filters(
            build_filter_string(
                list(self.config.get("audio_eq.bands", [0.0] * 10)),
                float(self.config.get("audio_eq.preamp", 0.0)),
                bool(self.config.get("audio_eq.enabled", False)),
            )
        )
        engine.set_audio_device(str(self.config.get("playback.audio_output", "")))
        self.surface.set_aspect_mode(str(self.config.get("video.aspect", "Default")))
        self._apply_subtitle_config()

    def _restore_chrome_state(self) -> None:
        self.chrome.set_paused(True)
        self.chrome.set_volume(self._volume, self._muted)
        self.chrome.set_speed(self._speed)
        self.chrome.set_loop(self._loop_mode)
        self.chrome.set_shuffle(self._shuffle)
        self.chrome.set_status(self._state_label("idle"))
        self.topbar.set_drawer_open(False)

    def _build_action_map(self) -> dict[str, Callable[[], None]]:
        return {
            "play_pause": self.toggle_pause,
            "seek_forward": lambda: self.seek_relative(self._seek_small()),
            "seek_back": lambda: self.seek_relative(-self._seek_small()),
            "frame_forward": lambda: self._frame_step(1),
            "frame_back": lambda: self._frame_step(-1),
            "volume_up": lambda: self._change_volume(5),
            "volume_down": lambda: self._change_volume(-5),
            "mute": self.toggle_mute,
            "fullscreen": self.toggle_fullscreen,
            "settings_drawer": self._toggle_drawer,
            "next_media": self.next_media,
            "prev_media": self.previous_media,
            "mini_player": self.mini_player_requested.emit,
            "screenshot": self.capture_screenshot,
            "cycle_subtitles": self.cycle_subtitles,
            "cycle_audio": self.cycle_audio,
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

    def _seek_small(self) -> float:
        return float(self.config.get("playback.seek_small", 5))

    def _seek_large(self) -> float:
        return float(self.config.get("playback.seek_large", 30))


# === PART 6 ===
    # ------------------------------------------------------------- open media
    def open_media(
        self,
        media: Any,
        start: float | None = None,
        autoplay: bool = True,
        queue: Iterable[Any] | None = None,
        queue_index: int | None = None,
    ) -> None:
        """Load a file or media record, honouring the resume policy.

        ``start`` explicitly overrides a saved resume point.  When the resume
        policy is ``ask`` the file is loaded paused at the saved position and a
        banner offers to continue or start over; ``always`` resumes playback
        directly and ``never`` starts from the beginning.
        """
        resolved = self._resolve_media(media)
        path = str(resolved.get("path") or "")
        if not path:
            return

        if queue is not None:
            self._queue = [self._resolve_media(item) for item in queue]
            if queue_index is not None:
                self._queue_index = int(queue_index)
            else:
                self._queue_index = self._find_queue_index(path)
            if self._queue and not 0 <= self._queue_index < len(self._queue):
                self._queue_index = self._find_queue_index(path)
            if self._queue and self._queue_index < 0:
                self._queue_index = 0
        else:
            self._queue = []
            self._queue_index = -1

        resume = (
            self.history.resume.offer(resolved) if start is None else None
        )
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
        self._countdown_timer.stop()
        self._pending_next_path = ""
        self._pending_next_title = ""
        self._pending_next_index = None
        self._banner_mode = ""
        self._resume_position = load_position
        self.banner.hide()

        self._current = resolved
        self._session = self.history.begin(resolved, load_position)
        self._current["duration"] = float(
            self._current.get("duration") or 0.0
        )
        self._update_topbar()

        duration = float(resolved.get("duration") or 0.0)
        self.chrome.set_active(True)
        self.chrome.set_times(load_position, duration)
        self.chrome.set_paused(bool(pause))
        self._show_stage()
        self._show_chrome()

        if self.engine.info.name == "unavailable":
            self._session = None
            detail = self.engine.info.detail or (
                "Install libmpv, or make sure Qt Multimedia is available, "
                "then reopen this file."
            )
            self._show_placeholder("Playback unavailable", detail)
            self.chrome.set_active(False)
            self.chrome.set_times(0.0, 0.0)
            self._set_status(self._state_label("error"))
            Toast.show_message(
                self,
                f"Playback is unavailable. {detail}",
                "alert-circle",
                5200,
            )
            self.media_changed.emit(resolved)
            return

        self.subtitles.auto_load(path)
        self._apply_subtitle_config()
        self._subtitle_add_pending = bool(
            self.subtitles.active_path
        ) and self.engine.info.is_mpv

        self._ensure_attached()
        self._awaiting_media = True
        self._set_status(self._state_label("loading"))
        try:
            self.engine.load(path, load_position, pause)
        except Exception as exc:  # noqa: BLE001 - reported through the UI
            log.exception("Could not load %s", path)
            self._on_engine_error(str(exc))

        if resume is not None and resume.ask:
            self._banner_mode = "resume"
            self.banner.show_resume(
                resume.position,
                resume.duration or duration,
                remaining=True,
            )
            self._show_chrome()
        else:
            self._banner_mode = ""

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
                    "kind": kind_for_path(path) or "video",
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
        resolved.setdefault("kind", kind_for_path(path) or "video")
        resolved.setdefault("title", clean_title(Path(path).name))
        resolved.setdefault("duration", 0.0)
        resolved.setdefault("favorite", 0)
        return resolved

    def _find_queue_index(self, path: str) -> int:
        wanted = path_key(path)
        for index, item in enumerate(self._queue):
            if path_key(str(item.get("path") or "")) == wanted:
                return index
        return -1

    def _update_topbar(self) -> None:
        if self._current:
            self.topbar.set_media(self._current)
            self.topbar.favorite_button.setChecked(
                bool(self._current.get("favorite"))
            )
        else:
            self.topbar.clear_media()

    def _show_stage(self) -> None:
        self.stage_stack.setCurrentWidget(self.surface)
        self.surface.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_placeholder(self, title: str, description: str) -> None:
        self.placeholder.set_message(title, description)
        self.stage_stack.setCurrentWidget(self.placeholder)

    def _reset_placeholder(self) -> None:
        self.placeholder.set_message(
            "Nothing playing",
            "Open a film, a record or a clip. Drop a file anywhere on this "
            "stage to begin.",
        )

    # ------------------------------------------------------------- files/queue
    def _open_file_dialog(self) -> None:
        start_dir = str(self.config.get("library.last_import_dir", "") or "")
        if not start_dir or not os.path.isdir(start_dir):
            if self._current and self._current.get("path"):
                start_dir = os.path.dirname(str(self._current["path"]))
            else:
                start_dir = os.path.expanduser("~")

        video_filter = "Video (" + " ".join(
            f"*{ext}" for ext in sorted(VIDEO_EXTS)
        ) + ")"
        audio_filter = "Audio (" + " ".join(
            f"*{ext}" for ext in sorted(AUDIO_EXTS)
        ) + ")"
        all_filter = "Media (" + " ".join(
            f"*{ext}" for ext in sorted(VIDEO_EXTS | AUDIO_EXTS)
        ) + ")"
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Open media",
            start_dir,
            f"{all_filter};;{video_filter};;{audio_filter};;All files (*.*)",
        )
        if not paths:
            return
        self.config.set("library.last_import_dir", os.path.dirname(paths[0]))
        self.open_media(paths[0], autoplay=True, queue=paths, queue_index=0)
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _open_path(self, path: str, *, autoplay: bool = True) -> None:
        if not path:
            return
        self.open_media(path, autoplay=autoplay)

    def _folder_media_paths(self) -> list[str]:
        if not self._current:
            return []
        current_path = str(self._current.get("path") or "")
        if not current_path:
            return []
        folder = os.path.dirname(current_path)
        kind = str(self._current.get("kind") or "video")
        extensions = AUDIO_EXTS if kind == "audio" else VIDEO_EXTS
        try:
            with os.scandir(folder) as iterator:
                files = [
                    entry.path
                    for entry in iterator
                    if entry.is_file(follow_symlinks=False)
                    and Path(entry.name).suffix.lower() in extensions
                ]
        except OSError:
            return []
        return sorted(files, key=lambda value: natural_key(Path(value).name))

    def _next_folder_path(self) -> str | None:
        if not self._current:
            return None
        current_path = str(self._current.get("path") or "")
        files = self._folder_media_paths()
        if not files:
            return None
        if self._shuffle:
            choices = [
                value
                for value in files
                if path_key(value) != path_key(current_path)
            ]
            if choices:
                return random.choice(choices)
            return files[0] if self._loop_mode == "all" else None

        episode = find_next_episode(current_path, files)
        if episode and os.path.exists(episode):
            return episode

        wanted = path_key(current_path)
        index = next(
            (i for i, value in enumerate(files) if path_key(value) == wanted),
            -1,
        )
        if index >= 0 and index + 1 < len(files):
            return files[index + 1]
        if self._loop_mode == "all" and files:
            return files[0]
        return None

    def _previous_folder_path(self) -> str | None:
        if not self._current:
            return None
        files = self._folder_media_paths()
        if not files:
            return None
        if self._shuffle:
            return random.choice(files)
        wanted = path_key(str(self._current.get("path") or ""))
        index = next(
            (i for i, value in enumerate(files) if path_key(value) == wanted),
            -1,
        )
        if index > 0:
            return files[index - 1]
        if self._loop_mode == "all" and files:
            return files[-1]
        return None

    def _next_queue_index(self) -> int | None:
        if not self._queue:
            return None
        current = self._queue_index
        if self._shuffle:
            choices = [
                index
                for index in range(len(self._queue))
                if index != current
            ]
            if choices:
                return random.choice(choices)
            return 0 if self._loop_mode == "all" else None
        index = current + 1
        if index < len(self._queue):
            return index
        if self._loop_mode == "all":
            return 0
        return None

    def _previous_queue_index(self) -> int | None:
        if not self._queue:
            return None
        current = self._queue_index
        if self._shuffle:
            return random.randrange(len(self._queue))
        index = current - 1
        if index >= 0:
            return index
        if self._loop_mode == "all":
            return len(self._queue) - 1
        return None

    def next_media(self) -> None:
        if not self._current:
            self._open_file_dialog()
            return
        if self._queue:
            index = self._next_queue_index()
            if index is None:
                self._set_status("End of queue", 2500)
                self._show_chrome()
                return
            self.open_media(
                self._queue[index],
                autoplay=True,
                queue=self._queue,
                queue_index=index,
            )
            return
        path = self._next_folder_path()
        if not path:
            self._set_status("No next item", 2200)
            return
        self._open_path(path, autoplay=True)

    def previous_media(self) -> None:
        if not self._current:
            self._open_file_dialog()
            return
        if self.engine.position > 4.0:
            self.seek_to(0.0)
            return
        if self._queue:
            index = self._previous_queue_index()
            if index is None:
                self._set_status("Start of queue", 2200)
                return
            self.open_media(
                self._queue[index],
                autoplay=True,
                queue=self._queue,
                queue_index=index,
            )
            return
        path = self._previous_folder_path()
        if not path:
            self.seek_to(0.0)
            return
        self._open_path(path, autoplay=True)

    # ------------------------------------------------------------- lifecycle
    def stop_playback(self) -> None:
        self._finish_session(completed=False)
        try:
            self.engine.stop()
        except Exception:
            log.debug("Engine stop failed", exc_info=True)
        self._countdown_timer.stop()
        self._hide_timer.stop()
        self._status_timer.stop()
        self._pending_next_path = ""
        self._pending_next_title = ""
        self._pending_next_index = None
        self._banner_mode = ""
        self.banner.hide()
        self._current = None
        self._queue = []
        self._queue_index = -1
        self._awaiting_media = False
        self._update_topbar()
        self.chrome.set_active(False)
        self.chrome.set_times(0.0, 0.0)
        self.chrome.set_paused(True)
        self.chrome.set_status(self._state_label("idle"))
        self._reset_placeholder()
        self.stage_stack.setCurrentWidget(self.placeholder)
        self._show_chrome()
        self.media_changed.emit(None)
        self.state_changed.emit("idle")

    def export_playback(self) -> dict[str, Any] | None:
        """Return a serialisable snapshot for the mini-player hand-off."""
        if not self._current:
            return None
        duration = self.engine.duration or float(
            self._current.get("duration") or 0.0
        )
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
            "queue": [
                str(item.get("path") or "")
                for item in self._queue
                if item.get("path")
            ],
            "queue_index": self._queue_index,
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
        self.chrome.set_shuffle(self._shuffle)
        self.chrome.set_speed(self._speed)
        self.chrome.set_volume(self._volume, self._muted)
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


# === PART 7 ===
    # ------------------------------------------------------------- transport
    def toggle_pause(self) -> None:
        if not self._current:
            self._open_file_dialog()
            return
        self._show_chrome()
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
            log.debug("Toggle pause failed", exc_info=True)

    def seek_to(self, seconds: float) -> None:
        duration = self.engine.duration or float(
            self._current.get("duration") or 0.0
        ) if self._current else self.engine.duration
        target = max(0.0, float(seconds))
        if duration > 0:
            target = min(target, duration)
        try:
            self.engine.seek(target)
        except Exception:
            log.debug("Seek failed", exc_info=True)
            return
        self.chrome.set_times(target, duration)
        if self._session is not None:
            self.history.update(self._session, target, duration, force=True)
        self._update_subtitle_overlay()
        self._show_chrome()

    def seek_relative(self, delta: float) -> None:
        if not self._current:
            return
        self.seek_to(self.engine.position + float(delta))
        sign = "+" if delta >= 0 else "-"
        self._set_status(
            f"{sign}{format_duration(abs(delta))}", 1200
        )

    def _frame_step(self, direction: int) -> None:
        if not self._current:
            return
        try:
            self.engine.frame_step(direction)
        except Exception:
            log.debug("Frame step failed", exc_info=True)
        self._set_status(
            "Next frame" if direction >= 0 else "Previous frame", 1200
        )

    # ----------------------------------------------------------------- volume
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
            log.debug("Volume change failed", exc_info=True)
        self.chrome.set_volume(volume, self._muted)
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
            log.debug("Mute change failed", exc_info=True)
        self.chrome.set_volume(self._volume, self._muted)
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
        self._set_status(
            "Muted" if self._muted else f"Volume {self._volume}%", 1100
        )
        self._show_chrome()

    def toggle_mute(self) -> None:
        if self._muted or self._volume <= 0:
            if self._volume <= 0:
                self._set_volume(max(10, self._last_volume))
            self._set_muted(False)
            self._set_status("Sound on", 1200)
        else:
            self._last_volume = max(10, self._volume)
            self._set_muted(True)
            self._set_status("Muted", 1200)
        self._show_chrome()

    def _set_speed(self, value: float, persist: bool = True) -> None:
        speed = max(0.25, min(3.0, round(float(value) * 4) / 4))
        self._speed = speed
        try:
            self.engine.set_speed(speed)
        except Exception:
            log.debug("Speed change failed", exc_info=True)
        self.chrome.set_speed(speed)
        self._set_status(f"Speed {speed:g}×", 1400)
        if (
            persist
            and abs(float(self.config.get("playback.default_speed", 1.0)) - speed)
            > 0.001
        ):
            self._write_config("playback.default_speed", speed)

    def _show_speed_menu(self) -> None:
        menu = make_menu(self)
        for speed in (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0):
            label = "Normal (1×)" if speed == 1.0 else f"{speed:g}×"
            add_menu_action(
                menu,
                label,
                icon_name="gauge" if speed == 1.0 else None,
                callback=lambda value=speed: self._set_speed(value),
                checkable=True,
                checked=abs(self._speed - speed) < 0.01,
            )
        menu.exec(QCursor.pos())

    # ------------------------------------------------------------------- loop
    def _set_loop_mode(self, mode: str, persist: bool = True) -> None:
        mode = mode if mode in {"off", "one", "all"} else "off"
        self._loop_mode = mode
        self.chrome.set_loop(mode)
        try:
            self.engine.set_loop_mode(mode)
        except Exception:
            log.debug("Loop change failed", exc_info=True)
        if persist and str(self.config.get("playback.default_loop", "off")) != mode:
            self._write_config("playback.default_loop", mode)

    def cycle_loop(self) -> None:
        order = {"off": "all", "all": "one", "one": "off"}
        self._set_loop_mode(order.get(self._loop_mode, "off"))
        label = {
            "off": "Loop off",
            "all": "Repeat all",
            "one": "Repeat one",
        }.get(self._loop_mode, "Loop off")
        self._set_status(label, 1600)
        self._show_chrome()

    def toggle_shuffle(self) -> None:
        self._shuffle = not self._shuffle
        self.chrome.set_shuffle(self._shuffle)
        self._set_status(
            "Shuffle on" if self._shuffle else "Shuffle off", 1500
        )
        if bool(self.config.get("playback.default_shuffle", False)) != self._shuffle:
            self._write_config("playback.default_shuffle", self._shuffle)
        self._show_chrome()

    # ----------------------------------------------------------------- tracks
    def _select_audio_track(self, track_id: Any) -> None:
        try:
            self.engine.set_audio_track(track_id)
        except Exception:
            log.debug("Audio track change failed", exc_info=True)
            return
        track = next(
            (t for t in self.engine.audio_tracks() if str(t.id) == str(track_id)),
            None,
        )
        self._set_status(
            f"Audio: {track.label()}" if track else "Audio track changed", 2200
        )
        self._show_chrome()

    def _select_embedded_subtitle(self, track_id: Any) -> None:
        self.subtitles.active_path = ""
        self.subtitles.cues = []
        try:
            self.engine.set_subtitle_track(track_id)
        except Exception:
            log.debug("Subtitle track change failed", exc_info=True)
        self.surface.set_subtitle("")
        self.drawer.refresh_tracks()
        track = next(
            (t for t in self.engine.subtitle_tracks() if str(t.id) == str(track_id)),
            None,
        )
        self._set_status(
            f"Subtitles: {track.label()}" if track else "Subtitles changed", 2200
        )

    def _select_external_subtitle(self, path: str) -> None:
        if not path:
            return
        self.subtitles.load(path)
        if self.engine.info.is_mpv:
            self.engine.add_subtitle_file(path)
        self._apply_subtitle_config()
        self.surface.set_subtitle(
            self.subtitles.text_at(self.engine.position)
            if not self.engine.info.is_mpv
            else ""
        )
        self.drawer.refresh_tracks()
        self._set_status(f"Subtitles: {Path(path).stem}", 2400)
        self._show_chrome()

    def _turn_off_subtitles(self) -> None:
        try:
            self.engine.set_subtitle_track("no")
        except Exception:
            pass
        self.subtitles.clear()
        self.surface.set_subtitle("")
        self.drawer.refresh_tracks()
        self._set_status("Subtitles off", 1800)

    def _show_audio_menu(self) -> None:
        menu = make_menu(self)
        tracks = self.engine.audio_tracks()
        if not tracks:
            add_menu_action(
                menu,
                "No selectable audio tracks",
                enabled=False,
            )
        else:
            for track in tracks:
                add_menu_action(
                    menu,
                    track.label(),
                    icon_name="audio-lines",
                    callback=lambda value=track.id: self._select_audio_track(value),
                    checkable=True,
                    checked=track.selected,
                )
        menu_separator(menu)
        add_menu_action(
            menu,
            "Audio settings…",
            icon_name="sliders",
            callback=lambda: self._open_settings_page("audio"),
        )
        menu.exec(QCursor.pos())

    def _show_subtitle_menu(self) -> None:
        menu = make_menu(self)
        tracks = self.engine.subtitle_tracks()
        active_path = self.subtitles.active_path
        add_menu_action(
            menu,
            "Off",
            icon_name="subtitles",
            callback=self._turn_off_subtitles,
            checkable=True,
            checked=not active_path and not any(t.selected for t in tracks),
        )
        for track in tracks:
            add_menu_action(
                menu,
                track.label(),
                callback=lambda value=track.id: self._select_embedded_subtitle(value),
                checkable=True,
                checked=track.selected and not active_path,
            )
        if self.subtitles.files:
            menu_separator(menu)
            for subtitle in self.subtitles.files:
                selected = path_key(subtitle.path) == path_key(active_path)
                add_menu_action(
                    menu,
                    f"External · {subtitle.label}",
                    callback=lambda value=subtitle.path: self._select_external_subtitle(value),
                    checkable=True,
                    checked=selected,
                )
        menu_separator(menu)
        add_menu_action(
            menu,
            "Load subtitle file…",
            icon_name="folder-open",
            callback=self._load_subtitle_file,
        )
        add_menu_action(
            menu,
            "Subtitle settings…",
            icon_name="sliders",
            callback=lambda: self._open_settings_page("subtitles"),
        )
        menu.exec(QCursor.pos())

    def cycle_audio(self) -> None:
        tracks = self.engine.audio_tracks()
        if not tracks:
            self._set_status("No alternate audio tracks", 2000)
            Toast.show_message(
                self,
                "This file does not expose selectable audio tracks.",
                "info",
                2600,
            )
            return
        self.engine.cycle_audio_track()
        selected = next((t for t in self.engine.audio_tracks() if t.selected), None)
        self._set_status(
            f"Audio: {selected.label()}" if selected else "Audio track changed",
            2200,
        )
        self._show_chrome()

    def cycle_subtitles(self) -> None:
        tracks = self.engine.subtitle_tracks()
        if tracks:
            self.engine.cycle_subtitle_track()
            selected = next(
                (t for t in self.engine.subtitle_tracks() if t.selected), None
            )
            self._set_status(
                f"Subtitles: {selected.label()}"
                if selected
                else "Subtitles off",
                2200,
            )
            self._show_chrome()
            return
        files = list(self.subtitles.files)
        if not files and self._current:
            files = list(self.subtitles.scan(str(self._current.get("path") or "")))
        if not files:
            self._set_status("No subtitle files found", 2200)
            Toast.show_message(
                self,
                "No subtitle tracks or sidecar subtitle files were found.",
                "info",
                2600,
            )
            return
        active = path_key(self.subtitles.active_path) if self.subtitles.active_path else ""
        index = -1
        if active:
            index = next(
                (i for i, f in enumerate(files) if path_key(f.path) == active),
                -1,
            )
        if index + 1 < len(files):
            self._select_external_subtitle(files[index + 1].path)
        else:
            self._turn_off_subtitles()

    def _load_subtitle_file(self) -> None:
        start_dir = (
            os.path.dirname(str(self._current.get("path") or ""))
            if self._current
            else os.path.expanduser("~")
        )
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load subtitle",
            start_dir,
            "Subtitles (*.srt *.vtt *.ass *.ssa *.sub);;All files (*.*)",
        )
        if not path:
            return
        self._select_external_subtitle(path)

    def _open_settings_page(self, page: str | None = None) -> None:
        if not self.drawer.is_open():
            self.drawer.open_panel()
            self.topbar.set_drawer_open(True)
        if page:
            try:
                self.drawer._switch_page(page)
            except Exception:
                pass
        self._show_chrome()

    # -------------------------------------------------------------- screenshot
    def capture_screenshot(self) -> None:
        if not self._current:
            Toast.show_message(self, "Open something before capturing a frame.", "info")
            return
        folder = screenshots_dir(str(self.config.get("playback.screenshot_folder", "") or ""))
        prefix = safe_filename(
            clean_title(Path(str(self._current.get("path") or "Lumora")).name),
            "Lumora",
        )
        destination = unique_path(folder / screenshot_name(prefix))
        try:
            okay = self.engine.screenshot(str(destination))
        except Exception:
            log.exception("Screenshot failed")
            okay = False
        if okay:
            self._set_status("Capturing frame…", 1600)
        else:
            Toast.show_message(
                self,
                "A frame is not available yet. Try again once the picture is stable.",
                "alert-circle",
            )

    # ---------------------------------------------------------------- actions
    def _toggle_favorite(self) -> None:
        if not self._current:
            return
        media_id = int(self._current.get("id") or 0)
        if media_id <= 0 and self.media_manager is not None:
            row = self.media_manager.ensure_media(
                str(self._current.get("path") or "")
            )
            if row:
                media_id = int(row.get("id") or 0)
                self._current["id"] = media_id
                self._current.update(
                    {
                        key: row[key]
                        for key in ("title", "kind", "duration", "thumb")
                        if key in row
                    }
                )
        if media_id <= 0:
            Toast.show_message(
                self,
                "This file is not in your library yet, so it cannot be favorited.",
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
        self.topbar.favorite_button.setChecked(favorite)
        self._update_topbar()
        Toast.show_message(
            self,
            "Added to favorites" if favorite else "Removed from favorites",
            "heart" if favorite else "check-circle",
        )

    def _build_player_menu(self) -> QMenu:
        menu = make_menu(self)
        playing = bool(self._current) and not self.engine.paused
        add_menu_action(
            menu,
            "Pause" if playing else "Play",
            icon_name="pause" if playing else "play",
            callback=self.toggle_pause,
        )
        add_menu_action(
            menu,
            f"Back {format_duration(self._seek_small())}",
            icon_name="rotate-ccw",
            callback=lambda: self.seek_relative(-self._seek_small()),
        )
        add_menu_action(
            menu,
            f"Forward {format_duration(self._seek_small())}",
            icon_name="rotate-cw",
            callback=lambda: self.seek_relative(self._seek_small()),
        )
        menu_separator(menu)
        add_menu_action(
            menu,
            "Previous",
            icon_name="skip-back",
            callback=self.previous_media,
        )
        add_menu_action(
            menu,
            "Next",
            icon_name="skip-forward",
            callback=self.next_media,
        )
        add_menu_action(
            menu,
            "Favorite",
            icon_name="heart",
            callback=self._toggle_favorite,
            checkable=True,
            checked=bool(self._current and self._current.get("favorite")),
            enabled=bool(self._current),
        )
        menu_separator(menu)
        add_menu_action(
            menu,
            "Load subtitle file…",
            icon_name="folder-open",
            callback=self._load_subtitle_file,
            enabled=bool(self._current),
        )
        add_menu_action(
            menu,
            "Take screenshot",
            icon_name="camera",
            callback=self.capture_screenshot,
            enabled=bool(self._current),
        )
        add_menu_action(
            menu,
            "Playback settings",
            icon_name="settings",
            callback=lambda: self._open_settings_page(),
        )
        add_menu_action(
            menu,
            "Mini player",
            icon_name="picture-in-picture",
            callback=self.mini_player_requested.emit,
            enabled=bool(self._current),
        )
        add_menu_action(
            menu,
            "Fullscreen",
            icon_name="maximize-2",
            callback=self.toggle_fullscreen,
        )
        if self._current:
            menu_separator(menu)
            add_menu_action(
                menu,
                "Copy file path",
                icon_name="copy",
                callback=self._copy_path,
            )
            add_menu_action(
                menu,
                "Show in Explorer",
                icon_name="folder-open",
                callback=self._reveal_current,
            )
        menu_separator(menu)
        add_menu_action(
            menu,
            "Stop playback",
            icon_name="x",
            callback=self.stop_playback,
            enabled=bool(self._current),
        )
        add_menu_action(
            menu,
            "Back to library",
            icon_name="arrow-left",
            callback=self._handle_back,
        )
        return menu

    def _show_more_menu(self) -> None:
        self._build_player_menu().exec(QCursor.pos())

    def _on_surface_right_click(self, global_pos: QPoint | None = None) -> None:
        if not bool(self.config.get("gestures.right_click_menu", True)):
            return
        self._show_chrome()
        self._build_player_menu().exec(global_pos or QCursor.pos())

    def _copy_path(self) -> None:
        if not self._current:
            return
        path = str(self._current.get("path") or "")
        QApplication.clipboard().setText(path)
        Toast.show_message(self, "File path copied", "copy")

    def _reveal_current(self) -> None:
        if not self._current:
            return
        path = str(self._current.get("path") or "")
        if reveal_in_explorer(path):
            Toast.show_message(self, "Opened in Explorer", "folder-open")
        else:
            Toast.show_message(
                self, "The file is no longer available.", "alert-circle"
            )

    def _show_setup_hint(self) -> None:
        diagnostics = engine_diagnostics()
        if not diagnostics.get("mpv_available"):
            message = (
                "libmpv was not found, so Lumora is using the Qt Multimedia "
                "fallback. Run `python scripts/install_mpv.py` from the project "
                "folder, restart Lumora and reopen the file to unlock the EQ, "
                "shader effects and native frame capture."
            )
        else:
            detail = self.engine.info.detail or "Ready"
            message = (
                f"Active engine: {self.engine.info.display_name}. {detail}. "
                f"libmpv: {diagnostics.get('mpv_dll') or 'found'}"
            )
        Toast.show_message(self, message, "info", 7200)


# === PART 8 ===
    # ------------------------------------------------------------- engine I/O
    def _on_position(self, value: float) -> None:
        if not self._current:
            return
        duration = self.engine.duration or float(
            self._current.get("duration") or 0.0
        )
        if not self._drag_active:
            self.chrome.set_times(value, duration)
        if self._session is not None:
            self.history.update(self._session, value, duration)
        self._update_subtitle_overlay()

    def _on_duration(self, value: float) -> None:
        if value <= 0 or not self._current:
            return
        self._current["duration"] = float(value)
        if self._session is not None:
            self._session.duration = float(value)
        self.chrome.set_times(self.engine.position, float(value))

    def _on_paused(self, paused: bool) -> None:
        self.chrome.set_paused(bool(paused))
        if paused:
            self._show_chrome()
            if self._session is not None:
                duration = self.engine.duration or self._session.duration
                self.history.pause(
                    self._session, self.engine.position, duration
                )
        else:
            if self._banner_mode == "resume":
                self.banner.hide()
                self._banner_mode = ""
            self._arm_hide_timer()

    def _on_volume(self, value: int) -> None:
        self._volume = max(0, min(130, int(value)))
        if self._volume > 0:
            self._last_volume = self._volume
        self.chrome.set_volume(self._volume, self._muted)
        if (
            bool(self.config.get("playback.remember_volume", True))
            and int(self.config.get("playback.volume", 80)) != self._volume
        ):
            self._write_config("playback.volume", self._volume)

    def _on_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.chrome.set_volume(self._volume, self._muted)
        if (
            bool(self.config.get("playback.remember_volume", True))
            and bool(self.config.get("playback.muted", False)) != self._muted
        ):
            self._write_config("playback.muted", self._muted)

    def _on_speed(self, value: float) -> None:
        self._speed = max(0.25, min(3.0, float(value)))
        self.chrome.set_speed(self._speed)

    def _on_engine_state(self, state: str) -> None:
        self.state_changed.emit(state)
        if state == "loading":
            self._set_status(self._state_label("loading"))
            if self._current:
                self._show_stage()
        elif state == "playing":
            self._set_status(self._state_label("playing"))
            if self._current:
                self._show_stage()
            self._arm_hide_timer()
        elif state == "paused":
            self._set_status(self._state_label("paused"))
            self._show_chrome()
        elif state == "ended":
            self._set_status(self._state_label("ended"))
            self._show_chrome()
        elif state == "error":
            self._set_status(self._state_label("error"))
            self._show_chrome()
        elif state == "idle":
            self._set_status(self._state_label("idle"))

    def _on_media_loaded(self) -> None:
        self._awaiting_media = False
        if not self._current:
            return
        duration = self.engine.duration or float(
            self._current.get("duration") or 0.0
        )
        if duration > 0:
            self._current["duration"] = duration
            if self._session is not None:
                self._session.duration = duration
        self._apply_engine_settings()
        self.chrome.set_times(self.engine.position, duration)
        self.chrome.set_paused(self.engine.paused)
        self.chrome.set_active(True)
        self._show_stage()
        if (
            self._subtitle_add_pending
            and self.engine.info.is_mpv
            and self.subtitles.active_path
        ):
            self.engine.add_subtitle_file(self.subtitles.active_path)
            self._subtitle_add_pending = False
        self._apply_subtitle_config()
        self.drawer.refresh_tracks()
        self._set_status(
            self._state_label("paused" if self.engine.paused else "playing")
        )
        if self.engine.paused:
            self._show_chrome()
        else:
            self._arm_hide_timer()

    def _on_tracks_changed(self) -> None:
        self.drawer.refresh_tracks()

    def _on_buffering(self, buffering: bool) -> None:
        if buffering:
            self._set_status("Buffering…")
        else:
            self._restore_status()

    def _on_screenshot_saved(self, path: str) -> None:
        name = Path(path).name
        self._set_status("Frame captured", 2200)
        Toast.show_message(self, f"Saved {name}", "camera", 3600)

    def _on_engine_error(self, message: str) -> None:
        self._awaiting_media = False
        self._set_status(self._state_label("error"))
        self._show_chrome()
        Toast.show_message(
            self,
            str(message) or "Playback could not continue.",
            "alert-circle",
            5200,
        )

    def _on_engine_failed(self, message: str) -> None:
        log.error("Playback engine failed: %s", message)
        if self._fallback_pending:
            return
        if not (self.engine.info.is_mpv and qt_available()):
            self._engine_unavailable(message)
            return
        state = self.export_playback()
        self._fallback_pending = True
        try:
            self._finish_session(completed=False)
            fallback = create_engine(self.config, force="qt", parent=self)
            if fallback.info.name == "unavailable":
                fallback.deleteLater()
                self._engine_unavailable(message)
                return
            self._replace_engine(fallback)
            Toast.show_message(
                self,
                "libmpv could not start, so playback switched to the "
                "Qt Multimedia fallback.",
                "alert-circle",
                6200,
            )
            if state:
                self.restore_playback(
                    state, autoplay=not bool(state.get("paused", True))
                )
            else:
                self.stop_playback()
        except Exception:
            log.exception("Engine fallback failed")
            self._engine_unavailable(message)
        finally:
            self._fallback_pending = False

    def _engine_unavailable(self, message: str) -> None:
        self._session = None
        detail = str(message) or self.engine.info.detail or (
            "No playback engine is available."
        )
        self._show_placeholder(
            "Playback unavailable",
            detail
            + " Install libmpv with scripts/install_mpv.py, or make sure Qt "
            "Multimedia is installed.",
        )
        self.chrome.set_active(False)
        self._set_status(self._state_label("error"))
        self._show_chrome()
        Toast.show_message(self, detail, "alert-circle", 6200)

    def _update_subtitle_overlay(self) -> None:
        if not self._current:
            self.surface.set_subtitle("")
            return
        if self.engine.info.is_mpv:
            self.surface.set_subtitle("")
        else:
            self.surface.set_subtitle(
                self.subtitles.text_at(self.engine.position)
            )

    def _on_input_gesture(self, gesture: str) -> None:
        if gesture == "activity":
            self._on_activity()
            return
        if gesture == "toggle":
            self.toggle_pause()
            return
        if gesture == "context":
            self._on_surface_right_click(QCursor.pos())
            return
        if gesture == "wheel_up":
            self._change_volume(5)
            return
        if gesture == "wheel_down":
            self._change_volume(-5)
            return
        if gesture == "wheel_seek_forward":
            self.seek_relative(self._seek_large())
            return
        if gesture == "wheel_seek_back":
            self.seek_relative(-self._seek_large())
            return
        action = self._action_map.get(gesture) if hasattr(self, "_action_map") else None
        if action is not None:
            try:
                action()
            except Exception:
                log.debug("Gesture %s failed", gesture, exc_info=True)

    # --------------------------------------------------------------- auto next
    def _on_playback_ended(self) -> None:
        if not self._current:
            return
        if self.engine.state == "error":
            return
        if self._loop_mode == "one":
            self.seek_to(0.0)
            try:
                self.engine.play()
            except Exception:
                pass
            return

        self._finish_session(completed=True)
        self._show_chrome()
        auto_next = bool(self.config.get("playback.auto_next", True))
        next_path: str | None = None
        next_index: int | None = None
        if self._queue:
            next_index = self._next_queue_index()
            if next_index is not None:
                next_path = str(
                    self._queue[next_index].get("path") or ""
                )
        elif auto_next or self._loop_mode == "all":
            next_path = self._next_folder_path()

        should_advance = bool(next_path) and (
            bool(self._queue) or auto_next or self._loop_mode == "all"
        )
        if should_advance and next_path:
            self._show_up_next_banner(next_path, next_index)
            return
        self._set_status(self._state_label("ended"), 3200)
        self.chrome.set_status(self._state_label("ended"))

    def _show_up_next_banner(
        self, next_path: str, next_index: int | None = None
    ) -> None:
        delay = max(0, int(self.config.get("playback.auto_next_delay", 5)))
        title = episode_display_name(next_path)
        self._pending_next_path = next_path
        self._pending_next_title = title
        self._pending_next_index = next_index
        self._banner_mode = "up_next"
        if delay <= 0:
            self._play_pending_next()
            return
        self._countdown = delay
        self.banner.show_up_next(title, delay)
        self.banner.set_countdown(delay, title)
        self._countdown_timer.start()
        self._set_status("Up next")
        self._show_chrome()

    def _on_countdown_tick(self) -> None:
        if not self._pending_next_path:
            self._countdown_timer.stop()
            return
        self._countdown = max(0, self._countdown - 1)
        self.banner.set_countdown(self._countdown, self._pending_next_title)
        if self._countdown <= 0:
            self._countdown_timer.stop()
            self._play_pending_next()

    def _play_pending_next(self) -> None:
        path = self._pending_next_path
        index = getattr(self, "_pending_next_index", None)
        self._pending_next_path = ""
        self._pending_next_title = ""
        self._pending_next_index = None
        self._banner_mode = ""
        self.banner.hide()
        if self._queue and index is not None and 0 <= index < len(self._queue):
            self.open_media(
                self._queue[index],
                autoplay=True,
                queue=self._queue,
                queue_index=index,
            )
            return
        if path:
            self._open_path(path, autoplay=True)

    def _on_banner_action(self) -> None:
        mode = self._banner_mode
        self._banner_mode = ""
        self._countdown_timer.stop()
        if mode == "resume":
            if self._resume_position > 0:
                self.seek_to(self._resume_position)
            try:
                self.engine.play()
            except Exception:
                pass
            self._set_status(self._state_label("playing"))
        elif mode == "up_next":
            self._play_pending_next()

    def _on_banner_secondary(self) -> None:
        mode = self._banner_mode
        self._banner_mode = ""
        self._countdown_timer.stop()
        if mode == "resume":
            self.seek_to(0.0)
            try:
                self.engine.play()
            except Exception:
                pass
            self._set_status(self._state_label("playing"))
        elif mode == "up_next":
            self._pending_next_path = ""
            self._pending_next_title = ""
            self._pending_next_index = None
            self._set_status("Auto-play cancelled", 2400)

    def _on_banner_dismissed(self) -> None:
        mode = self._banner_mode
        self._banner_mode = ""
        self._countdown_timer.stop()
        if mode == "up_next":
            self._pending_next_path = ""
            self._pending_next_title = ""
            self._pending_next_index = None
            self._set_status("Auto-play cancelled", 2400)
        elif mode == "resume":
            self._set_status("Paused at saved position", 2400)

    # ----------------------------------------------------------------- session
    def _finish_session(self, completed: bool = False) -> None:
        session = self._session
        if session is None:
            return
        position = self.engine.position
        if completed:
            position = max(position, self.engine.duration or session.duration)
        duration = self.engine.duration or session.duration
        try:
            self.history.finish(
                session, position, duration, completed=completed
            )
        except Exception:
            log.debug("Could not finish playback session", exc_info=True)
        self._session = None

    # ------------------------------------------------------------------- chrome
    def _on_activity(self) -> None:
        self._show_chrome()

    def _show_chrome(self) -> None:
        self._chrome_visible = True
        self.chrome.show()
        if not self._fullscreen:
            self.topbar.show()
        self._arm_hide_timer()

    def _hide_chrome(self) -> None:
        if not self._current:
            return
        self._chrome_visible = False
        self.topbar.hide()
        self.chrome.hide()

    def _arm_hide_timer(self) -> None:
        if not self._current:
            self._hide_timer.stop()
            return
        if (
            self.engine.paused
            or self.drawer.is_open()
            or self.banner.isVisible()
            or self._drag_active
        ):
            self._hide_timer.stop()
            return
        self._hide_timer.start(max(400, self._auto_hide_ms))

    def _maybe_hide_chrome(self) -> None:
        if not self._current or not self._chrome_visible:
            return
        if self.engine.paused or self.drawer.is_open():
            return
        if self.banner.isVisible() or self._drag_active:
            return
        if self.engine.state not in {"playing", "loading"}:
            return
        if QApplication.activePopupWidget() or QApplication.activeModalWidget():
            return
        self._hide_chrome()

    def _toggle_drawer(self) -> None:
        will_open = not self.drawer.is_open()
        self.drawer.toggle()
        self.topbar.set_drawer_open(will_open)
        if will_open:
            self._show_chrome()
        else:
            self._arm_hide_timer()

    def _on_drawer_closed(self) -> None:
        self.topbar.set_drawer_open(False)
        self._arm_hide_timer()

    def _sync_playback_options(self) -> None:
        self._auto_hide_ms = int(self.config.get("playback.auto_hide_ms", 1500))
        self._set_loop_mode(
            str(self.config.get("playback.default_loop", "off")), persist=False
        )
        self._shuffle = bool(self.config.get("playback.default_shuffle", False))
        self.chrome.set_shuffle(self._shuffle)
        self._apply_subtitle_config()
        self._arm_hide_timer()

    def _on_subtitles_reloaded(self) -> None:
        self._subtitle_add_pending = bool(
            self.subtitles.active_path
        ) and self.engine.info.is_mpv
        self._apply_subtitle_config()
        self.drawer.refresh_tracks()
        self._set_status("Subtitles updated", 2000)

    # --------------------------------------------------------------- shortcuts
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
            shortcut.setContext(
                Qt.ShortcutContext.WidgetWithChildrenShortcut
            )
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
            self.placeholder.set_accent(
                str(self.config.get("theme.accent", "#00D6A3"))
            )
        if key in {"*", "playback.default_loop"}:
            self._set_loop_mode(
                str(self.config.get("playback.default_loop", "off")),
                persist=False,
            )
        if key in {"*", "playback.default_shuffle"}:
            self._shuffle = bool(
                self.config.get("playback.default_shuffle", False)
            )
            self.chrome.set_shuffle(self._shuffle)
        if key in {"*", "playback.volume"}:
            self._volume = max(
                0, min(130, int(self.config.get("playback.volume", 80)))
            )
            self.chrome.set_volume(self._volume, self._muted)
        if key in {"*", "playback.muted"}:
            self._muted = bool(self.config.get("playback.muted", False))
            self.chrome.set_volume(self._volume, self._muted)
        if key in {"*", "playback.default_speed"}:
            self._speed = max(
                0.25,
                min(3.0, float(self.config.get("playback.default_speed", 1.0))),
            )
            self.chrome.set_speed(self._speed)
        if key == "*" or key.startswith(
            ("playback.", "video.", "audio_eq.", "subtitles.")
        ):
            self._auto_hide_ms = int(
                self.config.get("playback.auto_hide_ms", 1500)
            )
            self._apply_engine_settings()
        self._arm_hide_timer()

    # ------------------------------------------------------------------ actions
    def _handle_back(self) -> None:
        if self._fullscreen:
            self.set_fullscreen(False)
            return
        if self._current:
            self._finish_session(completed=False)
            try:
                if not self.engine.paused:
                    self.engine.pause()
            except Exception:
                pass
        self.back_requested.emit()

    def set_fullscreen(self, fullscreen: bool) -> None:
        fullscreen = bool(fullscreen)
        self._fullscreen = fullscreen
        self.topbar.set_fullscreen(fullscreen)
        if fullscreen:
            self.topbar.hide()
        else:
            self.topbar.show()
        self.fullscreen_changed.emit(fullscreen)
        self._show_chrome()

    def toggle_fullscreen(self) -> None:
        self.set_fullscreen(not self._fullscreen)

    def _handle_escape(self) -> None:
        if self.drawer.is_open():
            self.drawer.close_panel()
            return
        if self.banner.isVisible():
            self.banner.hide()
            self._on_banner_dismissed()
            return
        if self._fullscreen:
            self.set_fullscreen(False)
            return
        self._handle_back()

    # ----------------------------------------------------------------- gestures
    def _on_surface_clicked(self) -> None:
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
        self.toggle_pause()

    def _on_wheel_step(self, direction: int) -> None:
        if bool(self.config.get("gestures.wheel_volume", True)):
            self._change_volume(5 if direction > 0 else -5)

    def _on_wheel_seek(self, direction: int) -> None:
        if bool(self.config.get("gestures.shift_wheel_seek", True)):
            self.seek_relative(
                self._seek_large() if direction > 0 else -self._seek_large()
            )

    def _on_seek_drag_started(self) -> None:
        self._drag_active = True
        self._drag_base = self.engine.position
        self._hide_timer.stop()
        self._show_chrome()

    def _on_seek_dragged(self, delta: float) -> None:
        duration = self.engine.duration
        target = max(0.0, self._drag_base + float(delta))
        if duration > 0:
            target = min(target, duration)
        self.chrome.preview_position(target)
        self.chrome.seek.set_position(target)
        self._set_status(f"Seek to {format_duration(target)}")

    def _on_seek_committed(self, delta: float) -> None:
        target = max(0.0, self._drag_base + float(delta))
        self._drag_active = False
        self.seek_to(target)
        self._restore_status()
        self._arm_hide_timer()

    # ------------------------------------------------------------- drag & drop
    @staticmethod
    def _first_media_in_folder(folder: str) -> str:
        candidates: list[str] = []
        try:
            with os.scandir(folder) as iterator:
                for entry in iterator:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if kind_for_path(entry.path) in {"video", "audio"}:
                        candidates.append(entry.path)
        except OSError:
            return ""
        if not candidates:
            return ""
        candidates.sort(key=lambda value: natural_key(Path(value).name))
        return candidates[0]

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
                log.debug("Dropped media import failed", exc_info=True)
        media_files: list[str] = []
        for path in paths:
            if os.path.isdir(path):
                first = self._first_media_in_folder(path)
                if first:
                    media_files.append(first)
            elif supported_extension(path) and kind_for_path(path) in {
                "video",
                "audio",
            }:
                media_files.append(path)
        if not media_files:
            Toast.show_message(
                self,
                "Nothing playable was dropped. Lumora opened the import queue "
                "for the other files.",
                "info",
                4200,
            )
            event.acceptProposedAction()
            return
        self.open_media(
            media_files[0],
            autoplay=True,
            queue=media_files if len(media_files) > 1 else None,
            queue_index=0,
        )
        event.acceptProposedAction()

    # --------------------------------------------------------------- Qt events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._show_chrome()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._hide_timer.stop()
        if self._session is not None:
            duration = self.engine.duration or self._session.duration
            self.history.update(
                self._session, self.engine.position, duration, force=True
            )
        super().hideEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._on_activity()
        super().mouseMoveEvent(event)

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

    # ---------------------------------------------------------------- shutdown
    def _write_config(self, dotted: str, value: Any) -> None:
        try:
            if self.config.get(dotted) != value:
                self.config.set(dotted, value)
        except Exception:
            log.debug("Could not persist %s", dotted, exc_info=True)

    def _state_label(self, state: str) -> str:
        return {
            "idle": "Ready",
            "loading": "Opening…",
            "playing": "Playing",
            "paused": "Paused",
            "ended": "Finished",
            "error": "Error",
        }.get(str(state), "Ready")

    def _set_status(self, text: str, transient_ms: int = 0) -> None:
        self.chrome.set_status(str(text))
        self._status_timer.stop()
        if transient_ms > 0:
            self._status_timer.start(int(transient_ms))

    def _restore_status(self) -> None:
        self.chrome.set_status(self._state_label(self.engine.state))

    def shutdown(self) -> None:
        self._finish_session(completed=False)
        self._countdown_timer.stop()
        self._hide_timer.stop()
        self._status_timer.stop()
        try:
            if bool(self.config.get("playback.remember_volume", True)):
                self._write_config("playback.volume", self._volume)
                self._write_config("playback.muted", self._muted)
        except Exception:
            pass
        try:
            self.config.changed.disconnect(self._on_config_changed)
        except (RuntimeError, TypeError):
            pass
        self._disconnect_engine()
        try:
            self.engine.shutdown()
        except Exception:
            log.debug("Engine shutdown failed", exc_info=True)
        self.subtitles.clear()
        self._shortcuts.clear()



