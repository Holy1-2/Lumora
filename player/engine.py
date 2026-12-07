"""Playback engines.

Lumora prefers libmpv (via python-mpv) for colour accuracy, audio filters and
frame-accurate seeking.  When libmpv is not present the app falls back to Qt
Multimedia so playback still works out of the box.  A final "unavailable"
engine keeps the interface honest with setup guidance instead of pretending.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from app.constants import DEFAULT_SHORTCUTS, VIDEO_EFFECTS
from app.paths import BUNDLE_ROOT, MPV_DIR, SHADERS_DIR

log = logging.getLogger(__name__)

MPV_DLL_NAMES = ("mpv-2.dll", "libmpv-2.dll", "mpv-1.dll")


# ---------------------------------------------------------------------------
# libmpv discovery


def _candidate_mpv_dirs() -> list[Path]:
    dirs: list[Path] = [MPV_DIR, BUNDLE_ROOT / "vendor" / "mpv"]
    env = os.environ.get("LUMORA_MPV_DIR", "")
    if env:
        dirs.append(Path(env).expanduser())
    for binary in (shutil.which("mpv"), shutil.which("mpv.exe")):
        if binary:
            dirs.append(Path(binary).resolve().parent)
    local = os.environ.get("LOCALAPPDATA")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    if local:
        dirs.extend(
            [
                Path(local) / "Programs" / "mpv",
                Path(local) / "mpv",
                Path(local) / "Microsoft" / "WinGet" / "Packages",
            ]
        )
    dirs.extend(
        [
            Path(program_files) / "mpv",
            Path(r"C:\mpv"),
            Path.home() / "scoop" / "apps" / "mpv" / "current",
        ]
    )
    return dirs


def find_mpv_dll() -> Path | None:
    """Locate a libmpv DLL without importing ``mpv``."""
    for folder in _candidate_mpv_dirs():
        if not folder or not folder.exists():
            continue
        if folder.name == "Packages":
            for child in folder.glob("mpv*/mpv*/**"):
                for dll in MPV_DLL_NAMES:
                    candidate = child / dll
                    if candidate.exists():
                        return candidate
            for dll in MPV_DLL_NAMES:
                matches = list(folder.glob(f"mpv*/**/{dll}"))
                if matches:
                    return matches[0]
            continue
        for dll in MPV_DLL_NAMES:
            candidate = folder / dll
            if candidate.exists():
                return candidate
    return None


def prepare_mpv_environment() -> Path | None:
    """Prepend the libmpv folder to PATH / DLL search paths.

    Python on Windows searches ``PATH`` for extension DLLs, and freedesktop
    builds of libmpv also look for neighbouring ffmpeg DLLs.  The directory
    must therefore be added *before* ``import mpv``.
    """
    dll = find_mpv_dll()
    if dll is None:
        return None
    folder = dll.parent
    paths = os.environ.get("PATH", "").split(os.pathsep)
    if str(folder) not in paths:
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(str(folder))
        except OSError:
            pass
    return dll


def mpv_available() -> bool:
    return prepare_mpv_environment() is not None


@dataclass(frozen=True)
class TrackInfo:
    id: Any
    kind: str  # "audio" | "subtitle" | "video"
    title: str = ""
    language: str = ""
    codec: str = ""
    external: bool = False
    selected: bool = False

    def label(self) -> str:
        name = self.title or self.language or self.codec or f"{self.kind.title()} {self.id}"
        if self.language and self.language.lower() not in name.lower():
            name = f"{name} · {self.language}"
        if self.external:
            name += " (external)"
        return name


@dataclass
class EngineInfo:
    name: str
    display_name: str
    supports_video: bool = True
    supports_eq: bool = False
    supports_shaders: bool = False
    supports_subtitles: bool = True
    supports_tracks: bool = False
    detail: str = ""

    @property
    def is_mpv(self) -> bool:
        return self.name == "mpv"


_MPV_KEY_NAMES = {
    "escape": "ESC",
    "esc": "ESC",
    "return": "ENTER",
    "enter": "ENTER",
    "space": "SPACE",
    "tab": "TAB",
    "backspace": "BS",
    "delete": "DELETE",
    "del": "DELETE",
    "insert": "INS",
    "pageup": "PGUP",
    "pagedown": "PGDWN",
    "home": "HOME",
    "end": "END",
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "print": "PRINT",
    "plus": "PLUS",
    "minus": "MINUS",
}
_MPV_MODIFIERS = {"ctrl": "CTRL", "control": "CTRL", "shift": "SHIFT", "alt": "ALT", "meta": "META"}


def shortcut_to_mpv_key(sequence: str) -> str:
    """Translate a Qt key sequence such as ``Ctrl+Shift+P`` to mpv syntax."""
    if not sequence or not sequence.strip():
        return ""
    parts = [part.strip() for part in sequence.split("+") if part.strip()]
    if not parts:
        return ""
    modifiers: list[str] = []
    for part in parts[:-1]:
        modifier = _MPV_MODIFIERS.get(part.lower())
        if modifier and modifier not in modifiers:
            modifiers.append(modifier)
    base = parts[-1]
    low = base.lower()
    if low in _MPV_KEY_NAMES:
        key = _MPV_KEY_NAMES[low]
    elif len(base) == 1:
        key = base.upper()
    else:
        key = base.upper()
    return "+".join(modifiers + [key])


def shader_path(effect: str) -> str:
    mapping = {
        "Sharpen": "sharpen.glsl",
        "Cinema": "cinema.glsl",
        "Monochrome": "monochrome.glsl",
    }
    name = mapping.get(effect)
    if not name:
        return ""
    path = SHADERS_DIR / name
    return str(path) if path.exists() else ""


# ---------------------------------------------------------------------------
# Base engine


class PlaybackEngine(QObject):
    position_changed = Signal(float)
    duration_changed = Signal(float)
    paused_changed = Signal(bool)
    volume_changed = Signal(int)
    muted_changed = Signal(bool)
    speed_changed = Signal(float)
    state_changed = Signal(str)  # idle | loading | playing | paused | ended | error
    media_loaded = Signal()
    playback_ended = Signal()
    error = Signal(str)
    tracks_changed = Signal()
    audio_devices_changed = Signal()
    buffering_changed = Signal(bool)
    video_size_changed = Signal(int, int)
    screenshot_saved = Signal(str)
    engine_failed = Signal(str)
    seekable_changed = Signal(bool)
    video_sink_changed = Signal()
    input_gesture = Signal(str)

    info = EngineInfo("unavailable", "Unavailable")
    seek_step = 10.0

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._volume = 80
        self._muted = False
        self._paused = True
        self._speed = 1.0
        self._duration = 0.0
        self._position = 0.0
        self._state = "idle"
        self._path = ""
        self._loop_mode = "off"

    # -- introspection ------------------------------------------------------
    @property
    def position(self) -> float:
        return self._position

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def state(self) -> str:
        return self._state

    @property
    def path(self) -> str:
        return self._path

    @property
    def seekable(self) -> bool:
        return self._duration > 0

    # -- lifecycle ----------------------------------------------------------
    def attach(self, widget: Any) -> None:
        raise NotImplementedError

    def load(self, path: str, start: float = 0.0, pause: bool = False) -> None:
        raise NotImplementedError

    def play(self) -> None:
        self.set_paused(False)

    def pause(self) -> None:
        self.set_paused(True)

    def toggle_pause(self) -> None:
        self.set_paused(not self._paused)

    def stop(self) -> None:
        raise NotImplementedError

    def shutdown(self) -> None:
        self.stop()

    # -- transport ----------------------------------------------------------
    def set_paused(self, paused: bool) -> None:
        raise NotImplementedError

    def seek(self, position: float) -> None:
        raise NotImplementedError

    def seek_relative(self, delta: float) -> None:
        target = max(0.0, min(self._position + delta, self._duration or (self._position + delta)))
        self.seek(target)

    def set_speed(self, speed: float) -> None:
        raise NotImplementedError

    def set_volume(self, volume: int) -> None:
        raise NotImplementedError

    def set_muted(self, muted: bool) -> None:
        raise NotImplementedError

    def frame_step(self, direction: int = 1) -> None:
        self.seek_relative((1 / 24.0) * direction)

    # -- tracks -------------------------------------------------------------
    def audio_tracks(self) -> list[TrackInfo]:
        return []

    def subtitle_tracks(self) -> list[TrackInfo]:
        return []

    def set_audio_track(self, track_id: Any) -> None:
        pass

    def set_subtitle_track(self, track_id: Any) -> None:
        pass

    def cycle_audio_track(self) -> None:
        pass

    def cycle_subtitle_track(self) -> None:
        pass

    # -- processing ---------------------------------------------------------
    def set_loop_mode(self, mode: str) -> None:
        self._loop_mode = mode

    def set_audio_filters(self, filter_string: str) -> None:
        pass

    def set_shader(self, effect: str) -> None:
        pass

    def set_aspect(self, aspect: str) -> None:
        pass

    def set_video_adjustments(self, values: dict[str, float]) -> None:
        pass

    def set_subtitle_style(self, values: dict[str, Any]) -> None:
        pass

    def set_subtitle_visibility(self, visible: bool) -> None:
        pass

    def set_subtitle_delay(self, delay: float) -> None:
        pass

    def add_subtitle_file(self, path: str) -> bool:
        return False

    def set_deband(self, enabled: bool) -> None:
        pass

    def set_hwdec(self, mode: str) -> None:
        pass

    def screenshot(self, destination: str) -> bool:
        return False

    def show_osd(self, text: str, duration_ms: int = 1600) -> None:
        pass

    def refresh_shortcuts(self) -> None:
        pass

    def audio_devices(self) -> list[tuple[str, str]]:
        return []

    def set_audio_device(self, device_id: str) -> None:
        pass

    # -- helpers ------------------------------------------------------------
    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.state_changed.emit(state)

    def _set_position(self, value: float) -> None:
        value = max(0.0, float(value or 0))
        if abs(value - self._position) >= 0.005:
            self._position = value
            self.position_changed.emit(value)

    def _set_duration(self, value: float) -> None:
        value = max(0.0, float(value or 0))
        if abs(value - self._duration) >= 0.001:
            self._duration = value
            self.duration_changed.emit(value)

    def _set_paused(self, value: bool) -> None:
        if value != self._paused:
            self._paused = value
            self.paused_changed.emit(value)
            if self._state not in {"idle", "loading", "ended", "error"}:
                self._set_state("paused" if value else "playing")


# ---------------------------------------------------------------------------
# MPV engine


class MpvEngine(PlaybackEngine):
    info = EngineInfo(
        "mpv",
        "libmpv",
        supports_video=True,
        supports_eq=True,
        supports_shaders=True,
        supports_subtitles=True,
        supports_tracks=True,
        detail="Hardware-accelerated decode, colour management, 10-band EQ and GLSL shaders.",
    )

    def __init__(self, config=None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._mpv = None
        self._widget = None
        self._path = ""
        self._pending: tuple[str, float, bool] | None = None
        self._pending_start = 0.0
        self._pending_pause = False
        self._audio_tracks: list[TrackInfo] = []
        self._subtitle_tracks: list[TrackInfo] = []
        self._seeking = False
        self._ended_emitted = False
        self._duration_retry = 0
        self._pixel_aspect = 1.0
        self._screenshot_pending: tuple[str, float] | None = None
        self._screenshot_timer = QTimer(self)
        self._screenshot_timer.setInterval(120)
        self._screenshot_timer.timeout.connect(self._poll_screenshot)

    # -- setup --------------------------------------------------------------
    def attach(self, widget: Any) -> None:
        if self._mpv is not None:
            return
        import mpv as mpv_module

        self._widget = widget
        wid = int(widget.winId())
        options = {
            "wid": wid,
            "config": False,
            "osc": False,
            "input_default_bindings": False,
            "input_vo_keyboard": False,
            "keep_open": True,
            "idle": True,
            "terminal": False,
            "osd_level": 1,
            "vo": "gpu",
            "hwdec": str((self._config.get("playback.hwdec", "auto-safe") if self._config else "auto-safe")),
            "audio_display": "no",
            "sub_auto": True,
            "sub_font": "Segoe UI",
            "cursor_autohide": "900",
            "really_quiet": True,
        }
        try:
            self._mpv = mpv_module.MPV(**options)
        except Exception as exc:  # noqa: BLE001 - missing DLL or unsupported option
            log.exception("libmpv initialization failed")
            self._mpv = None
            self.engine_failed.emit(f"libmpv could not start: {exc}")
            return
        self._install_observers()
        self._mpv.register_event_callback(self._on_mpv_event)
        self._register_input_bindings()
        if self._pending is not None:
            pending = self._pending
            self._pending = None
            self.load(*pending)
        self._apply_all_settings()

    def _install_observers(self) -> None:
        def pos(_name, value):
            if isinstance(value, (int, float)):
                self._set_position(float(value))

        def duration(_name, value):
            if isinstance(value, (int, float)) and value > 0:
                self._set_duration(float(value))

        def paused(_name, value):
            if isinstance(value, bool):
                self._set_paused(value)

        def volume(_name, value):
            if isinstance(value, (int, float)):
                self._volume = int(round(float(value)))
                self.volume_changed.emit(self._volume)

        def mute(_name, value):
            if isinstance(value, bool):
                self._muted = value
                self.muted_changed.emit(value)

        def speed(_name, value):
            if isinstance(value, (int, float)) and value > 0:
                self._speed = float(value)
                self.speed_changed.emit(self._speed)

        def seeking(_name, value):
            self._seeking = bool(value)
            self.buffering_changed.emit(bool(value))

        def cache(_name, value):
            self.buffering_changed.emit(bool(value))

        def video(_name, value):
            if isinstance(value, dict):
                width = int(value.get("w") or 0)
                height = int(value.get("h") or 0)
                if width and height:
                    self.video_size_changed.emit(width, height)
                pixel_aspect = value.get("aspect")
                if pixel_aspect:
                    try:
                        self._pixel_aspect = float(pixel_aspect)
                    except (TypeError, ValueError):
                        self._pixel_aspect = 1.0

        def media_title(_name, value):
            if isinstance(value, str) and value:
                self._path = self._path or value

        def sid(_name, value):
            self._sync_selected_tracks()

        def aid(_name, value):
            self._sync_selected_tracks()

        last_motion = [0.0]

        def mouse_pos(_name, value):
            now = time.monotonic()
            if now - last_motion[0] < 0.09:
                return
            last_motion[0] = now
            self.input_gesture.emit("activity")

        for name, handler in {
            "time-pos": pos,
            "duration": duration,
            "pause": paused,
            "volume": volume,
            "mute": mute,
            "speed": speed,
            "seeking": seeking,
            "paused-for-cache": cache,
            "video-params": video,
            "path": media_title,
            "sid": sid,
            "aid": aid,
            "mouse-pos": mouse_pos,
        }.items():
            try:
                self._mpv.observe_property(name, handler)
            except Exception:
                log.debug("Could not observe mpv property %s", name, exc_info=True)

    def _on_mpv_event(self, event) -> None:
        import mpv as mpv_module

        try:
            eid = int(getattr(event.event_id, "value", event.event_id))
        except Exception:
            return
        if eid == int(mpv_module.MpvEventID.FILE_LOADED):
            self._on_file_loaded()
        elif eid == int(mpv_module.MpvEventID.END_FILE):
            reason = getattr(getattr(event, "data", None), "reason", None)
            if reason in {0, None}:
                if not self._ended_emitted:
                    self._ended_emitted = True
                    self._set_state("ended")
                    self.playback_ended.emit()
            elif reason == 4:
                if not self._ended_emitted:
                    self._ended_emitted = True
                    self._set_state("error")
                    self.error.emit("This file could not be decoded.")
                    self.playback_ended.emit()
            elif reason == 2:
                self._set_state("idle")

    def _register_input_bindings(self) -> None:
        """Forward mouse/keyboard events from the native MPV surface.

        Qt never sees events once libmpv owns the video child window, so mpv's
        input system is used as a thin bridge back to the interface.  Bindings
        follow the user's configured shortcuts where possible.
        """
        if self._mpv is None:
            return
        shortcuts = dict(DEFAULT_SHORTCUTS)
        if self._config is not None:
            configured = self._config.get("shortcuts", {})
            if isinstance(configured, dict):
                shortcuts.update({k: v for k, v in configured.items() if isinstance(v, str)})
        bindings: dict[str, str] = {}
        for action in (
            "play_pause",
            "seek_forward",
            "seek_back",
            "frame_forward",
            "frame_back",
            "volume_up",
            "volume_down",
            "mute",
            "fullscreen",
            "settings_drawer",
            "next_media",
            "prev_media",
            "mini_player",
            "screenshot",
            "cycle_subtitles",
            "cycle_audio",
            "loop",
            "shuffle",
            "speed_up",
            "speed_down",
            "open_file",
            "favorite",
            "back",
            "escape",
            "command_palette",
        ):
            key = shortcut_to_mpv_key(str(shortcuts.get(action, "")))
            if key:
                bindings[key] = action
        # Mouse and wheel gestures are always available on the native surface.
        bindings.setdefault("MBTN_LEFT", "toggle")
        bindings.setdefault("MBTN_LEFT_DBL", "fullscreen")
        bindings.setdefault("MBTN_RIGHT", "context")
        wheel_volume = True
        shift_wheel_seek = True
        if self._config is not None:
            wheel_volume = bool(self._config.get("gestures.wheel_volume", True))
            shift_wheel_seek = bool(self._config.get("gestures.shift_wheel_seek", True))
        if wheel_volume:
            bindings.setdefault("WHEEL_UP", "wheel_up")
            bindings.setdefault("WHEEL_DOWN", "wheel_down")
        if shift_wheel_seek:
            bindings.setdefault("SHIFT+WHEEL_UP", "wheel_seek_forward")
            bindings.setdefault("SHIFT+WHEEL_DOWN", "wheel_seek_back")
        for key in getattr(self, "_bound_keys", []):
            try:
                self._mpv.unregister_key_binding(key)
            except Exception:
                pass
        self._bound_keys = list(bindings)
        for key, gesture in bindings.items():
            try:
                self._mpv.register_key_binding(
                    key, (lambda name=gesture: self.input_gesture.emit(name)), mode="force"
                )
            except Exception:
                log.debug("Unable to bind mpv key %s", key, exc_info=True)
        try:
            self._mpv.input_doubleclick_time = 240
        except Exception:
            pass

    def show_osd(self, text: str, duration_ms: int = 1600) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.command("show-text", text, int(duration_ms))
        except Exception:
            pass

    def refresh_shortcuts(self) -> None:
        if self._mpv is not None:
            self._register_input_bindings()

    def _on_file_loaded(self) -> None:
        self._ended_emitted = False
        self._duration_retry = 0
        self._set_state("loading")
        self._set_paused(self._pending_pause)
        if self._pending_start > 0:
            self._seek_mpv(self._pending_start)
        self._read_tracks()
        self.media_loaded.emit()
        self._set_state("paused" if self._pending_pause else "playing")
        self._pending_start = 0.0
        self._retry_duration()

    def _retry_duration(self) -> None:
        if self._mpv is None:
            return
        try:
            duration = self._mpv.duration
        except Exception:
            duration = None
        if isinstance(duration, (int, float)) and duration > 0:
            self._set_duration(float(duration))
        elif self._duration <= 0 and self._duration_retry < 20:
            self._duration_retry += 1
            QTimer.singleShot(250, self._retry_duration)

    def _apply_all_settings(self) -> None:
        if self._mpv is None:
            return
        self.set_volume(self._volume, emit=False)
        self.set_muted(self._muted)
        self.set_speed(self._speed)
        if self._config is not None:
            self.set_subtitle_style(
                {
                    "font_size": self._config.get("subtitles.font_size", 42),
                    "font_family": self._config.get("subtitles.font_family", "Segoe UI"),
                    "color": self._config.get("subtitles.color", "#F5F5F5"),
                    "border_color": self._config.get("subtitles.border_color", "#000000"),
                    "border_size": self._config.get("subtitles.border_size", 2.0),
                    "position": self._config.get("subtitles.position", 95),
                    "bold": self._config.get("subtitles.bold", False),
                }
            )
            self.set_aspect(str(self._config.get("video.aspect", "Default")))
            self.set_shader(str(self._config.get("video.effect", "None")))
            self.set_video_adjustments(
                {
                    "brightness": self._config.get("video.brightness", 0),
                    "contrast": self._config.get("video.contrast", 0),
                    "saturation": self._config.get("video.saturation", 0),
                    "gamma": self._config.get("video.gamma", 0),
                }
            )

    # -- playback -----------------------------------------------------------
    def load(self, path: str, start: float = 0.0, pause: bool = False) -> None:
        if self._mpv is None:
            self._pending = (path, start, pause)
            return
        self._path = path
        self._pending_start = max(0.0, float(start or 0))
        self._pending_pause = pause
        self._ended_emitted = False
        self._set_position(0.0)
        self._set_duration(0.0)
        self._set_state("loading")
        try:
            self._mpv.pause = True
            self._mpv.command("stop")
            self._mpv.command("loadfile", path, "replace")
            self._mpv.pause = True
        except Exception as exc:  # noqa: BLE001
            log.exception("mpv load failed")
            self._set_state("error")
            self.error.emit(f"Playback could not start: {exc}")

    def stop(self) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.command("stop")
        except Exception:
            pass
        self._set_state("idle")
        self._set_paused(True)
        self._set_position(0.0)
        self._set_duration(0.0)
        self._path = ""
        self._audio_tracks.clear()
        self._subtitle_tracks.clear()
        self.tracks_changed.emit()

    def shutdown(self) -> None:
        if self._mpv is not None:
            try:
                self._mpv.terminate()
            except Exception:
                pass
            self._mpv = None

    def set_paused(self, paused: bool) -> None:
        if self._mpv is None:
            self._paused = paused
            return
        try:
            self._mpv.pause = bool(paused)
        except Exception:
            pass
        self._set_paused(bool(paused))
        if not paused and self._state in {"idle", "ended"} and self._path:
            self.load(self._path, self._position, pause=False)

    def set_speed(self, speed: float) -> None:
        speed = max(0.25, min(3.0, float(speed)))
        self._speed = speed
        if self._mpv is not None:
            try:
                self._mpv.speed = speed
            except Exception:
                pass
        self.speed_changed.emit(speed)

    def set_volume(self, volume: int, emit: bool = True) -> None:
        volume = max(0, min(130, int(volume)))
        self._volume = volume
        if self._mpv is not None:
            try:
                self._mpv.volume = volume
            except Exception:
                pass
        if emit:
            self.volume_changed.emit(volume)

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._mpv is not None:
            try:
                self._mpv.mute = bool(muted)
            except Exception:
                pass
        self.muted_changed.emit(self._muted)

    def seek(self, position: float) -> None:
        self._seek_mpv(position)

    def _seek_mpv(self, position: float) -> None:
        if self._mpv is None:
            return
        position = max(0.0, float(position))
        if self._duration > 0:
            position = min(position, self._duration)
        self._set_position(position)
        try:
            self._mpv.command("seek", position, "absolute", "exact")
        except Exception:
            try:
                self._mpv.time_pos = position
            except Exception:
                pass

    def frame_step(self, direction: int = 1) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.command("frame-step" if direction > 0 else "frame-back-step")
        except Exception:
            self.seek_relative((1 / 24.0) * direction)

    # -- tracks -------------------------------------------------------------
    def _read_tracks(self) -> None:
        self._audio_tracks = []
        self._subtitle_tracks = []
        if self._mpv is None:
            return
        try:
            raw = self._mpv.track_list or []
        except Exception:
            raw = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            kind = str(entry.get("type") or "")
            if kind not in {"audio", "sub"}:
                continue
            info = TrackInfo(
                id=entry.get("id"),
                kind="audio" if kind == "audio" else "subtitle",
                title=str(entry.get("title") or ""),
                language=str(entry.get("lang") or ""),
                codec=str(entry.get("codec") or ""),
                external=bool(entry.get("external")),
            )
            if info.kind == "audio":
                self._audio_tracks.append(info)
            else:
                self._subtitle_tracks.append(info)
        self._sync_selected_tracks()
        self.tracks_changed.emit()

    def _sync_selected_tracks(self) -> None:
        if self._mpv is None:
            self.tracks_changed.emit()
            return
        try:
            aid = self._mpv.aid
        except Exception:
            aid = None
        try:
            sid = self._mpv.sid
        except Exception:
            sid = None
        self._audio_tracks = [
            TrackInfo(t.id, t.kind, t.title, t.language, t.codec, t.external, t.id == aid)
            for t in self._audio_tracks
        ]
        self._subtitle_tracks = [
            TrackInfo(t.id, t.kind, t.title, t.language, t.codec, t.external, t.id == sid)
            for t in self._subtitle_tracks
        ]
        self.tracks_changed.emit()

    def audio_tracks(self) -> list[TrackInfo]:
        return list(self._audio_tracks)

    def subtitle_tracks(self) -> list[TrackInfo]:
        return list(self._subtitle_tracks)

    def set_audio_track(self, track_id: Any) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.aid = track_id
        except Exception:
            pass
        self._sync_selected_tracks()

    def set_subtitle_track(self, track_id: Any) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.sid = track_id
        except Exception:
            pass
        self._sync_selected_tracks()

    def cycle_audio_track(self) -> None:
        if len(self._audio_tracks) < 2:
            return
        ids = [t.id for t in self._audio_tracks]
        current = next((i for i, t in enumerate(self._audio_tracks) if t.selected), -1)
        self.set_audio_track(ids[(current + 1) % len(ids)])

    def cycle_subtitle_track(self) -> None:
        ids = [t.id for t in self._subtitle_tracks] + ["no"]
        current = next((i for i, t in enumerate(self._subtitle_tracks) if t.selected), -1)
        self.set_subtitle_track(ids[(current + 1) % len(ids)])

    # -- processing ---------------------------------------------------------
    def set_loop_mode(self, mode: str) -> None:
        super().set_loop_mode(mode)
        if self._mpv is None:
            return
        try:
            self._mpv.loop_file = "inf" if mode == "one" else "no"
            self._mpv.loop_playlist = "no"
        except Exception:
            pass

    def set_audio_filters(self, filter_string: str) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.af = filter_string or ""
        except Exception:
            log.debug("Could not apply audio filter chain", exc_info=True)

    def set_shader(self, effect: str) -> None:
        if self._mpv is None:
            return
        if effect not in VIDEO_EFFECTS:
            effect = "None"
        try:
            self._mpv.command("change-list", "glsl-shaders", "clr", "")
            path = shader_path(effect)
            if path:
                self._mpv.command("change-list", "glsl-shaders", "append", path)
        except Exception:
            log.debug("Could not apply shader %s", effect, exc_info=True)

    def set_aspect(self, aspect: str) -> None:
        if self._mpv is None:
            return
        mapping = {
            "Default": "no",
            "16:9": "16:9",
            "4:3": "4:3",
            "21:9": "21:9",
            "1:1": "1:1",
            "9:16": "9:16",
            "2.39:1": "2.39:1",
        }
        value = mapping.get(aspect, "no")
        try:
            self._mpv.video_aspect_override = value
        except Exception:
            pass

    def set_video_adjustments(self, values: dict[str, float]) -> None:
        if self._mpv is None:
            return
        for key in ("brightness", "contrast", "saturation", "gamma"):
            if key not in values:
                continue
            try:
                self._mpv[key] = max(-100, min(100, float(values[key])))
            except Exception:
                pass

    def set_subtitle_style(self, values: dict[str, Any]) -> None:
        if self._mpv is None:
            return
        color = _hex_to_mpv_color(str(values.get("color") or "#F5F5F5"))
        border = _hex_to_mpv_color(str(values.get("border_color") or "#000000"))
        props = {
            "sub-font-size": int(values.get("font_size", 42)),
            "sub-font": str(values.get("font_family", "Segoe UI")),
            "sub-color": color,
            "sub-border-color": border,
            "sub-border-size": float(values.get("border_size", 2.0)),
            "sub-pos": int(values.get("position", 95)),
            "sub-bold": bool(values.get("bold", False)),
        }
        for key, value in props.items():
            try:
                self._mpv[key] = value
            except Exception:
                pass

    def set_subtitle_visibility(self, visible: bool) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.sub_visibility = bool(visible)
        except Exception:
            pass

    def set_subtitle_delay(self, delay: float) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.sub_delay = float(delay)
        except Exception:
            pass

    def add_subtitle_file(self, path: str) -> bool:
        if self._mpv is None:
            return False
        try:
            self._mpv.command("sub-add", path, "select")
            return True
        except Exception:
            log.debug("Could not add subtitle file %s", path, exc_info=True)
            return False

    def set_deband(self, enabled: bool) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.deband = bool(enabled)
        except Exception:
            pass

    def set_hwdec(self, mode: str) -> None:
        if self._mpv is None:
            return
        mapping = {
            "auto-safe": "auto-safe",
            "auto": "auto",
            "no": "no",
        }
        try:
            self._mpv.hwdec = mapping.get(mode, "auto-safe")
        except Exception:
            pass

    def screenshot(self, destination: str) -> bool:
        if self._mpv is None:
            return False
        try:
            self._mpv.screenshot_to_file(destination, includes="subtitles")
        except Exception as exc:  # noqa: BLE001
            log.debug("Screenshot failed: %s", exc)
            return False
        self._screenshot_pending = (destination, time.time())
        self._screenshot_timer.start()
        return True

    def _poll_screenshot(self) -> None:
        if not self._screenshot_pending:
            self._screenshot_timer.stop()
            return
        path, started = self._screenshot_pending
        if os.path.exists(path) and os.path.getsize(path) > 0:
            self._screenshot_pending = None
            self._screenshot_timer.stop()
            self.screenshot_saved.emit(path)
        elif time.time() - started > 4.0:
            self._screenshot_pending = None
            self._screenshot_timer.stop()
            self.error.emit("The screenshot could not be written.")

    # -- audio devices ------------------------------------------------------
    def audio_devices(self) -> list[tuple[str, str]]:
        if self._mpv is None:
            return []
        try:
            devices = self._mpv.audio_device_list or []
        except Exception:
            return []
        result = [("auto", "Automatic")]
        for item in devices:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            description = str(item.get("description") or name)
            if name and name != "auto":
                result.append((name, description))
        return result

    def set_audio_device(self, device_id: str) -> None:
        if self._mpv is None:
            return
        try:
            self._mpv.audio_device = device_id or "auto"
        except Exception:
            pass


def _hex_to_mpv_color(value: str) -> str:
    value = value.strip().lstrip("#")
    if len(value) == 6:
        r, g, b = value[0:2], value[2:4], value[4:6]
        return f"#{r}{g}{b}"
    return "#F5F5F5"


# ---------------------------------------------------------------------------
# Qt Multimedia fallback


class QtMediaEngine(PlaybackEngine):
    info = EngineInfo(
        "qt",
        "Qt Multimedia",
        supports_video=True,
        supports_eq=False,
        supports_shaders=False,
        supports_subtitles=True,
        supports_tracks=True,
        detail="Built-in fallback. Install libmpv for 10-band EQ, GLSL shaders and exact seeking.",
    )

    def __init__(self, config=None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

        self._config = config
        self._player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        self._sink = QVideoSink(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoSink(self._sink)
        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.mediaStatusChanged.connect(self._on_status)
        self._player.errorOccurred.connect(self._on_error)
        self._player.tracksChanged.connect(self._on_tracks)
        self._player.activeTracksChanged.connect(self._on_tracks)
        self._pending_start = 0.0
        self._pending_pause = False
        self._loaded_once = False
        self._loop_mode = "off"
        self._active_audio = -1
        self._active_sub = -1
        self._handling_end = False
        self._audio.setVolume(0.8)

    @property
    def video_sink(self):
        return self._sink

    # -- setup --------------------------------------------------------------
    def attach(self, widget: Any) -> None:
        self.video_sink_changed.emit()

    def load(self, path: str, start: float = 0.0, pause: bool = False) -> None:
        from PySide6.QtCore import QUrl

        self._path = path
        self._pending_start = max(0.0, float(start or 0))
        self._pending_pause = pause
        self._loaded_once = False
        self._handling_end = False
        self._set_position(0.0)
        self._set_duration(0.0)
        self._set_state("loading")
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()
        QTimer.singleShot(0, lambda: self._apply_pending(self._player))

    def _apply_pending(self, player) -> None:
        if self._pending_start > 0 and player.duration() > 0:
            player.setPosition(int(self._pending_start * 1000))
            self._pending_start = 0.0
        if self._pending_pause:
            self._player.pause()

    def stop(self) -> None:
        self._player.stop()
        self._player.setSource(QUrl())
        self._set_state("idle")
        self._set_paused(True)
        self._set_position(0.0)
        self._set_duration(0.0)
        self._path = ""

    def shutdown(self) -> None:
        self._player.stop()
        self._player.setSource(QUrl())

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._player.pause()
        else:
            self._player.play()
        self._set_paused(paused)

    def seek(self, position: float) -> None:
        position = max(0.0, float(position))
        if self._duration > 0:
            position = min(position, self._duration)
        self._set_position(position)
        self._player.setPosition(int(position * 1000))

    def set_speed(self, speed: float) -> None:
        speed = max(0.25, min(3.0, float(speed)))
        self._speed = speed
        self._player.setPlaybackRate(speed)
        self.speed_changed.emit(speed)

    def set_volume(self, volume: int, emit: bool = True) -> None:
        volume = max(0, min(130, int(volume)))
        self._volume = volume
        self._audio.setVolume(min(1.0, volume / 100.0))
        if emit:
            self.volume_changed.emit(volume)

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self._audio.setMuted(self._muted)
        self.muted_changed.emit(self._muted)

    def set_loop_mode(self, mode: str) -> None:
        super().set_loop_mode(mode)
        self._loop_mode = mode

    # -- signals ------------------------------------------------------------
    def _on_position(self, ms: int) -> None:
        self._set_position(ms / 1000.0)

    def _on_duration(self, ms: int) -> None:
        self._set_duration(ms / 1000.0)
        if self._pending_start > 0 and ms > 0:
            self._player.setPosition(int(self._pending_start * 1000))
            self._pending_start = 0.0
        if self._pending_pause and ms > 0:
            self._player.pause()

    def _on_state(self, state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._set_paused(False)
            if self._state not in {"ended"}:
                self._set_state("playing")
        elif state == QMediaPlayer.PlaybackState.PausedState:
            self._set_paused(True)
            self._set_state("paused")
        elif state == QMediaPlayer.PlaybackState.StoppedState and self._state not in {"ended", "idle", "error"}:
            self._set_state("paused")

    def _on_status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            if not self._loaded_once:
                self._loaded_once = True
                self.media_loaded.emit()
            self._set_state("paused" if self._pending_pause else "playing")
        elif status == QMediaPlayer.MediaStatus.BufferingMedia:
            self.buffering_changed.emit(True)
        elif status == QMediaPlayer.MediaStatus.BufferedMedia:
            self.buffering_changed.emit(False)
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self._handling_end:
                return
            self._handling_end = True
            if self._loop_mode == "one":
                self._handling_end = False
                self._player.setPosition(0)
                self._player.play()
                return
            self._set_state("ended")
            self._set_paused(True)
            self.playback_ended.emit()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._set_state("error")
            self.error.emit("This file could not be decoded by Qt Multimedia.")

    def _on_error(self, error, message: str) -> None:
        if error:
            self._set_state("error")
            self.error.emit(message or "Playback error.")
            self.playback_ended.emit()

    # -- tracks -------------------------------------------------------------
    def _on_tracks(self) -> None:
        self.tracks_changed.emit()

    def _track_list(self, kind: str) -> list[TrackInfo]:
        try:
            tracks = (
                self._player.audioTracks()
                if kind == "audio"
                else self._player.subtitleTracks()
            )
        except Exception:
            return []
        active = (
            self._player.activeAudioTrack()
            if kind == "audio"
            else self._player.activeSubtitleTrack()
        )
        result: list[TrackInfo] = []
        for index, track in enumerate(tracks):
            title = ""
            language = ""
            try:
                title = track.stringValue(track.Key.Title) or ""
                language = track.stringValue(track.Key.Language) or ""
            except Exception:
                pass
            result.append(
                TrackInfo(
                    id=index,
                    kind=kind,
                    title=title,
                    language=language,
                    selected=index == active,
                )
            )
        return result

    def audio_tracks(self) -> list[TrackInfo]:
        return self._track_list("audio")

    def subtitle_tracks(self) -> list[TrackInfo]:
        return self._track_list("subtitle")

    def set_audio_track(self, track_id: Any) -> None:
        try:
            self._player.setActiveAudioTrack(int(track_id))
        except Exception:
            pass
        self.tracks_changed.emit()

    def set_subtitle_track(self, track_id: Any) -> None:
        try:
            self._player.setActiveSubtitleTrack(int(track_id) if track_id != "no" else -1)
        except Exception:
            pass
        self.tracks_changed.emit()

    def cycle_audio_track(self) -> None:
        tracks = self.audio_tracks()
        if len(tracks) < 1:
            return
        current = next((t.id for t in tracks if t.selected), -1)
        self.set_audio_track((current + 1) % len(tracks))

    def cycle_subtitle_track(self) -> None:
        tracks = self.subtitle_tracks()
        current = next((t.id for t in tracks if t.selected), -1)
        if current + 1 >= len(tracks):
            self.set_subtitle_track(-1)
        else:
            self.set_subtitle_track(tracks[current + 1].id)

    # -- screenshots --------------------------------------------------------
    def screenshot(self, destination: str) -> bool:
        try:
            frame = self._sink.videoFrame()
            image = frame.toImage() if frame and frame.isValid() else None
            if image is not None and not image.isNull() and image.save(destination, "PNG"):
                self.screenshot_saved.emit(destination)
                return True
        except Exception:
            log.debug("Qt screenshot failed", exc_info=True)
        self.error.emit("A frame is not available yet for capture.")
        return False

    def audio_devices(self) -> list[tuple[str, str]]:
        try:
            from PySide6.QtMultimedia import QMediaDevices

            return [("", "System default")] + [
                (d.id().data().decode(errors="ignore") if isinstance(d.id().data(), bytes) else str(d.id().data()), d.description())
                for d in QMediaDevices.audioOutputs()
            ]
        except Exception:
            return []


# ---------------------------------------------------------------------------
# Unavailable engine


class UnavailableEngine(PlaybackEngine):
    info = EngineInfo(
        "unavailable",
        "No playback engine",
        supports_video=False,
        supports_eq=False,
        supports_shaders=False,
        supports_subtitles=False,
        supports_tracks=False,
        detail="Install PySide6 Addons or libmpv to enable playback.",
    )

    def attach(self, widget: Any) -> None:
        pass

    def load(self, path: str, start: float = 0.0, pause: bool = False) -> None:
        self._path = path
        self._set_state("error")
        self.error.emit(
            "Playback is not available. Install libmpv into vendor/mpv "
            "(run scripts/install_mpv.py) or install PySide6 Addons."
        )

    def stop(self) -> None:
        self._set_state("idle")


# ---------------------------------------------------------------------------
# Factory


def _qt_available() -> bool:
    try:
        from PySide6.QtMultimedia import QMediaPlayer

        return QMediaPlayer is not None
    except Exception:
        return False


def qt_available() -> bool:
    return _qt_available()


def create_engine(config=None, *, force: str | None = None, parent: QObject | None = None) -> PlaybackEngine:
    prefer_mpv = bool(config.get("playback.prefer_mpv", True)) if config is not None else True
    if force:
        prefer_mpv = force == "mpv"
    if prefer_mpv and mpv_available():
        try:
            return MpvEngine(config, parent)
        except Exception:
            log.exception("Falling back to Qt Multimedia after libmpv init failure")
    if _qt_available():
        try:
            return QtMediaEngine(config, parent)
        except Exception:
            log.exception("Qt Multimedia failed to initialize")
    return UnavailableEngine(parent)


def engine_diagnostics() -> dict[str, Any]:
    dll = find_mpv_dll()
    return {
        "mpv_dll": str(dll) if dll else "",
        "mpv_available": dll is not None,
        "qt_available": _qt_available(),
        "platform": sys.platform,
        "python": sys.version.split()[0],
    }
