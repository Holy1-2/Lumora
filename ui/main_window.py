"""Application shell that ties pages, players, viewers and services together."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.constants import (
    ALL_EXTS,
    APP_NAME,
    AUDIO_EXTS,
    DOCUMENT_EXTS,
    IMAGE_EXTS,
    VIDEO_EXTS,
)
from app.theme import apply_theme
from app.utils import kind_for_path, normalize_path, open_path, reveal_in_explorer
from player.audio_player import AudioPage
from player.mini_player import MiniPlayer
from player.player_page import PlayerPage
from ui.command_palette import CommandPalette, PaletteCommand
from ui.pages.home import HomePage
from ui.pages.library import LibraryPage
from ui.pages.playlists import PlaylistsPage
from ui.pages.settings import SettingsPage
from ui.sidebar import Sidebar
from ui.titlebar import TitleBar
from ui.topbar import TopBar
from ui.widgets import Toast
from viewers.document_viewer import DocumentViewer
from viewers.image_viewer import ImageViewer

log = logging.getLogger(__name__)

NAV_KEYS = (
    "home",
    "videos",
    "music",
    "images",
    "documents",
    "recently",
    "favorites",
    "playlists",
    "downloads",
    "settings",
)

PLAYER_KEYS = {"player_video", "player_audio"}
VIEWER_KEYS = {"image_viewer", "document_viewer"}

_WM_NCHITTEST = 0x0084
_HTLEFT, _HTRIGHT, _HTTOP, _HTBOTTOM = 10, 11, 12, 15
_HTTOPLEFT, _HTTOPRIGHT, _HTBOTTOMLEFT, _HTBOTTOMRIGHT = 13, 14, 16, 17


def media_filter() -> str:
    groups = (
        ("Video files", VIDEO_EXTS),
        ("Audio files", AUDIO_EXTS),
        ("Images", IMAGE_EXTS),
        ("Documents", DOCUMENT_EXTS),
    )
    parts = []
    for label, extensions in groups:
        patterns = " ".join(f"*{ext}" for ext in sorted(extensions))
        parts.append(f"{label} ({patterns})")
    every = " ".join(f"*{ext}" for ext in sorted(ALL_EXTS))
    parts.append(f"All media ({every})")
    parts.append("All files (*.*)")
    return ";;".join(parts)


class MainWindow(QWidget):
    """Frameless main window with a sidebar, toolbar and stacked pages."""

    def __init__(self, config, database, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.db = database
        self.manager = media_manager
        self._shut = False
        self._pending_maximize = bool(config.get("window.maximized", False))
        self._current_key = "home"
        self._origin_key = "home"
        self._sort_key = str(config.get("window.sort", "date_added") or "date_added")
        self._sort_desc = bool(config.get("window.sort_desc", True))
        self._view_mode = str(config.get("window.view_mode", "grid") or "grid")
        self._mini: MiniPlayer | None = None
        self._palette: CommandPalette | None = None
        self._fullscreen_active = False
        self._was_maximized = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(260)
        self._refresh_timer.timeout.connect(self.refresh_library)

        self.setObjectName("Root")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAcceptDrops(True)
        self.setMinimumSize(1024, 640)

        self._build_ui()
        self._connect_signals()
        self._build_shortcuts()
        self._restore_window_state()

        last = str(config.get("window.last_page", "home") or "home")
        if last not in NAV_KEYS:
            last = "home"
        self._show_page(last, remember=False)

    # --------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.titlebar = TitleBar(self)
        root.addWidget(self.titlebar)

        body = QWidget(self)
        body.setObjectName("Root")
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        root.addWidget(body, 1)

        self.sidebar = Sidebar(self.config, self.db, self.manager, body)
        body_layout.addWidget(self.sidebar)

        content = QWidget(body)
        content.setObjectName("PageSurface")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        body_layout.addWidget(content, 1)

        self.topbar = TopBar(self.config, content)
        content_layout.addWidget(self.topbar)

        self.stack = QStackedWidget(content)
        self.stack.setObjectName("PageSurface")
        content_layout.addWidget(self.stack, 1)

        self.home = HomePage(self.config, self.db, self.manager, self.stack)
        self.playlists = PlaylistsPage(self.config, self.db, self.manager, self.stack)
        self.settings_page = SettingsPage(self.config, self.db, self.manager, self.stack)

        self.library_pages: dict[str, LibraryPage] = {}
        kind_pages = (
            ("videos", "video"),
            ("music", "audio"),
            ("images", "image"),
            ("documents", "document"),
        )
        for key, kind in kind_pages:
            self.library_pages[key] = LibraryPage(
                self.config, self.db, self.manager, kind=kind, parent=self.stack
            )
        section_pages = (
            ("recently", "recently"),
            ("favorites", "favorites"),
            ("downloads", "imported"),
            ("folder", "folder"),
            ("added", "added"),
        )
        for key, section in section_pages:
            page = LibraryPage(self.config, self.db, self.manager, kind="all", parent=self.stack)
            page.show_section(section)
            self.library_pages[key] = page

        self.video_player = PlayerPage(self.config, self.db, self.manager, self.stack)
        self.audio_player = AudioPage(self.config, self.db, self.manager, self.stack)
        self.image_viewer = ImageViewer(self.config, self.db, self.manager, self.stack)
        self.document_viewer = DocumentViewer(self.config, self.db, self.manager, self.stack)

        self.pages: dict[str, QWidget] = {
            "home": self.home,
            "playlists": self.playlists,
            "settings": self.settings_page,
            "player_video": self.video_player,
            "player_audio": self.audio_player,
            "image_viewer": self.image_viewer,
            "document_viewer": self.document_viewer,
        }
        self.pages.update(self.library_pages)

        for key in (
            "home",
            "videos",
            "music",
            "images",
            "documents",
            "recently",
            "favorites",
            "playlists",
            "downloads",
            "settings",
            "folder",
            "added",
            "player_video",
            "player_audio",
            "image_viewer",
            "document_viewer",
        ):
            page = self.pages.get(key)
            if page is not None:
                page.setObjectName(page.objectName() or "PageSurface")
                self.stack.addWidget(page)

        self.topbar.set_view_mode(self._view_mode)
        self.topbar.set_sort(self._sort_key, self._sort_desc)

    # ---------------------------------------------------------------- signals
    def _connect_signals(self) -> None:
        self.titlebar.minimize_requested.connect(self.showMinimized)
        self.titlebar.maximize_requested.connect(self.toggle_maximize)
        self.titlebar.close_requested.connect(self.close)

        self.sidebar.page_requested.connect(self._show_page)
        self.sidebar.folder_requested.connect(self.open_folder)
        self.sidebar.add_folder_requested.connect(self.add_folder_dialog)
        self.sidebar.folder_scan_requested.connect(self._scan_folder)
        self.sidebar.folder_remove_requested.connect(self._remove_folder)
        self.sidebar.folder_reveal_requested.connect(self._reveal_path)
        self.sidebar.palette_requested.connect(self.open_palette)

        self.topbar.back_requested.connect(lambda: self._show_page("home"))
        self.topbar.search_changed.connect(self._on_search)
        self.topbar.view_mode_changed.connect(self._apply_view_mode)
        self.topbar.sort_changed.connect(self._apply_sort)
        self.topbar.add_folder_requested.connect(self.add_folder_dialog)
        self.topbar.import_requested.connect(self.import_dialog)
        self.topbar.palette_requested.connect(self.open_palette)
        self.topbar.scan_requested.connect(self._scan_library)
        self.topbar.refresh_requested.connect(self.refresh_library)

        self.home.media_activated.connect(self.open_media)
        self.home.play_requested.connect(self.open_media)
        self.home.section_requested.connect(self._route_section)
        self.home.folder_requested.connect(self.open_folder)
        self.home.add_folder_requested.connect(self.add_folder_dialog)
        self.home.import_requested.connect(self.import_dialog)
        self.home.favorite_requested.connect(self._toggle_favorite)
        self.home.remove_requested.connect(self._remove_media)
        self.home.reveal_requested.connect(self._reveal_media)

        for page in self.library_pages.values():
            page.media_activated.connect(self.open_media)
            page.play_requested.connect(self.open_media)
            page.favorite_requested.connect(self._toggle_favorite)
            page.remove_requested.connect(self._remove_media)
            page.reveal_requested.connect(self._reveal_media)
            page.add_folder_requested.connect(self.add_folder_dialog)
            page.import_requested.connect(self.import_dialog)

        self.playlists.media_activated.connect(self.open_media)
        self.playlists.play_requested.connect(self.open_media)
        self.playlists.play_queue_requested.connect(self.open_queue)
        self.playlists.favorite_requested.connect(self._toggle_favorite)
        self.playlists.reveal_requested.connect(self._reveal_media)

        self.settings_page.theme_changed.connect(self._apply_theme)
        self.settings_page.shortcuts_changed.connect(self._on_shortcuts_changed)
        self.settings_page.library_changed.connect(self.refresh_library)
        self.settings_page.add_folder_requested.connect(self.add_folder_dialog)
        self.settings_page.scan_folder_requested.connect(self._scan_folder)

        self.video_player.back_requested.connect(self._leave_player)
        self.video_player.mini_player_requested.connect(self._mini_from_video)
        self.video_player.browse_requested.connect(self.add_folder_dialog)
        self.video_player.command_palette_requested.connect(self.open_palette)
        if hasattr(self.video_player, "fullscreen_changed"):
            self.video_player.fullscreen_changed.connect(self._on_player_fullscreen)

        self.audio_player.back_requested.connect(self._leave_player)
        self.audio_player.mini_player_requested.connect(self._mini_from_audio)
        self.audio_player.browse_requested.connect(self.add_folder_dialog)
        self.audio_player.command_palette_requested.connect(self.open_palette)

        self.image_viewer.back_requested.connect(self._leave_viewer)
        self.image_viewer.favorite_toggled.connect(self.refresh_library)
        self.document_viewer.back_requested.connect(self._leave_viewer)
        self.document_viewer.favorite_toggled.connect(self.refresh_library)

        if self.manager is not None:
            self.manager.scan_started.connect(self._on_scan_started)
            self.manager.scan_progress.connect(self._on_scan_progress)
            self.manager.scan_finished.connect(self._on_scan_finished)
            self.manager.scan_error.connect(self._on_scan_error)
            self.manager.scan_state_changed.connect(self._on_scan_state)
            self.manager.library_changed.connect(self._schedule_refresh)

    def _build_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = []
        bindings = (
            ("command_palette", "Ctrl+K", self.open_palette),
            ("focus_search", "Ctrl+F", self._focus_search),
            ("open_file", "Ctrl+O", self._open_file_dialog),
            ("open_folder", "Ctrl+Shift+O", self.add_folder_dialog),
            ("mini_player", "Ctrl+Shift+P", self._mini_from_current),
            ("back", "Alt+Left", self._go_back),
        )
        for action, default, slot in bindings:
            sequence = str(self.config.get(f"shortcuts.{action}", default) or default)
            try:
                shortcut = QShortcut(QKeySequence(sequence), self)
            except Exception:
                shortcut = QShortcut(QKeySequence(default), self)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

    def _refresh_shortcuts(self) -> None:
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts.clear()
        self._build_shortcuts()

    def _on_shortcuts_changed(self) -> None:
        self._refresh_shortcuts()
        Toast.show_message(self, "Shortcuts updated", "keyboard")

    # ------------------------------------------------------------------ pages
    def _show_page(self, key: str, remember: bool = True) -> None:
        if key not in self.pages:
            key = "home"
        if self._fullscreen_active and key not in PLAYER_KEYS:
            self._exit_fullscreen()
        self._current_key = key
        page = self.pages.get(key)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        self._update_chrome(key)
        if remember and key in NAV_KEYS:
            try:
                self.config.set("window.last_page", key)
            except Exception:
                pass
            self._origin_key = key
        if key in self.library_pages:
            page = self.library_pages[key]
            if key in {"folder", "added"}:
                self.sidebar.set_active("")
            else:
                self.sidebar.set_active(key)
            page.set_view_mode(self._view_mode)
            page.set_sort(self._sort_key, self._sort_desc)
        elif key in NAV_KEYS:
            self.sidebar.set_active(key)

    def _update_chrome(self, key: str) -> None:
        in_player = key in PLAYER_KEYS
        in_viewer = key in VIEWER_KEYS
        self.topbar.setVisible(not in_player and not in_viewer)
        if in_player or in_viewer:
            return
        library_page = key in self.library_pages
        self.topbar.set_search_visible(key in self.library_pages or key == "home")
        self.topbar.set_library_actions_visible(library_page and key not in {"folder", "added"})
        self.topbar.set_context("", "", back=key != "home")

    def _route_section(self, section: str) -> None:
        mapping = {
            "video": "videos",
            "audio": "music",
            "image": "images",
            "document": "documents",
            "favorites": "favorites",
            "recent": "recently",
            "continue": "recently",
            "added": "added",
        }
        target = mapping.get(section)
        if target:
            self._show_page(target)

    def _go_back(self) -> None:
        if self._current_key in PLAYER_KEYS:
            self._leave_player()
            return
        if self._current_key in VIEWER_KEYS:
            self._leave_viewer()
            return
        if self._current_key != "home":
            self._show_page("home")

    def _leave_player(self) -> None:
        if self._fullscreen_active:
            self._exit_fullscreen()
        if self._current_key == "player_video":
            self.video_player.stop_playback()
        elif self._current_key == "player_audio":
            self.audio_player.stop_playback()
        target = self._origin_key if self._origin_key in NAV_KEYS else "home"
        self._show_page(target, remember=False)

    def _leave_viewer(self) -> None:
        target = self._origin_key if self._origin_key in NAV_KEYS else "home"
        self._show_page(target, remember=False)

    # ------------------------------------------------------------------ media
    def open_media(
        self,
        media: Any,
        start: float | None = None,
        autoplay: bool = True,
        queue: Iterable[Any] | None = None,
        queue_index: int | None = None,
    ) -> None:
        if self._current_key in NAV_KEYS:
            self._origin_key = self._current_key
        resolved = self._resolve_media(media)
        path = str(resolved.get("path") or "")
        if not path:
            return
        if not os.path.exists(path):
            self.db_mark_missing(resolved, True)
            Toast.show_message(self, f"{Path(path).name} is missing.", "alert-circle", 4200)
            return
        kind = str(resolved.get("kind") or kind_for_path(path) or "video")

        if kind == "image":
            if self.image_viewer.open_image(path):
                self._show_page("image_viewer", remember=False)
            return
        if kind == "document":
            if self.document_viewer.open_document(path):
                self._show_page("document_viewer", remember=False)
            return

        page = self.audio_player if kind == "audio" else self.video_player
        page.open_media(
            resolved,
            start=start,
            autoplay=bool(autoplay),
            queue=queue,
            queue_index=queue_index,
        )
        self._show_page("player_audio" if kind == "audio" else "player_video", remember=False)

    def open_queue(self, rows: Iterable[dict], index: int = 0) -> None:
        playable = [
            dict(row)
            for row in rows
            if str(row.get("kind") or kind_for_path(row.get("path", "")) or "") in {"video", "audio"}
        ]
        if not playable:
            Toast.show_message(self, "Nothing playable in this queue.", "info")
            return
        index = max(0, min(int(index), len(playable) - 1))
        first = playable[index]
        if self._current_key in NAV_KEYS:
            self._origin_key = self._current_key
        kind = str(first.get("kind") or kind_for_path(first.get("path", "")) or "video")
        page = self.audio_player if kind == "audio" else self.video_player
        page.open_media(first, queue=playable, queue_index=index, autoplay=True)
        self._show_page("player_audio" if kind == "audio" else "player_video", remember=False)

    def _resolve_media(self, media: Any) -> dict:
        if isinstance(media, dict):
            resolved = dict(media)
        else:
            resolved = {"path": normalize_path(str(media))}
        path = normalize_path(str(resolved.get("path") or ""))
        if not path:
            return resolved
        resolved["path"] = path
        if not resolved.get("id") and self.manager is not None:
            try:
                row = self.manager.ensure_media(path)
                if row:
                    resolved = {**resolved, **dict(row)}
            except Exception:
                log.debug("Library lookup failed for %s", path, exc_info=True)
        if not resolved.get("id"):
            try:
                row = self.db.media_by_path(path)
                if row:
                    resolved = {**resolved, **dict(row)}
            except Exception:
                pass
        resolved.setdefault("kind", kind_for_path(path) or "video")
        resolved.setdefault("title", Path(path).stem)
        resolved.setdefault("name", Path(path).name)
        return resolved

    def db_mark_missing(self, media: dict, missing: bool) -> None:
        media_id = int(media.get("id") or 0)
        if media_id <= 0:
            return
        try:
            self.db.set_missing(media_id, missing)
        except Exception:
            pass

    # ------------------------------------------------------------------ actions
    def _focus_search(self) -> None:
        if not self.topbar.search.isVisible():
            self._show_page("videos")
        self.topbar.search.setFocus()
        self.topbar.search.selectAll()

    def _on_search(self, text: str) -> None:
        key = self._current_key
        page = self.library_pages.get(key)
        if page is not None:
            page.set_query(text)
            return
        if text.strip():
            self._show_page("videos")
            self.library_pages["videos"].set_query(text)

    def _apply_view_mode(self, mode: str) -> None:
        if mode not in {"grid", "list", "compact"}:
            return
        self._view_mode = mode
        try:
            self.config.set("window.view_mode", mode)
        except Exception:
            pass
        for page in self.library_pages.values():
            page.set_view_mode(mode)

    def _apply_sort(self, key: str, desc: bool) -> None:
        self._sort_key = key
        self._sort_desc = bool(desc)
        try:
            self.config.set("window.sort", key)
            self.config.set("window.sort_desc", bool(desc))
        except Exception:
            pass
        for page in self.library_pages.values():
            page.set_sort(key, bool(desc))

    def _toggle_favorite(self, media: dict) -> None:
        media_id = int(media.get("id") or 0)
        if media_id <= 0:
            return
        try:
            favorite = (
                self.manager.toggle_favorite(media_id)
                if self.manager is not None
                else self.db.toggle_favorite(media_id)
            )
        except Exception:
            Toast.show_message(self, "Could not update the favorite.", "alert-circle")
            return
        Toast.show_message(self, "Added to favorites" if favorite else "Removed from favorites", "heart")
        self._schedule_refresh()

    def _remove_media(self, media: dict) -> None:
        media_id = int(media.get("id") or 0)
        if media_id <= 0:
            return
        name = str(media.get("title") or media.get("name") or "this item")
        if QMessageBox.question(
            self,
            "Remove from library",
            f"Remove “{name}” from your library?\n\nThe file on disk is not deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            if self.manager is not None:
                self.manager.remove_from_library(media_id)
            else:
                self.db.remove_media(media_id)
        except Exception:
            Toast.show_message(self, "Could not remove this item.", "alert-circle")
            return
        Toast.show_message(self, "Removed from library", "trash")
        self._schedule_refresh()

    def _reveal_media(self, media: dict) -> None:
        path = str(media.get("path") or "")
        if path:
            self._reveal_path(path)

    def _reveal_path(self, path: str) -> None:
        if os.path.isdir(path):
            if not open_path(path):
                Toast.show_message(self, "Could not open this folder.", "alert-circle")
            return
        if not reveal_in_explorer(path) and not open_path(str(Path(path).parent)):
            Toast.show_message(self, "Could not show this file.", "alert-circle")

    def add_folder_dialog(self) -> None:
        start = str(self.config.get("library.last_import_dir", "") or "")
        folder = QFileDialog.getExistingDirectory(self, "Add a media folder", start)
        if not folder:
            return
        try:
            self.config.set("library.last_import_dir", folder)
        except Exception:
            pass
        if self.manager is not None:
            if self.manager.add_folder(folder, scan=True):
                Toast.show_message(self, "Folder added — scanning in the background", "folder-plus")
        else:
            try:
                self.db.add_folder(folder)
                self.refresh_library()
            except Exception:
                Toast.show_message(self, "Could not add this folder.", "alert-circle")

    def import_dialog(self) -> None:
        start = str(self.config.get("library.last_import_dir", "") or "")
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", start, media_filter())
        if not files:
            return
        try:
            self.config.set("library.last_import_dir", str(Path(files[0]).parent))
        except Exception:
            pass
        if self.manager is not None:
            self.manager.import_files(files)
            Toast.show_message(self, f"Importing {len(files)} file{'s' if len(files) != 1 else ''}", "download")
        else:
            self.refresh_library()

    def _open_file_dialog(self) -> None:
        start = str(self.config.get("library.last_import_dir", "") or "")
        files, _ = QFileDialog.getOpenFileNames(self, "Open media", start, media_filter())
        if not files:
            return
        try:
            self.config.set("library.last_import_dir", str(Path(files[0]).parent))
        except Exception:
            pass
        first_kind = kind_for_path(files[0]) or "video"
        queue: list[dict] | None = None
        if len(files) > 1 and first_kind in {"video", "audio"}:
            queue = [self._resolve_media(path) for path in files if kind_for_path(path) == first_kind]
        self.open_media(files[0], queue=queue, queue_index=0 if queue else None)

    def open_folder(self, folder: str) -> None:
        if not folder:
            return
        page = self.library_pages.get("folder")
        if page is None:
            return
        page.show_section("folder", folder=folder)
        self._show_page("folder")

    def _scan_library(self) -> None:
        if self.manager is None:
            Toast.show_message(self, "Library scanning is unavailable.", "alert-circle")
            return
        self.manager.scan_all()

    def _scan_folder(self, folder: str) -> None:
        if self.manager is not None:
            self.manager.scan_folder(folder)

    def _remove_folder(self, folder: str) -> None:
        if self.manager is None:
            return
        if QMessageBox.question(
            self,
            "Remove folder",
            f"Remove this folder from Lumora?\n\n{folder}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.manager.remove_folder(folder, remove_records=False)
        except Exception:
            Toast.show_message(self, "Could not remove this folder.", "alert-circle")
            return
        Toast.show_message(self, "Folder removed", "folder")
        self.refresh_library()

    # ------------------------------------------------------------------ refresh
    def _schedule_refresh(self) -> None:
        self._refresh_timer.start()

    def refresh_library(self) -> None:
        if self._shut:
            return
        try:
            self.home.refresh()
        except Exception:
            log.debug("Home refresh failed", exc_info=True)
        for page in self.library_pages.values():
            try:
                page.reload()
            except Exception:
                log.debug("Library page refresh failed", exc_info=True)
        try:
            self.playlists.refresh()
        except Exception:
            log.debug("Playlist refresh failed", exc_info=True)
        try:
            self.settings_page.refresh_library()
        except Exception:
            log.debug("Settings refresh failed", exc_info=True)
        try:
            self.sidebar.refresh_folders()
        except Exception:
            log.debug("Sidebar refresh failed", exc_info=True)

    # ------------------------------------------------------------------- scans
    def _on_scan_started(self, label: str) -> None:
        self.topbar.set_scanning(True, f"Scanning {label}…" if label else "Scanning…")

    def _on_scan_progress(self, done: int, total: int, label: str) -> None:
        text = f"{done}/{total}" if total else str(done)
        self.topbar.set_scanning(True, f"Scanning {label} · {text}" if label else f"Scanning · {text}")

    def _on_scan_finished(self, summary: dict) -> None:
        self.topbar.set_scanning(False)
        self._schedule_refresh()
        added = int(summary.get("added") or 0)
        updated = int(summary.get("updated") or 0)
        if added or updated:
            pieces = []
            if added:
                pieces.append(f"{added:,} new")
            if updated:
                pieces.append(f"{updated:,} updated")
            Toast.show_message(self, "Library scan finished · " + " · ".join(pieces), "check-circle")
        else:
            Toast.show_message(self, "Library is up to date", "check-circle")

    def _on_scan_error(self, message: str) -> None:
        self.topbar.set_scanning(False)
        Toast.show_message(self, message or "Scan failed.", "alert-circle", 4200)

    def _on_scan_state(self, active: bool) -> None:
        if not active and (self.manager is None or not self.manager.scanning):
            self.topbar.set_scanning(False)

    # --------------------------------------------------------------- mini player
    def _ensure_mini(self) -> MiniPlayer:
        if self._mini is None:
            self._mini = MiniPlayer(self.config)
            self._mini.restore_requested.connect(self._restore_from_mini)
            self._mini.closed.connect(self._on_mini_closed)
        return self._mini

    def _mini_from_current(self) -> None:
        if self._current_key == "player_video":
            self._mini_from_video()
        elif self._current_key == "player_audio":
            self._mini_from_audio()
        else:
            state = self.video_player.export_playback() or self.audio_player.export_playback()
            if not state:
                Toast.show_message(self, "Nothing is playing right now.", "info")
                return
            kind = str(state.get("kind") or state.get("media", {}).get("kind") or "video")
            if kind == "audio":
                self._mini_from_audio()
            else:
                self._mini_from_video()

    def _mini_from_video(self) -> None:
        state = self.video_player.export_playback()
        if not state:
            Toast.show_message(self, "Nothing is playing right now.", "info")
            return
        self._handoff_to_mini(state, self.video_player)

    def _mini_from_audio(self) -> None:
        state = self.audio_player.export_playback()
        if not state:
            Toast.show_message(self, "Nothing is playing right now.", "info")
            return
        self._handoff_to_mini(state, self.audio_player)

    def _handoff_to_mini(self, state: dict, page) -> None:
        if self._fullscreen_active:
            self._exit_fullscreen()
        try:
            page.stop_playback()
        except Exception:
            log.debug("Player stop before hand-off failed", exc_info=True)
        target = self._origin_key if self._origin_key in NAV_KEYS else "home"
        self._show_page(target, remember=False)
        mini = self._ensure_mini()
        mini.start(state)
        Toast.show_message(self, "Sent to mini player", "picture-in-picture")

    def _restore_from_mini(self, state: dict) -> None:
        if not state:
            return
        kind = str(state.get("kind") or state.get("media", {}).get("kind") or "video")
        if self._mini is not None:
            try:
                self._mini.stop_playback()
            except Exception:
                pass
        if kind == "audio":
            self.audio_player.restore_playback(state)
            self._show_page("player_audio", remember=False)
        else:
            self.video_player.restore_playback(state)
            self._show_page("player_video", remember=False)

    def _on_mini_closed(self) -> None:
        log.debug("Mini player closed")

    # ---------------------------------------------------------------- fullscreen
    def _on_player_fullscreen(self, fullscreen: bool) -> None:
        if fullscreen:
            self._enter_fullscreen()
        else:
            self._exit_fullscreen()

    def _enter_fullscreen(self) -> None:
        if self._fullscreen_active:
            return
        self._fullscreen_active = True
        self._was_maximized = self.isMaximized()
        self.titlebar.hide()
        self.sidebar.hide()
        self.topbar.hide()
        self.showFullScreen()

    def _exit_fullscreen(self) -> None:
        if not self._fullscreen_active:
            return
        self._fullscreen_active = False
        self.showNormal()
        if self._was_maximized:
            self.showMaximized()
        self.titlebar.show()
        self.sidebar.show()
        self._update_chrome(self._current_key)

    # ------------------------------------------------------------------- window
    def toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self.titlebar.set_maximized(self.isMaximized())

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange:
            try:
                self.titlebar.set_maximized(self.isMaximized())
            except Exception:
                pass

    def _restore_window_state(self) -> None:
        width = int(self.config.get("window.width", 1440) or 1440)
        height = int(self.config.get("window.height", 900) or 900)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen else QRect(0, 0, 1366, 768)
        width = max(900, min(width, available.width()))
        height = max(620, min(height, available.height()))
        x = self.config.get("window.x", None)
        y = self.config.get("window.y", None)
        if isinstance(x, int) and isinstance(y, int):
            x = max(available.left(), min(int(x), available.right() - width))
            y = max(available.top(), min(int(y), available.bottom() - height))
            self.setGeometry(x, y, width, height)
        else:
            self.resize(width, height)
            self.move(
                available.center().x() - width // 2,
                available.top() + max(10, (available.height() - height) // 2),
            )

    def _save_window_state(self) -> None:
        try:
            geo = self.normalGeometry() if self.isMaximized() else self.geometry()
            self.config.set("window.width", int(geo.width()))
            self.config.set("window.height", int(geo.height()))
            self.config.set("window.x", int(geo.x()))
            self.config.set("window.y", int(geo.y()))
            self.config.set("window.maximized", bool(self.isMaximized()))
            self.config.set("window.last_page", self._current_key if self._current_key in NAV_KEYS else self._origin_key)
            self.config.set("window.sort", self._sort_key)
            self.config.set("window.sort_desc", bool(self._sort_desc))
            self.config.set("window.view_mode", self._view_mode)
            self.config.save()
        except Exception:
            log.debug("Could not persist window state", exc_info=True)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._pending_maximize:
            self._pending_maximize = False
            QTimer.singleShot(0, self.showMaximized)

    def start(self) -> None:
        """Called by the application once the window is visible."""
        self.refresh_library()
        if self.config.get("library.scan_on_startup") and self.manager is not None:
            QTimer.singleShot(500, self.manager.scan_all)

    def shutdown(self) -> None:
        if self._shut:
            return
        self._shut = True
        self._save_window_state()
        for widget in (self.video_player, self.audio_player, self.image_viewer, self.document_viewer):
            try:
                widget.shutdown()
            except Exception:
                log.debug("Viewer shutdown failed", exc_info=True)
        if self._mini is not None:
            try:
                self._mini.shutdown()
                self._mini.hide()
            except Exception:
                log.debug("Mini player shutdown failed", exc_info=True)
        if self.manager is not None:
            try:
                self.manager.shutdown()
            except Exception:
                log.debug("Media manager shutdown failed", exc_info=True)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.shutdown()
        super().closeEvent(event)

    # -------------------------------------------------------------------- theme
    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        try:
            apply_theme(
                app,
                str(self.config.get("theme.preset", "onyx")),
                str(self.config.get("theme.accent", "#00D6A3")),
                str(self.config.get("theme.density", "comfortable")),
                int(self.config.get("theme.corner_radius", 10) or 10),
                str(self.config.get("theme.font_family", "Inter")),
            )
        except Exception:
            log.exception("Theme reapply failed")

    # --------------------------------------------------------------- palette
    def _palette_commands(self) -> list[PaletteCommand]:
        pages = (
            ("home", "Home"),
            ("videos", "Videos"),
            ("music", "Music"),
            ("images", "Images"),
            ("documents", "Documents"),
            ("recently", "Recently Played"),
            ("favorites", "Favorites"),
            ("playlists", "Playlists"),
            ("downloads", "Imported"),
            ("settings", "Settings"),
        )
        commands = [
            PaletteCommand(title, "Go to page", icon_name, lambda k=key: self._show_page(k), "Pages")
            for key, title, icon_name in (
                (key, title, {
                    "home": "home",
                    "videos": "film",
                    "music": "music",
                    "images": "image",
                    "documents": "file-text",
                    "recently": "history",
                    "favorites": "heart",
                    "playlists": "list-music",
                    "downloads": "download",
                    "settings": "settings",
                }[key])
                for key, title in pages
            )
        ]
        commands.extend(
            [
                PaletteCommand("Add media folder", "Choose a folder to scan", "folder-plus", self.add_folder_dialog),
                PaletteCommand("Import files", "Copy files into the library", "download", self.import_dialog),
                PaletteCommand("Rescan library", "Refresh every folder", "refresh", self._scan_library),
                PaletteCommand("Open mini player", "Continue in a compact window", "picture-in-picture", self._mini_from_current),
                PaletteCommand("Toggle sidebar", "Collapse or expand navigation", "panel-left", self.sidebar.toggle_collapsed),
                PaletteCommand("Toggle fullscreen", "Immersive window mode", "maximize", self.toggle_maximize),
            ]
        )
        return commands

    def open_palette(self) -> None:
        if self._palette is None:
            self._palette = CommandPalette(self.config, self.db, self)
            self._palette.media_chosen.connect(self.open_media)
        self._palette.set_commands(self._palette_commands())
        self._palette.open_palette()

    # ---------------------------------------------------------------- drag/drop
    def _drop_paths(self, urls: Iterable[Any]) -> tuple[list[str], list[str]]:
        files: list[str] = []
        folders: list[str] = []
        for url in urls:
            try:
                if not url.isLocalFile():
                    continue
                path = normalize_path(url.toLocalFile())
            except Exception:
                continue
            if os.path.isdir(path):
                folders.append(path)
            elif os.path.isfile(path):
                files.append(path)
        return files, folders

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        files, folders = self._drop_paths(event.mimeData().urls())
        if not files and not folders:
            super().dropEvent(event)
            return
        if self.manager is not None:
            for folder in folders:
                self.manager.add_folder(folder, scan=True)
            if files:
                self.manager.import_files(files)
            if folders or files:
                Toast.show_message(
                    self,
                    f"Added {len(folders)} folder{'s' if len(folders) != 1 else ''} and "
                    f"{len(files)} file{'s' if len(files) != 1 else ''}",
                    "download",
                )
        event.acceptProposedAction()

    # ------------------------------------------------------------ native resize
    def nativeEvent(self, event_type, message):  # noqa: N802
        if sys.platform == "win32" and not self.isMaximized() and not self._fullscreen_active:
            try:
                if bytes(event_type) in {b"windows_generic_MSG", b"windows_dispatcher_MSG"}:
                    from ctypes import wintypes

                    msg = wintypes.MSG.from_address(int(message))
                    if msg.message == _WM_NCHITTEST:
                        code = self._hit_test()
                        if code:
                            return True, code
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

    def _hit_test(self) -> int:
        from PySide6.QtGui import QCursor

        pos = QCursor.pos()
        rect = self.frameGeometry()
        border = 7
        left = rect.left() <= pos.x() < rect.left() + border
        right = rect.right() - border < pos.x() <= rect.right()
        top = rect.top() <= pos.y() < rect.top() + border
        bottom = rect.bottom() - border < pos.y() <= rect.bottom()
        if top and left:
            return _HTTOPLEFT
        if top and right:
            return _HTTOPRIGHT
        if bottom and left:
            return _HTBOTTOMLEFT
        if bottom and right:
            return _HTBOTTOMRIGHT
        if left:
            return _HTLEFT
        if right:
            return _HTRIGHT
        if top:
            return _HTTOP
        if bottom:
            return _HTBOTTOM
        return 0
