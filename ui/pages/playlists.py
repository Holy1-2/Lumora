"""Playlist browser with create, rename, delete and membership editing."""

from __future__ import annotations


from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.icons import icon
from app.utils import clean_title, kind_for_path, media_type_icon
from ui.cards import MediaListView
from ui.widgets import EmptyState, HLine, IconButton, SearchInput, Toast

PLAYLIST_ROLE = Qt.ItemDataRole.UserRole + 10


class _AddMediaDialog(QDialog):
    def __init__(self, database, playlist_name: str, parent=None) -> None:
        super().__init__(parent)
        self.db = database
        self.setWindowTitle(f"Add to {playlist_name}")
        self.setObjectName("Dialog")
        self.resize(620, 540)
        self.setStyleSheet("QDialog{background:#080808;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title = QLabel(f"Add media to “{playlist_name}”", self)
        title.setStyleSheet("color:#F2F2F2;font-size:16px;font-weight:650;")
        layout.addWidget(title)
        self.search = SearchInput("Filter your library", self)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.list = QListWidget(self)
        self.list.setStyleSheet(
            "QListWidget{background:#0B0B0B;border:1px solid #1B1B1B;border-radius:8px;padding:4px;}"
            "QListWidget::item{padding:6px 8px;border-radius:5px;color:#CFCFCF;}"
            "QListWidget::item:selected{background:#16251F;color:#FFFFFF;}"
            "QListWidget::item:hover{background:#121212;}"
        )
        self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        layout.addWidget(self.list, 1)

        try:
            self._rows = database.list_media(limit=2000, sort="name", desc=False)
        except Exception:
            self._rows = []
        for media in self._rows:
            kind = str(media.get("kind") or kind_for_path(media.get("path", "")) or "file")
            item = QListWidgetItem(f"{media.get('title') or clean_title(media.get('name') or '')}")
            item.setIcon(icon(media_type_icon(kind), "#8A8A8A", 15))
            item.setData(PLAYLIST_ROLE, dict(media))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel", self)
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        add = QPushButton("Add selected", self)
        add.setObjectName("Primary")
        add.clicked.connect(self.accept)
        buttons.addWidget(add)
        layout.addLayout(buttons)

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for index in range(self.list.count()):
            item = self.list.item(index)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def selected_ids(self) -> list[int]:
        result = []
        for index in range(self.list.count()):
            item = self.list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                media = item.data(PLAYLIST_ROLE) or {}
                media_id = int(media.get("id") or 0)
                if media_id:
                    result.append(media_id)
        return result


class PlaylistsPage(QWidget):
    media_activated = Signal(dict)
    play_requested = Signal(dict)
    play_queue_requested = Signal(list, int)
    favorite_requested = Signal(dict)
    reveal_requested = Signal(dict)

    def __init__(self, config, database, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageSurface")
        self.config = config
        self.db = database
        self.manager = media_manager
        self._playlists: list[dict] = []
        self._current_id: int | None = None
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.side = QFrame(self)
        self.side.setObjectName("PlaylistSide")
        self.side.setFixedWidth(286)
        self.side.setStyleSheet(
            "QFrame#PlaylistSide{background:#050505;border-right:1px solid #121212;}"
        )
        side = QVBoxLayout(self.side)
        side.setContentsMargins(18, 22, 14, 16)
        side.setSpacing(10)
        header = QHBoxLayout()
        title = QLabel("Playlists", self.side)
        title.setObjectName("PageTitle")
        title.setStyleSheet("font-size:20px;")
        header.addWidget(title, 1)
        self.new_button = IconButton("plus", "New playlist", size=30, icon_size=15, object_name="IconButton", parent=self.side)
        self.new_button.clicked.connect(self._create_playlist)
        header.addWidget(self.new_button)
        side.addLayout(header)
        side.addWidget(HLine(self.side))

        self.playlist_list = QListWidget(self.side)
        self.playlist_list.setStyleSheet(
            "QListWidget{background:transparent;border:none;}"
            "QListWidget::item{border-radius:8px;padding:8px 10px;color:#B8B8B8;}"
            "QListWidget::item:hover{background:#101010;}"
            "QListWidget::item:selected{background:#12201C;color:#FFFFFF;}"
        )
        self.playlist_list.currentItemChanged.connect(self._on_select)
        side.addWidget(self.playlist_list, 1)
        root.addWidget(self.side)

        body = QWidget(self)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(26, 22, 26, 20)
        body_layout.setSpacing(12)

        head = QHBoxLayout()
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.title = QLabel("Playlists", body)
        self.title.setObjectName("PageTitle")
        column.addWidget(self.title)
        self.subtitle = QLabel("Build queues for a mood, a series or an evening.", body)
        self.subtitle.setObjectName("PageSubtitle")
        column.addWidget(self.subtitle)
        head.addLayout(column, 1)

        self.play_all_button = QPushButton("Play all", body)
        self.play_all_button.setObjectName("Primary")
        self.play_all_button.setIcon(icon("play", "#001912", 14))
        self.play_all_button.clicked.connect(self._play_all)
        head.addWidget(self.play_all_button)

        self.add_button = QPushButton("Add media", body)
        self.add_button.setObjectName("Secondary")
        self.add_button.setIcon(icon("plus", "#C8C8C8", 14))
        self.add_button.clicked.connect(self._add_media)
        head.addWidget(self.add_button)

        self.rename_button = IconButton("pen", "Rename playlist", size=30, icon_size=15, object_name="IconButton", parent=body)
        self.rename_button.clicked.connect(self._rename_playlist)
        head.addWidget(self.rename_button)

        self.delete_button = IconButton("trash", "Delete playlist", size=30, icon_size=15, object_name="IconButton", parent=body)
        self.delete_button.clicked.connect(self._delete_playlist)
        head.addWidget(self.delete_button)
        body_layout.addLayout(head)

        self.list = MediaListView(self.manager, body)
        self.list.activated_media.connect(self.media_activated.emit)
        self.list.play_requested.connect(self.play_requested.emit)
        self.list.favorite_requested.connect(self.favorite_requested.emit)
        self.list.remove_requested.connect(self._remove_item)
        self.list.reveal_requested.connect(self.reveal_requested.emit)
        body_layout.addWidget(self.list, 1)

        self.empty = EmptyState(
            "list-music",
            "No playlist selected",
            "Create a playlist, then add films, episodes or tracks to it.",
            "New playlist",
            body,
        )
        self.empty.action.connect(self._create_playlist)
        body_layout.addWidget(self.empty, 1)
        root.addWidget(body, 1)

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        try:
            self._playlists = self.db.list_playlists()
        except Exception:
            self._playlists = []
        self.playlist_list.blockSignals(True)
        self.playlist_list.clear()
        for playlist in self._playlists:
            item = QListWidgetItem(
                f"{playlist.get('name') or 'Playlist'}\n{int(playlist.get('count') or 0)} items"
            )
            item.setData(Qt.ItemDataRole.UserRole, int(playlist.get("id") or 0))
            item.setSizeHint(QSize(0, 48))
            self.playlist_list.addItem(item)
        self.playlist_list.blockSignals(False)
        if self._playlists:
            target = 0
            for index, playlist in enumerate(self._playlists):
                if int(playlist.get("id") or 0) == self._current_id:
                    target = index
                    break
            self.playlist_list.setCurrentRow(target)
            self._on_select(self.playlist_list.item(target))
        else:
            self._show_playlist(None)

    def _on_select(self, item: QListWidgetItem | None, _previous=None) -> None:
        if item is None:
            self._show_playlist(None)
            return
        playlist_id = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        playlist = next((p for p in self._playlists if int(p.get("id") or 0) == playlist_id), None)
        self._show_playlist(playlist)

    def _show_playlist(self, playlist: dict | None) -> None:
        if not playlist:
            self._current_id = None
            self.title.setText("Playlists")
            self.subtitle.setText("Build queues for a mood, a series or an evening.")
            self.list.setVisible(False)
            self.empty.setVisible(True)
            self.play_all_button.setEnabled(False)
            self.add_button.setEnabled(False)
            self.rename_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            return
        self._current_id = int(playlist.get("id") or 0)
        self.title.setText(str(playlist.get("name") or "Playlist"))
        self.play_all_button.setEnabled(True)
        self.add_button.setEnabled(True)
        self.rename_button.setEnabled(True)
        self.delete_button.setEnabled(True)
        try:
            rows = self.db.playlist_media(self._current_id)
        except Exception:
            rows = []
        self.subtitle.setText(f"{len(rows)} items · ready to play")
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        if rows:
            self.list.set_media(rows)
        else:
            self.list.set_media([])

    # --------------------------------------------------------------- actions
    def _create_playlist(self) -> None:
        name, ok = QInputDialog.getText(self, "New playlist", "Playlist name")
        if not ok or not name.strip():
            return
        try:
            playlist_id = self.db.create_playlist(name.strip())
        except Exception:
            Toast.show_message(self, "Could not create the playlist.", "alert-circle")
            return
        self._current_id = int(playlist_id or 0)
        self.refresh()
        Toast.show_message(self, "Playlist created", "list-music")

    def _rename_playlist(self) -> None:
        if not self._current_id:
            return
        current = next((p for p in self._playlists if int(p.get("id") or 0) == self._current_id), None)
        name, ok = QInputDialog.getText(
            self, "Rename playlist", "Playlist name", text=str((current or {}).get("name") or "")
        )
        if not ok or not name.strip():
            return
        try:
            self.db.rename_playlist(self._current_id, name.strip())
        except Exception:
            Toast.show_message(self, "Could not rename the playlist.", "alert-circle")
            return
        self.refresh()

    def _delete_playlist(self) -> None:
        if not self._current_id:
            return
        if QMessageBox.question(
            self,
            "Delete playlist",
            "Delete this playlist? The media files stay in your library.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.db.delete_playlist(self._current_id)
        except Exception:
            Toast.show_message(self, "Could not delete the playlist.", "alert-circle")
            return
        self._current_id = None
        self.refresh()

    def _add_media(self) -> None:
        if not self._current_id:
            return
        playlist = next((p for p in self._playlists if int(p.get("id") or 0) == self._current_id), None)
        dialog = _AddMediaDialog(self.db, str((playlist or {}).get("name") or "playlist"), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        ids = dialog.selected_ids()
        if not ids:
            return
        added = 0
        for media_id in ids:
            try:
                self.db.add_to_playlist(self._current_id, media_id)
                added += 1
            except Exception:
                pass
        Toast.show_message(self, f"Added {added} item{'s' if added != 1 else ''}", "plus")
        self.refresh()

    def _remove_item(self, media: dict) -> None:
        if not self._current_id:
            return
        media_id = int(media.get("id") or 0)
        if media_id <= 0:
            return
        try:
            self.db.remove_from_playlist(self._current_id, media_id)
        except Exception:
            Toast.show_message(self, "Could not remove the item.", "alert-circle")
            return
        self.refresh()

    def _play_all(self) -> None:
        if not self._current_id:
            return
        try:
            rows = self.db.playlist_media(self._current_id)
        except Exception:
            rows = []
        if rows:
            self.play_queue_requested.emit(rows, 0)

    def shutdown(self) -> None:
        pass
