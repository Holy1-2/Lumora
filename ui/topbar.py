"""Top application bar: search, sorting, view modes and quick actions."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from app.constants import SORT_OPTIONS
from app.icons import icon
from ui.widgets import IconButton, SearchInput, SegmentedControl


class TopBar(QFrame):
    back_requested = Signal()
    search_changed = Signal(str)
    view_mode_changed = Signal(str)
    sort_changed = Signal(str, bool)
    add_folder_requested = Signal()
    import_requested = Signal()
    palette_requested = Signal()
    scan_requested = Signal()
    refresh_requested = Signal()

    def __init__(self, config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.setObjectName("TopBar")
        self.setFixedHeight(62)
        self.setStyleSheet(
            "QFrame#TopBar{background:#000000;border-bottom:1px solid #101010;}"
        )
        self._sort = str(config.get("window.sort", "date_added") or "date_added")
        self._desc = bool(config.get("window.sort_desc", True))
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 11, 16, 11)
        layout.setSpacing(10)

        self.back_button = IconButton(
            "arrow-left", "Back", size=34, icon_size=17, object_name="IconButton", parent=self
        )
        self.back_button.clicked.connect(self.back_requested.emit)
        self.back_button.setVisible(False)
        layout.addWidget(self.back_button)

        self.title = QLabel("", self)
        self.title.setStyleSheet("color:#F2F2F2;font-size:16px;font-weight:650;letter-spacing:-0.2px;")
        layout.addWidget(self.title)
        self.subtitle = QLabel("", self)
        self.subtitle.setObjectName("Muted")
        self.subtitle.setStyleSheet("font-size:11px;padding-top:2px;")
        layout.addWidget(self.subtitle)
        layout.addSpacing(8)

        self.search = SearchInput("Search your library", self)
        self.search.setMinimumWidth(260)
        self.search.setMaximumWidth(440)
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search.textChanged.connect(self.search_changed.emit)
        layout.addWidget(self.search, 1)

        self.scan_label = QLabel("", self)
        self.scan_label.setObjectName("Accent")
        self.scan_label.setStyleSheet("font-size:10px;padding-right:2px;")
        self.scan_label.setVisible(False)
        layout.addWidget(self.scan_label)

        self.view_segment = SegmentedControl(
            [(value, "", icon_name) for value, icon_name in (("grid", "layout-grid"), ("list", "list"), ("compact", "rows"))],
            parent=self,
            compact=True,
        )
        self.view_segment.set_current(str(self.config.get("window.view_mode", "grid") or "grid"))
        self.view_segment.changed.connect(self.view_mode_changed.emit)
        layout.addWidget(self.view_segment)

        self.sort_button = QPushButton(self)
        self.sort_button.setObjectName("Secondary")
        self.sort_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sort_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.sort_button.setFixedHeight(30)
        self.sort_button.setIcon(icon("arrow-up-down", "#9A9A9A", 14))
        self.sort_button.setIconSize(QSize(14, 14))
        self.sort_button.clicked.connect(self._show_sort_menu)
        layout.addWidget(self.sort_button)

        self.refresh_button = IconButton(
            "refresh", "Rescan library", size=30, icon_size=15, object_name="IconButton", parent=self
        )
        self.refresh_button.clicked.connect(self.scan_requested.emit)
        layout.addWidget(self.refresh_button)

        self.import_button = QPushButton("Import", self)
        self.import_button.setObjectName("Secondary")
        self.import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_button.setFixedHeight(30)
        self.import_button.setIcon(icon("download", "#C8C8C8", 14))
        self.import_button.clicked.connect(self.import_requested.emit)
        layout.addWidget(self.import_button)

        self.add_button = QPushButton("Add folder", self)
        self.add_button.setObjectName("Primary")
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_button.setFixedHeight(30)
        self.add_button.setIcon(icon("folder-plus", "#001912", 14))
        self.add_button.clicked.connect(self.add_folder_requested.emit)
        layout.addWidget(self.add_button)

        self.palette_button = IconButton(
            "command", "Command palette (Ctrl+K)", size=30, icon_size=15, object_name="IconButton", parent=self
        )
        self.palette_button.clicked.connect(self.palette_requested.emit)
        layout.addWidget(self.palette_button)

        self._update_sort_text()

    # -------------------------------------------------------------------- API
    def set_context(self, title: str, subtitle: str = "", back: bool = False) -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))
        self.back_button.setVisible(bool(back))

    def set_library_actions_visible(self, visible: bool) -> None:
        for widget in (self.refresh_button, self.import_button, self.add_button, self.sort_button, self.view_segment):
            widget.setVisible(bool(visible))

    def set_search_visible(self, visible: bool) -> None:
        self.search.setVisible(bool(visible))

    def set_scanning(self, scanning: bool, label: str = "") -> None:
        self.scan_label.setVisible(bool(scanning))
        self.scan_label.setText(label or ("Scanning…" if scanning else ""))
        self.refresh_button.setEnabled(not scanning)

    def set_view_mode(self, mode: str) -> None:
        self.view_segment.set_current(mode)

    def set_sort(self, key: str, desc: bool) -> None:
        self._sort = key
        self._desc = bool(desc)
        self._update_sort_text()

    def _update_sort_text(self) -> None:
        labels = dict(SORT_OPTIONS)
        self.sort_button.setText(f"  {labels.get(self._sort, 'Date added')}")
        self.sort_button.setIcon(
            icon("arrow-down" if self._desc else "arrow-up", "#8A8A8A", 12)
        )

    def _show_sort_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#0C0C0C;border:1px solid #222;border-radius:8px;padding:4px;}"
            "QMenu::item{padding:6px 18px;border-radius:5px;color:#D8D8D8;}"
            "QMenu::item:selected{background:#16251F;color:#FFFFFF;}"
        )
        group = QActionGroup(menu)
        group.setExclusive(True)
        for key, label in SORT_OPTIONS:
            action = QAction(label, menu)
            action.setCheckable(True)
            action.setChecked(key == self._sort)
            action.triggered.connect(lambda _=False, k=key: self._choose_sort(k))
            group.addAction(action)
            menu.addAction(action)
        menu.addSeparator()
        direction = QAction("Descending", menu)
        direction.setCheckable(True)
        direction.setChecked(self._desc)
        direction.triggered.connect(self._toggle_direction)
        menu.addAction(direction)
        menu.exec(self.sort_button.mapToGlobal(self.sort_button.rect().bottomLeft()))

    def _choose_sort(self, key: str) -> None:
        self._sort = key
        self._update_sort_text()
        self.sort_changed.emit(self._sort, self._desc)

    def _toggle_direction(self, checked: bool) -> None:
        self._desc = bool(checked)
        self._update_sort_text()
        self.sort_changed.emit(self._sort, self._desc)
