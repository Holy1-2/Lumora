"""Validated, atomic JSON configuration with profiles and recovery."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QObject, QTimer, Signal

from app.constants import (
    COLOR_PRESETS,
    DEFAULT_SHORTCUTS,
    SUBTITLE_ENCODINGS,
    THEME_PRESETS,
    VIDEO_ASPECTS,
    VIDEO_EFFECTS,
)
from app.paths import config_path

log = logging.getLogger(__name__)

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "theme": {
        "preset": "onyx",
        "accent": "#00D6A3",
        "density": "comfortable",
        "corner_radius": 10,
        "font_family": "Inter",
        "reduce_motion": False,
        "ui_scale": 1.0,
        "show_status_bar": True,
    },
    "window": {
        "width": 1440,
        "height": 900,
        "x": None,
        "y": None,
        "maximized": False,
        "sidebar_visible": True,
        "sidebar_collapsed": False,
        "last_page": "home",
        "view_mode": "grid",
        "sort": "date_added",
        "sort_desc": True,
    },
    "library": {
        "folders": [],
        "scan_on_startup": False,
        "auto_scan_imports": True,
        "show_missing": True,
        "last_import_dir": "",
    },
    "playback": {
        "remember_volume": True,
        "volume": 80,
        "muted": False,
        "remember_position": True,
        "resume_threshold": 10,
        "resume_behavior": "ask",
        "auto_next": True,
        "auto_next_delay": 5,
        "default_speed": 1.0,
        "default_loop": "off",
        "default_shuffle": False,
        "auto_hide_ms": 1500,
        "hwdec": "auto-safe",
        "audio_output": "",
        "prefer_mpv": True,
        "seek_small": 5,
        "seek_large": 30,
        "borderless_fullscreen": True,
        "screenshot_folder": "",
        "save_history": True,
    },
    "audio_eq": {
        "enabled": False,
        "preset": "Flat",
        "bands": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "preamp": 0.0,
    },
    "video": {
        "brightness": 0,
        "contrast": 0,
        "saturation": 0,
        "gamma": 0,
        "aspect": "Default",
        "effect": "None",
        "deband": False,
        "color_preset": "Neutral",
    },
    "subtitles": {
        "delay": 0.0,
        "font_size": 42,
        "font_family": "Segoe UI",
        "color": "#F5F5F5",
        "border_color": "#000000",
        "position": 95,
        "encoding": "UTF-8",
        "bold": False,
        "border_size": 2.0,
        "visible": True,
    },
    "gestures": {
        "wheel_volume": True,
        "shift_wheel_seek": True,
        "double_click_fullscreen": True,
        "right_click_menu": True,
    },
    "layout": {
        "active_profile": "Library Mode",
        "custom_profiles": {},
        "start_fullscreen": False,
    },
    "shortcuts": dict(DEFAULT_SHORTCUTS),
    "search": {"history": []},
    "mini_player": {
        "always_on_top": True,
        "width": 440,
        "height": 280,
        "x": None,
        "y": None,
    },
    "documents": {
        "zoom": 1.0,
        "page_fit": True,
        "width_fit": False,
        "font_size": 15,
        "reading_width": 860,
        "fullscreen_reading": False,
    },
}

_RANGES: dict[str, tuple[float, float]] = {
    "theme.corner_radius": (2, 24),
    "theme.ui_scale": (0.8, 2.0),
    "window.width": (900, 8000),
    "window.height": (600, 5000),
    "window.x": (-30000, 30000),
    "window.y": (-30000, 30000),
    "playback.volume": (0, 130),
    "playback.resume_threshold": (0, 600),
    "playback.auto_next_delay": (0, 30),
    "playback.default_speed": (0.25, 3.0),
    "playback.auto_hide_ms": (400, 10000),
    "playback.seek_small": (1, 60),
    "playback.seek_large": (1, 300),
    "audio_eq.bands": (-12.0, 12.0),
    "audio_eq.preamp": (-12.0, 12.0),
    "video.brightness": (-100, 100),
    "video.contrast": (-100, 100),
    "video.saturation": (-100, 100),
    "video.gamma": (-100, 100),
    "subtitles.delay": (-30.0, 30.0),
    "subtitles.font_size": (16, 100),
    "subtitles.position": (0, 100),
    "subtitles.border_size": (0.0, 10.0),
    "mini_player.width": (280, 1000),
    "mini_player.height": (180, 800),
    "mini_player.x": (-30000, 30000),
    "mini_player.y": (-30000, 30000),
    "documents.zoom": (0.25, 6.0),
    "documents.font_size": (10, 32),
    "documents.reading_width": (480, 1600),
}

_ALLOWED: dict[str, set[str]] = {
    "theme.preset": set(THEME_PRESETS),
    "theme.density": {"comfortable", "compact"},
    "window.view_mode": {"grid", "list", "compact"},
    "window.sort": {"date_added", "name", "date_played", "duration", "size", "kind"},
    "window.last_page": {
        "home", "videos", "music", "images", "documents", "recent", "favorites",
        "playlists", "imports", "settings", "search",
    },
    "playback.resume_behavior": {"ask", "always", "never"},
    "playback.default_loop": {"off", "one", "all"},
    "playback.hwdec": {"auto-safe", "auto", "no"},
    "video.aspect": set(VIDEO_ASPECTS),
    "video.effect": set(VIDEO_EFFECTS),
    "subtitles.encoding": set(SUBTITLE_ENCODINGS),
    "subtitles.font_family": {"Segoe UI", "Inter", "Arial", "Georgia", "Consolas", "Verdana"},
}

BUILTIN_PROFILES: dict[str, dict[str, Any]] = {
    "Cinema Mode": {
        "description": "Edge-to-edge OLED playback with the interface out of the way.",
        "settings": {
            "theme": {"preset": "onyx", "density": "comfortable"},
            "playback": {"auto_hide_ms": 1100},
            "window": {"sidebar_collapsed": True, "view_mode": "grid"},
            "subtitles": {"position": 92},
        },
        "actions": {"page": "home", "fullscreen": True, "sidebar": False, "cinema": True},
    },
    "Mini-Player": {
        "description": "A compact floating window that stays above your work.",
        "settings": {"mini_player": {"always_on_top": True}},
        "actions": {"mini_player": True, "sidebar": True, "fullscreen": False},
    },
    "Library Mode": {
        "description": "The full library: thumbnails, metadata and navigation.",
        "settings": {"theme": {"density": "comfortable"}, "window": {"view_mode": "grid"}},
        "actions": {"page": "home", "fullscreen": False, "sidebar": True, "cinema": False},
    },
    "Reading Mode": {
        "description": "A calm, distraction-free page for documents.",
        "settings": {
            "window": {"sidebar_collapsed": True},
            "documents": {"reading_width": 860, "page_fit": True},
        },
        "actions": {"page": "documents", "fullscreen": False, "sidebar": False, "cinema": False},
    },
}

_PROFILE_GROUPS = ("theme", "playback", "subtitles", "audio_eq", "video", "window")


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class ConfigManager(QObject):
    """Owns config.json. Emits ``changed(path)`` after validated mutations."""

    changed = Signal(str)
    profile_applied = Signal(str, dict)
    loaded = Signal(bool)  # True when a corrupt file was recovered

    def __init__(self, path: str | Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path) if path else config_path()
        self.recovered = False
        self.dirty = False
        self._settings: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self.save)
        self.load()

    # ------------------------------------------------------------------ load
    def load(self) -> None:
        self.recovered = False
        if not self.path.exists():
            self._settings = copy.deepcopy(DEFAULT_CONFIG)
            self.save()
            self.loaded.emit(False)
            return

        raw: Any = None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("configuration root must be an object")
        except Exception as exc:  # noqa: BLE001 - deliberately recover from anything
            log.warning("Invalid configuration (%s); restoring defaults", exc)
            self._backup_corrupt()
            self.recovered = True
            raw = {}

        self._settings = self._sanitize(DEFAULT_CONFIG, raw, "")
        self.dirty = False
        self.save()
        if self.recovered:
            self.loaded.emit(True)

    def _backup_corrupt(self) -> None:
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            backup = self.path.with_name(f"config.corrupt-{stamp}.json")
            os.replace(self.path, backup)
            log.warning("Saved corrupt config to %s", backup)
        except OSError:
            log.exception("Could not back up corrupt configuration")

    # -------------------------------------------------------------- sanitize
    def _sanitize(self, default: Any, raw: Any, path: str) -> Any:
        if isinstance(default, dict):
            if not isinstance(raw, dict):
                return copy.deepcopy(default)
            if path == "layout.custom_profiles":
                return self._sanitize_profiles(raw)
            result: dict[str, Any] = {}
            for key, fallback in default.items():
                child_path = f"{path}.{key}" if path else key
                result[key] = self._sanitize(fallback, raw.get(key, _MISSING), child_path)
            return result

        if raw is _MISSING:
            return copy.deepcopy(default)

        key = path
        if default is None:
            if raw is None:
                return None
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                low, high = _RANGES.get(key, (float("-inf"), float("inf")))
                return int(_clamp(raw, low, high))
            return None

        if isinstance(default, bool):
            return raw if isinstance(raw, bool) else default

        if isinstance(default, int):
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return default
            low, high = _RANGES.get(key, (default, default))
            return int(round(_clamp(raw, low, high)))

        if isinstance(default, float):
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return default
            low, high = _RANGES.get(key, (default, default))
            return float(_clamp(raw, low, high))

        if isinstance(default, str):
            if not isinstance(raw, str):
                return default
            value = raw.strip()
            if path.endswith("color") or path.endswith("accent"):
                return value if _HEX_RE.match(value) else default
            allowed = _ALLOWED.get(path)
            if allowed and value not in allowed:
                return default
            if path == "theme.font_family":
                return value[:80] if value else default
            return value[:400]

        if isinstance(default, list):
            if not isinstance(raw, list):
                return copy.deepcopy(default)
            if path in {"library.folders", "search.history"}:
                values = [str(item).strip() for item in raw if isinstance(item, (str, os.PathLike))]
                values = [v for v in values if v]
                if path == "search.history":
                    values = values[:15]
                return values[:200]
            if path == "audio_eq.bands":
                bands = [0.0] * 10
                for index in range(min(10, len(raw))):
                    item = raw[index]
                    if isinstance(item, (int, float)) and not isinstance(item, bool):
                        bands[index] = float(_clamp(item, -12.0, 12.0))
                return bands
            return copy.deepcopy(default)

        return copy.deepcopy(default)

    def _sanitize_profiles(self, raw: dict[str, Any]) -> dict[str, Any]:
        profiles: dict[str, Any] = {}
        for name, value in raw.items():
            if not isinstance(name, str) or not name.strip():
                continue
            if not isinstance(value, dict):
                continue
            settings = value.get("settings", value)
            if not isinstance(settings, dict):
                continue
            clean: dict[str, Any] = {}
            for group in _PROFILE_GROUPS:
                if group in settings and isinstance(settings[group], dict):
                    clean[group] = self._sanitize(
                        DEFAULT_CONFIG[group], settings[group], group
                    )
            if not clean:
                continue
            created = value.get("created_at", time.time())
            profiles[name.strip()[:60]] = {
                "created_at": float(created) if isinstance(created, (int, float)) else time.time(),
                "settings": clean,
            }
        return profiles

    # ----------------------------------------------------------------- access
    @property
    def data(self) -> dict[str, Any]:
        return self._settings

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._settings)

    def get(self, dotted: str, fallback: Any = None) -> Any:
        current: Any = self._settings
        for part in dotted.split("."):
            if not isinstance(current, dict) or part not in current:
                return fallback
            current = current[part]
        return copy.deepcopy(current) if isinstance(current, (dict, list)) else current

    def set(self, dotted: str, value: Any, save: bool = True) -> bool:
        candidate = copy.deepcopy(self._settings)
        current = candidate
        parts = dotted.split(".")
        for part in parts[:-1]:
            if not isinstance(current.get(part), dict):
                current[part] = {}
            current = current[part]
        current[parts[-1]] = value
        sanitized = self._sanitize(DEFAULT_CONFIG, candidate, "")
        if sanitized == self._settings:
            return False
        self._settings = sanitized
        self.changed.emit(dotted)
        if save:
            self.schedule_save()
        return True

    def update(self, values: dict[str, Any], save: bool = True) -> None:
        candidate = copy.deepcopy(self._settings)
        for dotted, value in values.items():
            current = candidate
            parts = dotted.split(".")
            for part in parts[:-1]:
                current = current.setdefault(part, {})
            current[parts[-1]] = value
        sanitized = self._sanitize(DEFAULT_CONFIG, candidate, "")
        if sanitized == self._settings:
            return
        self._settings = sanitized
        for key in values:
            self.changed.emit(key)
        if save:
            self.schedule_save()

    def set_nested(self, mapping: dict[str, Any], save: bool = True) -> None:
        """Merge a nested dictionary (theme/playback/...)."""
        candidate = _deep_merge(self._settings, mapping)
        sanitized = self._sanitize(DEFAULT_CONFIG, candidate, "")
        if sanitized == self._settings:
            return
        self._settings = sanitized
        self.changed.emit("*")
        if save:
            self.schedule_save()

    # ------------------------------------------------------------------- save
    def schedule_save(self) -> None:
        self.dirty = True
        if not self._save_timer.isActive():
            self._save_timer.start()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._settings, indent=2, ensure_ascii=False)
            temp = self.path.with_suffix(self.path.suffix + ".tmp")
            temp.write_text(payload + "\n", encoding="utf-8")
            os.replace(temp, self.path)
            self.dirty = False
        except OSError:
            log.exception("Unable to save configuration to %s", self.path)

    def flush(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
        if self.dirty:
            self.save()

    # --------------------------------------------------------------- profiles
    @staticmethod
    def builtin_profiles() -> dict[str, dict[str, Any]]:
        return copy.deepcopy(BUILTIN_PROFILES)

    def custom_profile_names(self) -> list[str]:
        return sorted(self.get("layout.custom_profiles", {}).keys())

    def all_profile_names(self) -> list[str]:
        return list(BUILTIN_PROFILES.keys()) + self.custom_profile_names()

    def save_custom_profile(self, name: str) -> bool:
        name = name.strip()[:60]
        if not name:
            return False
        snapshot: dict[str, Any] = {}
        for group in _PROFILE_GROUPS:
            if group == "window":
                snapshot[group] = {
                    "view_mode": self.get("window.view_mode"),
                    "sort": self.get("window.sort"),
                    "sort_desc": self.get("window.sort_desc"),
                    "sidebar_collapsed": self.get("window.sidebar_collapsed"),
                    "sidebar_visible": self.get("window.sidebar_visible"),
                }
            else:
                snapshot[group] = copy.deepcopy(self._settings[group])
        profiles = self.get("layout.custom_profiles", {})
        profiles[name] = {"created_at": time.time(), "settings": snapshot}
        self.set("layout.custom_profiles", profiles)
        self.profile_applied.emit(name, {})
        return True

    def delete_custom_profile(self, name: str) -> None:
        profiles = self.get("layout.custom_profiles", {})
        if name in profiles:
            del profiles[name]
            self.set("layout.custom_profiles", profiles)

    def profile_settings(self, name: str) -> dict[str, Any]:
        if name in BUILTIN_PROFILES:
            return copy.deepcopy(BUILTIN_PROFILES[name]["settings"])
        entry = self.get("layout.custom_profiles", {}).get(name)
        if isinstance(entry, dict):
            return copy.deepcopy(entry.get("settings", {}))
        return {}

    def apply_profile(self, name: str) -> dict[str, Any]:
        """Apply a profile and return UI actions the window should run."""
        if name in BUILTIN_PROFILES:
            entry = BUILTIN_PROFILES[name]
            settings = entry["settings"]
            actions = copy.deepcopy(entry["actions"])
        else:
            entry = self.get("layout.custom_profiles", {}).get(name)
            if not entry:
                return {}
            settings = entry.get("settings", {})
            actions = {}
        merged = _deep_merge(self._settings, settings)
        merged["layout"]["active_profile"] = name
        sanitized = self._sanitize(DEFAULT_CONFIG, merged, "")
        self._settings = sanitized
        self.changed.emit("*")
        self.schedule_save()
        self.profile_applied.emit(name, actions)
        return actions

    # ------------------------------------------------------------------ reset
    def reset_section(self, section: str) -> None:
        if section not in DEFAULT_CONFIG:
            return
        candidate = copy.deepcopy(self._settings)
        candidate[section] = copy.deepcopy(DEFAULT_CONFIG[section])
        self._settings = self._sanitize(DEFAULT_CONFIG, candidate, "")
        self.changed.emit(section)
        self.schedule_save()

    def restore_defaults(self) -> None:
        self._settings = copy.deepcopy(DEFAULT_CONFIG)
        self.changed.emit("*")
        self.save()


_MISSING = object()


def validate_shortcut(sequence: str) -> bool:
    """Loose validation without constructing QKeySequence at import time."""
    return bool(sequence and sequence.strip() and len(sequence) <= 60)
