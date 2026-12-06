"""Filesystem locations used by Lumora.

Source runs keep user data next to the project (config.json, data/).  Frozen
builds store mutable data under ``%LOCALAPPDATA%`` while reading read-only
assets from the bundle.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "Lumora"


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def _executable_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _executable_root()
BUNDLE_ROOT = _bundle_root()
ASSETS_DIR = BUNDLE_ROOT / "assets"
ICONS_DIR = ASSETS_DIR / "icons"
SHADERS_DIR = ASSETS_DIR / "shaders"
FONTS_DIR = ASSETS_DIR / "fonts"
VENDOR_DIR = ROOT / "vendor"
MPV_DIR = VENDOR_DIR / "mpv"


def data_dir() -> Path:
    override = os.environ.get("LUMORA_DATA_DIR")
    if override:
        path = Path(override).expanduser().resolve()
    elif getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / APP_DIR_NAME
    else:
        path = ROOT / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    override = os.environ.get("LUMORA_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return data_dir() / "config.json"
    return ROOT / "config.json"


def database_path() -> Path:
    override = os.environ.get("LUMORA_DB")
    if override:
        return Path(override).expanduser().resolve()
    return data_dir() / "library.db"


def cache_dir() -> Path:
    path = data_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def thumbnails_dir() -> Path:
    path = cache_dir() / "thumbnails"
    path.mkdir(parents=True, exist_ok=True)
    return path


def screenshots_dir(configured: str = "") -> Path:
    if configured:
        path = Path(configured).expanduser()
    else:
        pictures = Path.home() / "Pictures"
        path = (pictures if pictures.exists() else Path.home()) / "Lumora Captures"
    path.mkdir(parents=True, exist_ok=True)
    return path


def exports_dir() -> Path:
    path = data_dir() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_all() -> None:
    data_dir()
    cache_dir()
    thumbnails_dir()
    log_dir()
