"""Kind-specific library page with search, sort, view modes and sections."""

from __future__ import annotations


from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.constants import KIND_PLURAL
from app.icons import pixmap
from app.utils import short_path
from ui.cards import MediaListView
from ui.widgets import EmptyState, Pill, Toast

EMPTY_COPY = {
    "video": ("film", "No videos yet", "Add a folder of films or episodes, or import a video file."),
    "audio": ("music", "No music yet", "Add a folder of albums or import individual tracks."),
    "image": ("image", "No images yet", "Add a folder of photos or import individual images."),
    "document": ("file-text", "No documents yet", "Add a folder of PDFs, notes or spreadsheets."),
    "all": ("layout-grid", "Nothing here yet", "Add a media folder or import files to populate this view."),
}


class LibraryPage(QWidget):
    media_activated = Signal(dict)
    play_requested = Signal(dict)
    favorite_requested = Signal(dict)
    remove_requested = Signal(dict)
    reveal_requested = Signal(dict)
    add_folder_requested = Signal()
    import_requested = Signal()
    count_changed = Signal(int)

    def __init__(self, config, database, media_manager=None, kind: str = "video", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageSurface")
        self.config = config
        self.db = database
        self.manager = media_manager
        self.kind = kind
        self.section = "library"
        self.folder: str | None = None
        self._query = ""
        self._sort = str(config.get("window.sort", "date_added") or "date_added")
        self._desc = bool(config.get("window.sort_desc", True))
        self._view_mode = str(config.get("window.view_mode", "grid") or "grid")
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(160)
        self._debounce.timeout.connect(self.reload)
        self._rows: list[dict] = []
        self._build_ui()
        self.reload()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 20)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 0)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        self.title = QLabel("", self)
        self.title.setObjectName("PageTitle")
        column.addWidget(self.title)
        self.subtitle = QLabel("", self)
        self.subtitle.setObjectName("PageSubtitle")
        column.addWidget(self.subtitle)
        header.addLayout(column, 1)
        self.count_pill = Pill("0", accent=True, parent=self)
        self.count_pill.setFixedHeight(24)
        header.addWidget(self.count_pill)
        root.addLayout(header)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        self.list = MediaListView(self.manager, self)
        self.list.set_view_mode(self._view_mode)
        self.list.activated_media.connect(self.media_activated.emit)
        self.list.play_requested.connect(self.play_requested.emit)
        self.list.favorite_requested.connect(self._toggle_favorite)
        self.list.remove_requested.connect(self._remove_media)
        self.list.reveal_requested.connect(self.reveal_requested.emit)
        self.stack.addWidget(self.list)

        self.empty = EmptyState(
            EMPTY_COPY.get(self.kind, EMPTY_COPY["video"])[0],
            EMPTY_COPY.get(self.kind, EMPTY_COPY["video"])[1],
            EMPTY_COPY.get(self.kind, EMPTY_COPY["video"])[2],
            "Add media folder",
            self,
        )
        self.empty.action.connect(self.add_folder_requested.emit)
        self.stack.addWidget(self.empty)

    # ------------------------------------------------------------------ config
    def set_query(self, text: str) -> None:
        self._query = text
        self._debounce.start()

    def set_sort(self, key: str, desc: bool) -> None:
        self._sort = key
        self._desc = bool(desc)
        self.reload()

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        self.list.set_view_mode(mode)

    def set_kind(self, kind: str) -> None:
        if kind == self.kind:
            return
        self.kind = kind
        empty = EMPTY_COPY.get(kind, EMPTY_COPY["video"])
        self.empty.icon_label.setPixmap(pixmap(empty[0], "#3B3B3B", 30))
        self.empty.title_label.setText(empty[1])
        self.empty.description_label.setText(empty[2])
        self.folder = None
        self.section = "library"
        self.reload()

    def show_section(self, section: str, *, kind: str | None = None, folder: str | None = None) -> None:
        if kind:
            self.set_kind(kind)
        self.section = section
        self.folder = folder if section == "folder" else None
        self.reload()

    # -------------------------------------------------------------------- data
    def reload(self) -> None:
        if self._debounce.isActive():
            self._debounce.stop()
        query = self._query.strip()
        try:
            rows = self._query_rows(query)
        except Exception:
            rows = []
        self._rows = rows
        self.list.set_media(rows, keep_scroll=True)
        self.count_pill.setText(f"{len(rows):,}")
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.stack.setCurrentWidget(self.list if rows else self.empty)
        self._refresh_heading(query)
        self.count_changed.emit(len(rows))

    def _kinds(self) -> list[str] | None:
        return None if self.kind == "all" else [self.kind]

    def _query_rows(self, query: str) -> list[dict]:
        kinds = self._kinds()
        if self.section == "favorites":
            return self.db.list_media(kinds=kinds, favorite=True, query=query, sort=self._sort, desc=self._desc)
        if self.section == "recently":
            return self.db.list_media(
                kinds=kinds, query=query, sort="date_played", desc=True, played_only=True
            )
        if self.section == "imported":
            rows = self.db.imported(limit=1000)
            if kinds:
                rows = [row for row in rows if row.get("kind") in kinds]
            if query:
                needle = query.lower()
                rows = [row for row in rows if needle in str(row.get("title") or row.get("name") or "").lower()]
            return rows
        if self.section == "folder" and self.folder:
            return self.db.list_media(
                kinds=kinds, query=query, folder=self.folder, sort=self._sort, desc=self._desc
            )
        return self.db.list_media(kinds=kinds, query=query, sort=self._sort, desc=self._desc)

    def _refresh_heading(self, query: str) -> None:
        label = KIND_PLURAL.get(self.kind, "Library")
        section_labels = {
            "favorites": f"Favorite {label}" if self.kind != "all" else "Favorites",
            "recently": f"Recently played {label.lower()}" if self.kind != "all" else "Recently played",
            "imported": f"Imported {label.lower()}" if self.kind != "all" else "Imported files",
            "folder": f"{label} in this folder" if self.kind != "all" else "This folder",
        }
        if self.section == "folder" and self.folder:
            title = short_path(self.folder, 2)
            subtitle = self.folder
        else:
            title = section_labels.get(self.section, label)
            subtitle = {
                "favorites": "Everything you have saved",
                "recently": "Most recently played first",
                "imported": "Files added through Import",
                "library": f"All {label.lower()} in your library" if self.kind != "all" else "Everything in your library",
            }.get(self.section, "")
        if query:
            subtitle = f'Results for "{query}"'
        self.title.setText(title)
        self.subtitle.setText(subtitle)

    # ----------------------------------------------------------------- actions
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
            Toast.show_message(self, "Could not update favorite.", "alert-circle")
            return
        Toast.show_message(self, "Added to favorites" if favorite else "Removed from favorites", "heart")
        self.reload()

    def _remove_media(self, media: dict) -> None:
        media_id = int(media.get("id") or 0)
        if media_id <= 0:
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
        self.reload()

    def rows(self) -> list[dict]:
        return list(self._rows)
