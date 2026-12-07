"""End-to-end smoke test of the assembled application shell (offscreen)."""

from __future__ import annotations


import pytest

from app.config_manager import ConfigManager
from app.database import Database
from library.media_manager import MediaManager
from ui.main_window import MainWindow

PAGES = (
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


@pytest.fixture()
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("LUMORA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LUMORA_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("LUMORA_DB", str(tmp_path / "library.db"))

    config = ConfigManager(tmp_path / "config.json")
    database = Database(tmp_path / "library.db")
    manager = MediaManager(database, config)
    window = MainWindow(config, database, manager)
    window.resize(1366, 768)
    window.show()
    window.start()
    qapp.processEvents()
    yield window
    window.shutdown()
    database.close()


def test_all_pages_exist_and_navigate(qapp, window):
    assert set(PAGES) <= set(window.pages)
    for key in PAGES:
        window._show_page(key)
        qapp.processEvents()
        assert window.stack.currentWidget() is window.pages[key]
        assert window._current_key == key


def test_chrome_hides_for_player_and_viewers(qapp, window):
    window._show_page("player_video")
    qapp.processEvents()
    assert window.topbar.isVisible() is False

    window._show_page("home")
    qapp.processEvents()
    assert window.topbar.isVisible() is True


def test_command_palette_opens(qapp, window):
    window.open_palette()
    qapp.processEvents()
    assert window._palette is not None
    assert window._palette.list.count() > 0
    window._palette.hide()


def test_view_mode_and_sort_propagate(qapp, window):
    window._apply_view_mode("list")
    window._apply_sort("name", False)
    qapp.processEvents()
    page = window.library_pages["videos"]
    assert page._view_mode == "list"
    assert page._sort == "name"
    assert page._desc is False


def test_drag_drop_path_helpers(window, tmp_path):
    from PySide6.QtCore import QUrl

    folder = tmp_path / "Media"
    folder.mkdir()
    media = folder / "clip.mp4"
    media.write_bytes(b"x")
    urls = [QUrl.fromLocalFile(str(folder)), QUrl.fromLocalFile(str(media))]
    files, folders = window._drop_paths(urls)
    assert str(media) in files
    assert str(folder) in folders
