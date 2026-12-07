"""Frameless always-on-top mini player.

The mini player owns its own playback engine so the main player can hand off
state cleanly and stop its engine. It supports both video (painted surface)
and audio (album artwork) with a compact transport bar.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizeGrip,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.utils import clean_title, format_duration, kind_for_path
from player.artwork import AlbumArtwork
from player.engine import PlaybackEngine, create_engine, qt_available
from player.surface import VideoSurface
from ui.widgets import ElidedLabel, IconButton, SeekSlider, Toast

log = logging.getLogger(__name__)


class _MiniTopBar(QFrame):
    restore_requested = Signal()
    close_requested = Signal()
    pin_toggled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MiniTopBar")
        self._drag_pos: QPoint | None = None
        self.setFixedHeight(40)
        self.setStyleSheet(
            "QFrame#MiniTopBar{background:#050505;border-bottom:1px solid #141414;}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(6)

        self.badge = QLabel("MINI", self)
        self.badge.setStyleSheet(
            "color:#00D6A3;font-size:9px;font-weight:700;letter-spacing:1px;"
            "background:#0D1A17;border:1px solid #16312B;border-radius:8px;padding:2px 6px;"
        )
        layout.addWidget(self.badge)

        self.title = ElidedLabel("Lumora", self)
        self.title.setStyleSheet("color:#EAEAEA;font-size:12px;font-weight:600;")
        layout.addWidget(self.title, 1)

        self.pin = IconButton(
            "pin",
            "Always on top",
            size=28,
            icon_size=14,
            color="#8E8E8E",
            object_name="PlayerIcon",
            parent=self,
        )
        self.pin.setCheckable(True)
        self.pin.clicked.connect(self.pin_toggled.emit)
        layout.addWidget(self.pin)

        self.restore = IconButton(
            "maximize-2",
            "Restore player",
            size=28,
            icon_size=14,
            color="#A8A8A8",
            object_name="PlayerIcon",
            parent=self,
        )
        self.restore.clicked.connect(self.restore_requested.emit)
        layout.addWidget(self.restore)

        self.close = IconButton(
            "x",
            "Close mini player",
            size=28,
            icon_size=14,
            color="#A8A8A8",
            object_name="PlayerIcon",
            parent=self,
        )
        self.close.clicked.connect(self.close_requested.emit)
        layout.addWidget(self.close)

    def set_title(self, text: str) -> None:
        self.title.setText(text or "Lumora")

    def set_pinned(self, pinned: bool) -> None:
        self.pin.blockSignals(True)
        self.pin.setChecked(bool(pinned))
        self.pin.blockSignals(False)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if getattr(self, "_drag_pos", None) is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and getattr(self, "_drag_pos", None) is not None:
            self._drag_pos = None
            player = self.window()
            if hasattr(player, "_save_geometry"):
                player._save_geometry()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _MiniTransport(QFrame):
    play_toggled = Signal()
    seek_preview = Signal(float)
    seek_committed = Signal(float)
    volume_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MiniTransport")
        self.setStyleSheet(
            "QFrame#MiniTransport{background:#050505;border-top:1px solid #141414;}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 8)
        root.setSpacing(4)

        self.seek = SeekSlider(self)
        self.seek.seek_preview.connect(self.seek_preview)
        self.seek.seek_committed.connect(self.seek_committed)
        root.addWidget(self.seek)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.time_label = QLabel("0:00 / 0:00", self)
        self.time_label.setStyleSheet("color:#7A7A7A;font-size:10px;")
        self.time_label.setFixedWidth(96)
        row.addWidget(self.time_label)

        row.addStretch(1)
        self.play = IconButton(
            "play",
            "Play/Pause",
            size=32,
            icon_size=16,
            color="#DCDCDC",
            object_name="PlayerIcon",
            parent=self,
        )
        self.play.clicked.connect(self.play_toggled.emit)
        row.addWidget(self.play)
        row.addStretch(1)

        self.volume_label = QLabel("VOL", self)
        self.volume_label.setStyleSheet("color:#666666;font-size:9px;font-weight:700;")
        row.addWidget(self.volume_label)

        self.volume = QSlider(Qt.Orientation.Horizontal, self)
        self.volume.setRange(0, 130)
        self.volume.setValue(80)
        self.volume.setFixedWidth(84)
        self.volume.setCursor(Qt.CursorShape.PointingHandCursor)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.setStyleSheet(
            "QSlider::groove:horizontal{height:3px;background:#242424;border-radius:1px;}"
            "QSlider::sub-page:horizontal{background:#00D6A3;border-radius:1px;}"
            "QSlider::add-page:horizontal{background:#242424;border-radius:1px;}"
            "QSlider::handle:horizontal{width:9px;height:9px;margin:-3px 0;"
            "border-radius:4px;background:#F2F2F2;}"
            "QSlider::handle:horizontal:hover{background:#00D6A3;}"
        )
        self.volume.valueChanged.connect(self.volume_changed.emit)
        row.addWidget(self.volume)
        root.addLayout(row)

    def set_paused(self, paused: bool) -> None:
        self.play.set_icon_name("play" if paused else "pause")

    def set_times(self, position: float, duration: float) -> None:
        self.time_label.setText(f"{format_duration(position)} / {format_duration(duration)}")
        self.seek.set_duration(duration)
        self.seek.set_position(position)

    def preview_time(self, position: float) -> None:
        duration = self.seek.duration()
        self.time_label.setText(f"{format_duration(position)} / {format_duration(duration)}")

    def set_volume(self, value: int) -> None:
        self.volume.blockSignals(True)
        self.volume.setValue(max(0, min(130, int(value))))
        self.volume.blockSignals(False)


class MiniPlayer(QWidget):
    restore_requested = Signal(dict)
    closed = Signal()

    def __init__(self, config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.setObjectName("MiniPlayer")
        self.setWindowTitle("Lumora Mini Player")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumSize(320, 200)
        self.resize(
            int(config.get("mini_player.width", 440) or 440),
            int(config.get("mini_player.height", 280) or 280),
        )
        self._apply_window_flags(bool(config.get("mini_player.always_on_top", True)))
        self.setStyleSheet(
            "QWidget#MiniPlayer{background:#000000;border:1px solid #1A1A1A;}"
            "QLabel{color:#D8D8D8;}"
        )

        self.engine: PlaybackEngine = create_engine(config, parent=self)
        self._engine_links: list[tuple[Any, Any]] = []
        self._current: dict[str, Any] | None = None
        self._drag_pos: QPoint | None = None
        self._dragging_seek = False
        self._attached = False
        self._pending_restore: dict[str, Any] | None = None

        self._build_ui()
        self._wire()
        self._connect_engine(self.engine)
        self._restore_geometry()
        QTimer.singleShot(0, self._ensure_attached)

    def _apply_window_flags(self, on_top: bool) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = _MiniTopBar(self)
        root.addWidget(self.topbar)

        self.stage = QFrame(self)
        self.stage.setObjectName("MiniStage")
        self.stage.setStyleSheet("QFrame#MiniStage{background:#000000;}")
        stage_layout = QVBoxLayout(self.stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)

        self.surface = VideoSurface(self.stage)
        self.art = AlbumArtwork(self.stage, compact=True, accent=str(self.config.get("theme.accent", "#00D6A3")))
        self.art.setVisible(False)
        stage_layout.addWidget(self.surface, 1)
        stage_layout.addWidget(self.art, 1)
        root.addWidget(self.stage, 1)

        self.transport = _MiniTransport(self)
        root.addWidget(self.transport)

        self.grip = QSizeGrip(self)
        self.grip.setStyleSheet("background:transparent;")
        self.grip.setFixedSize(14, 14)

        self._shortcut_close = QShortcut(QKeySequence("Escape"), self)
        self._shortcut_close.activated.connect(self.close)
        self._shortcut_space = QShortcut(QKeySequence("Space"), self)
        self._shortcut_space.activated.connect(self.toggle_pause)

    def _wire(self) -> None:
        self.topbar.restore_requested.connect(self._emit_restore)
        self.topbar.close_requested.connect(self.close)
        self.topbar.pin_toggled.connect(self._set_pinned)
        self.transport.play_toggled.connect(self.toggle_pause)
        self.transport.seek_preview.connect(self._on_seek_preview)
        self.transport.seek_committed.connect(self._on_seek_committed)
        self.transport.volume_changed.connect(self._set_volume)
        self.surface.clicked.connect(self.toggle_pause)
        self.surface.double_clicked.connect(self._emit_restore)

    def _connect_engine(self, engine: PlaybackEngine) -> None:
        links = [
            (engine.position_changed, self._on_position),
            (engine.duration_changed, self._on_duration),
            (engine.paused_changed, self._on_paused),
            (engine.state_changed, self._on_state),
            (engine.media_loaded, self._on_loaded),
            (engine.error, self._on_error),
            (engine.engine_failed, self._on_engine_failed),
        ]
        for signal, slot in links:
            try:
                signal.connect(slot)
                self._engine_links.append((signal, slot))
            except Exception:
                pass

    def _disconnect_engine(self) -> None:
        for signal, slot in self._engine_links:
            try:
                signal.disconnect(slot)
            except Exception:
                pass
        self._engine_links.clear()

    def _ensure_attached(self) -> None:
        if self._attached or self.engine.info.name == "unavailable":
            return
        self._attached = True
        try:
            self.engine.attach(self.surface)
        except Exception:
            log.exception("Mini player engine attach failed")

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
        self._connect_engine(engine)
        if not engine.info.is_mpv and engine.info.name != "unavailable":
            try:
                engine.attach(self.surface)
                self._attached = True
            except Exception:
                log.exception("Mini player fallback attach failed")
        elif engine.info.name != "unavailable":
            QTimer.singleShot(0, self._ensure_attached)

    # ------------------------------------------------------------------ public
    def start(self, state: dict[str, Any] | None) -> None:
        if not state:
            return
        self._pending_restore = dict(state)
        self.show()
        self.raise_()
        self.activateWindow()
        self._restore_geometry()
        self._apply_pinned(bool(self.config.get("mini_player.always_on_top", True)), persist=False)
        self._ensure_attached()
        self._load_state(state)

    def export_state(self) -> dict[str, Any] | None:
        if not self._current:
            return None
        media = dict(self._current)
        return {
            "media": media,
            "path": str(media.get("path") or ""),
            "position": float(self.engine.position or 0.0),
            "duration": float(self.engine.duration or media.get("duration") or 0.0),
            "paused": bool(self.engine.paused),
            "volume": int(getattr(self, "_volume", self.config.get("playback.volume", 80))),
            "muted": bool(getattr(self, "_muted", self.config.get("playback.muted", False))),
            "speed": float(getattr(self, "_speed", self.config.get("playback.default_speed", 1.0))),
            "loop": str(getattr(self, "_loop", self.config.get("playback.default_loop", "off"))),
            "shuffle": bool(getattr(self, "_shuffle", self.config.get("playback.default_shuffle", False))),
            "queue": list(self._pending_restore.get("queue") or []) if self._pending_restore else [],
            "queue_index": int(self._pending_restore.get("queue_index", -1)) if self._pending_restore else -1,
            "kind": str(media.get("kind") or kind_for_path(str(media.get("path") or "")) or "video"),
        }

    def stop_playback(self) -> None:
        try:
            self.engine.stop()
        except Exception:
            pass
        self._current = None
        self.surface.clear_frame()
        self.art.clear()
        self.art.setVisible(False)
        self.surface.setVisible(True)
        self.topbar.set_title("Lumora")
        self.transport.set_times(0.0, 0.0)
        self.transport.set_paused(True)

    # ----------------------------------------------------------------- state
    def _load_state(self, state: dict[str, Any]) -> None:
        media = state.get("media") or {}
        path = str(state.get("path") or media.get("path") or "")
        if not path:
            return
        resolved = dict(media) if isinstance(media, dict) else {"path": path}
        resolved.setdefault("path", path)
        resolved.setdefault("name", Path(path).name)
        resolved.setdefault("title", clean_title(Path(path).name) or Path(path).stem)
        resolved.setdefault("kind", state.get("kind") or kind_for_path(path) or "video")
        self._current = resolved
        self._pending_restore = dict(state)

        self._volume = max(0, min(130, int(state.get("volume", self.config.get("playback.volume", 80)))))
        self._muted = bool(state.get("muted", False))
        self._speed = max(0.25, min(3.0, float(state.get("speed", 1.0))))
        self._loop = str(state.get("loop", "off") or "off")
        self._shuffle = bool(state.get("shuffle", False))

        title = str(resolved.get("title") or resolved.get("name") or "Lumora")
        artist = str(resolved.get("artist") or "").strip()
        self.topbar.set_title(f"{title} — {artist}" if artist else title)
        kind = str(resolved.get("kind") or "video")
        is_audio = kind == "audio"
        self.surface.setVisible(not is_audio)
        self.art.setVisible(is_audio)
        if is_audio:
            self.art.set_media(resolved)
        else:
            self.art.clear()

        try:
            self.engine.load(
                path,
                start=float(state.get("position") or 0.0),
                pause=bool(state.get("paused", False)),
            )
            self.engine.set_volume(self._volume)
            self.engine.set_muted(self._muted)
            self.engine.set_speed(self._speed)
            self.engine.set_loop_mode(self._loop)
        except Exception:
            log.exception("Mini player load failed")
            Toast.show_message(self, "Mini player could not open this media.", "alert-circle")

    def _emit_restore(self) -> None:
        state = self.export_state()
        if not state:
            self.close()
            return
        self._save_geometry()
        try:
            self.engine.pause()
        except Exception:
            pass
        self.hide()
        self.restore_requested.emit(state)

    # ---------------------------------------------------------------- controls
    def toggle_pause(self) -> None:
        if not self._current:
            return
        try:
            self.engine.toggle_pause()
        except Exception:
            pass

    def _set_volume(self, value: int) -> None:
        self._volume = max(0, min(130, int(value)))
        try:
            self.engine.set_volume(self._volume)
        except Exception:
            pass
        self.transport.set_volume(self._volume)

    def _on_seek_preview(self, value: float) -> None:
        self._dragging_seek = True
        self.transport.preview_time(value)

    def _on_seek_committed(self, value: float) -> None:
        self._dragging_seek = False
        try:
            self.engine.seek(float(value))
        except Exception:
            pass

    # ---------------------------------------------------------------- engine
    def _on_position(self, value: float) -> None:
        if self._dragging_seek:
            return
        self.transport.set_times(float(value), float(self.engine.duration or 0.0))

    def _on_duration(self, value: float) -> None:
        self.transport.set_times(float(self.engine.position or 0.0), float(value))

    def _on_paused(self, paused: bool) -> None:
        self.transport.set_paused(bool(paused))
        if self._current and str(self._current.get("kind")) == "audio":
            self.art.set_playing(not paused)

    def _on_state(self, state: str) -> None:
        if state == "ended":
            self.transport.set_paused(True)
            self.art.set_playing(False)

    def _on_loaded(self, _payload: object = None) -> None:
        if self._current:
            self.transport.set_volume(getattr(self, "_volume", 80))
            self.transport.set_paused(bool(self.engine.paused))
            if str(self._current.get("kind")) == "audio":
                self.art.set_playing(not self.engine.paused)

    def _on_error(self, message: str) -> None:
        Toast.show_message(self, message or "Playback error.", "alert-circle", 4000)

    def _on_engine_failed(self, message: str) -> None:
        if not (self.engine.info.is_mpv and qt_available()):
            Toast.show_message(self, message or "Mini player unavailable.", "alert-circle", 5000)
            return
        state = self.export_state() or self._pending_restore
        try:
            fallback = create_engine(self.config, force="qt", parent=self)
            if fallback.info.name == "unavailable":
                return
            self._replace_engine(fallback)
            if state:
                self._load_state(state)
        except Exception:
            log.exception("Mini player fallback failed")

    # --------------------------------------------------------------- window
    def _set_pinned(self) -> None:
        self._apply_pinned(self.topbar.pin.isChecked(), persist=True)

    def _apply_pinned(self, pinned: bool, persist: bool = True) -> None:
        pinned = bool(pinned)
        self.topbar.set_pinned(pinned)
        was_visible = self.isVisible()
        geo = self.geometry()
        self._apply_window_flags(pinned)
        if was_visible:
            self.setGeometry(geo)
            self.show()
        if persist:
            self._write_config("mini_player.always_on_top", pinned)

    def _restore_geometry(self) -> None:
        width = int(self.config.get("mini_player.width", 440) or 440)
        height = int(self.config.get("mini_player.height", 280) or 280)
        x = self.config.get("mini_player.x", None)
        y = self.config.get("mini_player.y", None)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen else QRect(0, 0, 1366, 768)
        width = max(320, min(width, available.width()))
        height = max(200, min(height, available.height()))
        if isinstance(x, int) and isinstance(y, int):
            x = max(available.left(), min(int(x), available.right() - width))
            y = max(available.top(), min(int(y), available.bottom() - height))
            self.setGeometry(x, y, width, height)
        else:
            self.resize(width, height)

    def _save_geometry(self) -> None:
        geo = self.geometry()
        self._write_config("mini_player.width", int(geo.width()))
        self._write_config("mini_player.height", int(geo.height()))
        self._write_config("mini_player.x", int(geo.x()))
        self._write_config("mini_player.y", int(geo.y()))

    def _write_config(self, key: str, value: Any) -> None:
        try:
            self.config.set(key, value, save=True)
        except Exception:
            log.debug("Mini player config write failed: %s", key, exc_info=True)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        margin = 6
        self.grip.move(self.width() - self.grip.width() - margin, self.height() - self.grip.height() - margin)
        self.grip.raise_()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if child is self.topbar or child is self.topbar.title or child is self.topbar.badge:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self._drag_pos = None
            self._save_geometry()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def shutdown(self) -> None:
        self._save_geometry()
        try:
            self.engine.shutdown()
        except Exception:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_geometry()
        try:
            self.engine.stop()
        except Exception:
            pass
        self.closed.emit()
        super().closeEvent(event)
