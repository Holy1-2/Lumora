"""Top-level pages hosted by the main window."""

from __future__ import annotations

__all__ = ["HomePage", "LibraryPage", "PlaylistsPage", "SettingsPage"]


def __getattr__(name: str):
    if name == "HomePage":
        from ui.pages.home import HomePage

        return HomePage
    if name == "LibraryPage":
        from ui.pages.library import LibraryPage

        return LibraryPage
    if name == "PlaylistsPage":
        from ui.pages.playlists import PlaylistsPage

        return PlaylistsPage
    if name == "SettingsPage":
        from ui.pages.settings import SettingsPage

        return SettingsPage
    raise AttributeError(name)
