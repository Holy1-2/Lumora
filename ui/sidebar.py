"""Collapsible navigation sidebar."""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import icon
from app.utils import format_size
from ui.widgets import HLine, IconButton, add_menu_action, make_menu

NAV_ITEMS = [
    ("home", "Home", "home"),
    ("videos", "Videos", "film"),
    ("music", "Music", "music"),
    ("images", "Images", "image"),
    ("documents", "Documents", "file-text"),
    ("recently", "Recently Played", "history"),
    ("favorites", "Favorites", "heart"),
    ("playlists", "Playlists", "list-music"),
    ("downloads", "Imported", "download"),
    ("settings", "Settings", "settings"),
]


class _NavButton(QPushButton):
    def __init__(self, key: str, label: str, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self._label = label
        self._icon_name = icon_name
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(38)
        self.setToolTip(label)
        self.setStyleSheet(
            "QPushButton#NavButton{background:transparent;border:none;border-radius:8px;"
            "text-align:left;padding:0 12px;color:#9A9A9A;font-size:12.5px;font-weight:500;}"
            "QPushButton#NavButton:hover{background:#101010;color:#E6E6E6;}"
            "QPushButton#NavButton:checked{background:#0F1B18;color:#F2F2F2;}"
        )
        self._apply_icon("#9A9A9A")

    def _apply_icon(self, color: str) -> None:
        self.setIcon(icon(self._icon_name, color, 17))
        self.setIconSize(QSize(17, 17))

    def set_collapsed(self, collapsed: bool) -> None:
        self.setText("" if collapsed else f"  {self._label}")
        self.setToolTip(self._label)
        color = "#00D6A3" if self.isChecked() else "#9A9A9A"
        self._apply_icon(color)

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        color = "#00D6A3" if checked else "#9A9A9A"
        self._apply_icon(color)


class _FolderRow(QPushButton):
    remove_requested = Signal(str)
    scan_requested = Signal(str)
    reveal_requested = Signal(str)

    def __init__(self, path: str, count: int = 0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self._name = os.path.basename(path.rstrip("\\/")) or path
        self._count = int(count)
        self.setObjectName("FolderRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(32)
        self.setToolTip(path)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setStyleSheet(
            "QPushButton#FolderRow{background:transparent;border:none;border-radius:7px;"
            "text-align:left;padding:0 10px;color:#8C8C8C;font-size:11.5px;}"
            "QPushButton#FolderRow:hover{background:#0E0E0E;color:#E0E0E0;}"
        )
        self.setText(f"  {self._name}")
        self.setIcon(icon("folder", "#6B6B6B", 14))
        self.setIconSize(QSize(14, 14))

    def _menu(self, point) -> None:
        menu = make_menu(self)
        add_menu_action(menu, "Rescan folder", lambda: self.scan_requested.emit(self.path), "refresh")
        add_menu_action(menu, "Show in Explorer", lambda: self.reveal_requested.emit(self.path), "folder-open")
        menu.addSeparator()
        add_menu_action(menu, "Remove folder", lambda: self.remove_requested.emit(self.path), "trash")
        menu.exec(self.mapToGlobal(point))


class Sidebar(QFrame):
    page_requested = Signal(str)
    folder_requested = Signal(str)
    add_folder_requested = Signal()
    folder_scan_requested = Signal(str)
    folder_remove_requested = Signal(str)
    folder_reveal_requested = Signal(str)
    collapsed_changed = Signal(bool)
    palette_requested = Signal()

    EXPANDED = 238
    COLLAPSED = 72

    def __init__(self, config, database=None, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.db = database
        self.manager = media_manager
        self.setObjectName("Sidebar")
        self.setStyleSheet(
            "QFrame#Sidebar{background:#050505;border-right:1px solid #121212;}"
        )
        self._collapsed = bool(config.get("window.sidebar_collapsed", False))
        self._buttons: dict[str, _NavButton] = {}
        self._folder_rows: list[_FolderRow] = []
        self.setFixedWidth(self.COLLAPSED if self._collapsed else self.EXPANDED)
        self._build_ui()
        self.refresh_folders()
        if self.manager is not None:
            self.manager.library_changed.connect(self.refresh_folders)

    # ---------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 12, 10, 10)
        root.setSpacing(6)

        brand = QHBoxLayout()
        brand.setContentsMargins(4, 2, 2, 10)
        brand.setSpacing(10)
        self.logo = QLabel(self)
        self.logo.setFixedSize(32, 32)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setStyleSheet(
            "background:#00D6A3;border-radius:9px;color:#001912;font-size:17px;font-weight:800;"
        )
        self.logo.setText("L")
        brand.addWidget(self.logo)
        self.brand_label = QLabel("Lumora", self)
        self.brand_label.setStyleSheet("color:#F2F2F2;font-size:16px;font-weight:700;letter-spacing:-0.3px;")
        brand.addWidget(self.brand_label)
        brand.addStretch(1)
        self.collapse_button = IconButton(
            "panel-left", "Collapse sidebar", size=28, icon_size=15, object_name="IconButton", parent=self
        )
        self.collapse_button.clicked.connect(self.toggle_collapsed)
        brand.addWidget(self.collapse_button)
        root.addLayout(brand)

        nav = QVBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(2)
        self._nav_section = QLabel("LIBRARY", self)
        self._nav_section.setStyleSheet(
            "color:#4E4E4E;font-size:9px;font-weight:700;letter-spacing:1.2px;padding:6px 12px 4px;"
        )
        nav.addWidget(self._nav_section)
        for key, label, icon_name in NAV_ITEMS:
            if key in {"recently", "favorites", "playlists", "downloads", "settings"} and key == "recently":
                line = HLine(self)
                line.setStyleSheet("background:#111111;max-height:1px;margin:8px 10px;")
                nav.addWidget(line)
            button = _NavButton(key, label, icon_name, self)
            button.clicked.connect(lambda _=False, k=key: self.page_requested.emit(k))
            nav.addWidget(button)
            self._buttons[key] = button
        root.addLayout(nav)

        self.folder_header = QWidget(self)
        folder_header = QHBoxLayout(self.folder_header)
        folder_header.setContentsMargins(10, 10, 4, 2)
        folder_header.setSpacing(4)
        self.folder_label = QLabel("FOLDERS", self.folder_header)
        self.folder_label.setStyleSheet(
            "color:#4E4E4E;font-size:9px;font-weight:700;letter-spacing:1.2px;"
        )
        folder_header.addWidget(self.folder_label, 1)
        self.add_folder_button = IconButton(
            "folder-plus", "Add media folder", size=24, icon_size=13, object_name="IconButton", parent=self.folder_header
        )
        self.add_folder_button.clicked.connect(self.add_folder_requested.emit)
        folder_header.addWidget(self.add_folder_button)
        root.addWidget(self.folder_header)

        self.folder_scroll = QScrollArea(self)
        self.folder_scroll.setWidgetResizable(True)
        self.folder_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.folder_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.folder_container = QWidget(self.folder_scroll)
        self.folder_container.setStyleSheet("background:transparent;")
        self.folder_layout = QVBoxLayout(self.folder_container)
        self.folder_layout.setContentsMargins(0, 0, 0, 0)
        self.folder_layout.setSpacing(1)
        self.folder_layout.addStretch(1)
        self.folder_scroll.setWidget(self.folder_container)
        root.addWidget(self.folder_scroll, 1)

        line = HLine(self)
        line.setStyleSheet("background:#121212;max-height:1px;")
        root.addWidget(line)

        bottom = QVBoxLayout()
        bottom.setContentsMargins(2, 6, 2, 0)
        bottom.setSpacing(2)
        self.palette_button = QPushButton("  Quick search", self)
        self.palette_button.setObjectName("Ghost")
        self.palette_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.palette_button.setFixedHeight(32)
        self.palette_button.setStyleSheet(
            "QPushButton{text-align:left;padding:0 10px;color:#6F6F6F;font-size:11.5px;}"
            "QPushButton:hover{background:#0F0F0F;color:#E0E0E0;border-radius:7px;}"
        )
        self.palette_button.setIcon(icon("search", "#5E5E5E", 14))
        self.palette_button.setIconSize(QSize(14, 14))
        self.palette_button.clicked.connect(self.palette_requested.emit)
        bottom.addWidget(self.palette_button)

        self.storage_label = QLabel("", self)
        self.storage_label.setStyleSheet("color:#4A4A4A;font-size:9.5px;padding:4px 10px;")
        bottom.addWidget(self.storage_label)
        root.addLayout(bottom)

        self._apply_collapsed(self._collapsed, first=True)

    # ------------------------------------------------------------------- state
    def set_active(self, key: str) -> None:
        for nav_key, button in self._buttons.items():
            button.blockSignals(True)
            button.setChecked(nav_key == key)
            button.blockSignals(False)

    def toggle_collapsed(self) -> None:
        self._apply_collapsed(not self._collapsed)
        try:
            self.config.set("window.sidebar_collapsed", self._collapsed)
        except Exception:
            pass
        self.collapsed_changed.emit(self._collapsed)

    def _apply_collapsed(self, collapsed: bool, first: bool = False) -> None:
        self._collapsed = bool(collapsed)
        width = self.COLLAPSED if self._collapsed else self.EXPANDED
        self.setFixedWidth(width)
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)
        self.brand_label.setVisible(not self._collapsed)
        self._nav_section.setVisible(not self._collapsed)
        self.folder_header.setVisible(not self._collapsed)
        self.folder_scroll.setVisible(not self._collapsed)
        self.palette_button.setText("" if self._collapsed else "  Quick search")
        self.palette_button.setToolTip("Command palette (Ctrl+K)")
        self.storage_label.setVisible(not self._collapsed)
        self.collapse_button.set_icon_name("panel-left" if not self._collapsed else "panel-left")
        self.logo.setFixedSize(32, 32)
        for button in self._buttons.values():
            button.set_collapsed(self._collapsed)
        if not first:
            for row in self._folder_rows:
                row.setVisible(not self._collapsed)

    # ---------------------------------------------------------------- folders
    def refresh_folders(self) -> None:
        for row in self._folder_rows:
            row.setParent(None)
            row.deleteLater()
        self._folder_rows.clear()
        summaries = []
        try:
            if self.db is not None:
                summaries = self.db.folder_summaries()
        except Exception:
            summaries = []
        if not summaries and self.manager is not None:
            try:
                summaries = self.manager.folder_summaries()
            except Exception:
                summaries = []
        for summary in summaries[:24]:
            path = str(summary.get("path") or "")
            if not path:
                continue
            row = _FolderRow(path, int(summary.get("count") or 0), self.folder_container)
            row.clicked.connect(lambda _=False, p=path: self.folder_requested.emit(p))
            row.scan_requested.connect(self.folder_scan_requested.emit)
            row.remove_requested.connect(self.folder_remove_requested.emit)
            row.reveal_requested.connect(self.folder_reveal_requested.emit)
            self.folder_layout.insertWidget(self.folder_layout.count() - 1, row)
            self._folder_rows.append(row)
            row.setVisible(not self._collapsed)
        if not summaries:
            empty = QLabel("No folders yet", self.folder_container)
            empty.setStyleSheet("color:#3E3E3E;font-size:10px;padding:2px 10px 6px;")
            self.folder_layout.insertWidget(self.folder_layout.count() - 1, empty)
            self._folder_rows.append(empty)  # type: ignore[arg-type]
        self._refresh_storage(summaries)

    def _refresh_storage(self, summaries: list[dict]) -> None:
        total = sum(int(row.get("count") or 0) for row in summaries)
        try:
            stats = self.db.stats() if self.db is not None else {}
        except Exception:
            stats = {}
        if stats:
            total = int(stats.get("total") or total)
            size = format_size(stats.get("size"))
            self.storage_label.setText(f"{total:,} items  ·  {size}")
        else:
            self.storage_label.setText(f"{total:,} items")
