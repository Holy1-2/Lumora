"""Home dashboard with continue-watching, recents, favorites and folders."""

from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import pixmap
from app.utils import format_size
from ui.cards import MediaRail
from ui.widgets import EmptyState, SectionHeader

METRICS = [
    ("video", "Videos", "film"),
    ("audio", "Music", "music"),
    ("image", "Images", "image"),
    ("document", "Documents", "file-text"),
]


class _MetricCard(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, label: str, icon_name: str, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(88)
        self.setStyleSheet(
            "QFrame#Card{background:#080808;border:1px solid #141414;border-radius:10px;}"
            "QFrame#Card:hover{background:#0D0D0D;border-color:#232323;}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        badge = QLabel(self)
        badge.setFixedSize(36, 36)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet("background:#0E1A17;border-radius:9px;")
        badge.setPixmap(pixmap(icon_name, "#00D6A3", 18))
        layout.addWidget(badge)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        self.value = QLabel("0", self)
        self.value.setStyleSheet("color:#F2F2F2;font-size:22px;font-weight:700;letter-spacing:-0.6px;")
        text.addWidget(self.value)
        caption = QLabel(label, self)
        caption.setStyleSheet("color:#6E6E6E;font-size:10.5px;")
        text.addWidget(caption)
        layout.addLayout(text, 1)

    def set_value(self, value: int) -> None:
        self.value.setText(f"{int(value):,}")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)


class _FolderCard(QPushButton):
    def __init__(self, path: str, count: int, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(228, 66)
        self.setStyleSheet(
            "QPushButton{background:#080808;border:1px solid #141414;border-radius:9px;"
            "text-align:left;padding:0 12px;}"
            "QPushButton:hover{background:#0D0D0D;border-color:#242424;}"
        )
        name = os.path.basename(path.rstrip("\\/")) or path
        self.setText(f"\n\n  {name}")
        self.setIcon(pixmap("folder", "#00D6A3", 20))
        self.setIconSize(QSize(20, 20))
        self.setToolTip(path)


class HomePage(QWidget):
    media_activated = Signal(dict)
    play_requested = Signal(dict)
    section_requested = Signal(str)
    folder_requested = Signal(str)
    add_folder_requested = Signal()
    import_requested = Signal()
    favorite_requested = Signal(dict)
    remove_requested = Signal(dict)
    reveal_requested = Signal(dict)

    def __init__(self, config, database, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageSurface")
        self.config = config
        self.db = database
        self.manager = media_manager
        self._rails: dict[str, tuple[SectionHeader, MediaRail]] = {}
        self._metrics: dict[str, _MetricCard] = {}
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:#000000;border:none;}")
        self.content = QWidget(self.scroll)
        self.content.setStyleSheet("background:#000000;")
        self.layout_ = QVBoxLayout(self.content)
        self.layout_.setContentsMargins(30, 26, 30, 34)
        self.layout_.setSpacing(18)
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll)

        self.greeting = QLabel("", self.content)
        self.greeting.setObjectName("PageTitle")
        self.layout_.addWidget(self.greeting)
        self.subtitle = QLabel("", self.content)
        self.subtitle.setObjectName("PageSubtitle")
        self.layout_.addWidget(self.subtitle)
        self.layout_.addSpacing(4)

        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        for key, label, icon_name in METRICS:
            card = _MetricCard(key, label, icon_name, self.content)
            card.clicked.connect(lambda k=key: self.section_requested.emit(k))
            metrics.addWidget(card)
            self._metrics[key] = card
        self.layout_.addLayout(metrics)

        self.empty = EmptyState(
            "folder-plus",
            "Your library is waiting",
            "Add a folder of videos, music, images or documents, or import individual files. "
            "Lumora scans in the background and remembers where you stopped.",
            "Add media folder",
            self.content,
        )
        self.empty.action.connect(self.add_folder_requested.emit)
        self.layout_.addWidget(self.empty)

        self.rails_box = QWidget(self.content)
        rails_layout = QVBoxLayout(self.rails_box)
        rails_layout.setContentsMargins(0, 0, 0, 0)
        rails_layout.setSpacing(22)
        for key, title, subtitle in (
            ("continue", "Continue watching", "Pick up exactly where you left off"),
            ("recent", "Recently played", "Your latest sessions"),
            ("added", "Recently added", "New files in your library"),
            ("favorites", "Favorites", "Saved for later"),
        ):
            header = SectionHeader(title, subtitle, parent=self.rails_box)
            header.view_all.connect(lambda k=key: self.section_requested.emit(k))
            rail = MediaRail(self.manager, self.rails_box)
            self._wire_rail(rail)
            rails_layout.addWidget(header)
            rails_layout.addWidget(rail)
            self._rails[key] = (header, rail)
        self.layout_.addWidget(self.rails_box)

        self.folder_header = SectionHeader(
            "Folders", "Media locations on this device", action_text="Add folder", parent=self.content
        )
        self.folder_header.view_all.connect(self.add_folder_requested.emit)
        self.layout_.addWidget(self.folder_header)
        self.folder_box = QWidget(self.content)
        self.folder_grid = QGridLayout(self.folder_box)
        self.folder_grid.setContentsMargins(0, 0, 0, 0)
        self.folder_grid.setHorizontalSpacing(10)
        self.folder_grid.setVerticalSpacing(10)
        self.layout_.addWidget(self.folder_box)

        self.layout_.addStretch(1)

    def _wire_rail(self, rail: MediaRail) -> None:
        rail.activated_media.connect(self.media_activated.emit)
        rail.play_requested.connect(self.play_requested.emit)
        rail.favorite_requested.connect(self.favorite_requested.emit)
        rail.remove_requested.connect(self.remove_requested.emit)
        rail.reveal_requested.connect(self.reveal_requested.emit)

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        hour = datetime.now().hour
        greeting = "Good morning" if hour < 12 else ("Good afternoon" if hour < 18 else "Good evening")
        self.greeting.setText(greeting)
        try:
            stats = self.db.stats() if self.db is not None else {}
        except Exception:
            stats = {}
        total = int(stats.get("total") or 0)
        size = format_size(stats.get("size"))
        by_kind = stats.get("by_kind") or {}
        for key, card in self._metrics.items():
            card.set_value(int(by_kind.get(key) or 0))
        self.subtitle.setText(
            f"{total:,} items in your library  ·  {size}  ·  {int(stats.get('favorites') or 0):,} favorites"
            if total
            else "Add your first folder to begin."
        )
        self.empty.setVisible(total == 0)
        self.rails_box.setVisible(total > 0)

        if total == 0:
            self.folder_header.setVisible(False)
            self.folder_box.setVisible(False)
            self._refresh_folders([])
            return

        data = {
            "continue": self._safe(lambda: self.db.continue_watching(14), []),
            "recent": self._safe(lambda: self.db.recently_played(14), []),
            "added": self._safe(lambda: self.db.recently_added(14), []),
            "favorites": self._safe(lambda: self.db.favorites(14), []),
        }
        for key, (_header, rail) in self._rails.items():
            rows = data.get(key) or []
            rail.set_media(rows)
            _header.setVisible(bool(rows))
        summaries = self._safe(lambda: self.db.folder_summaries(), [])
        self._refresh_folders(summaries)

    def _safe(self, fn, fallback):
        try:
            return fn()
        except Exception:
            return fallback

    def _refresh_folders(self, summaries: list[dict]) -> None:
        while self.folder_grid.count():
            item = self.folder_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        shortcuts = [row for row in summaries if str(row.get("path") or "")]
        self.folder_header.setVisible(bool(shortcuts))
        self.folder_box.setVisible(bool(shortcuts))
        for index, row in enumerate(shortcuts[:8]):
            path = str(row.get("path") or "")
            card = _FolderCard(path, int(row.get("count") or 0), self.folder_box)
            card.clicked.connect(lambda _=False, p=path: self.folder_requested.emit(p))
            self.folder_grid.addWidget(card, index // 4, index % 4)
