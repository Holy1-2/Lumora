"""Ctrl+K command palette for navigation, media search and quick actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.icons import pixmap as icon_pixmap
from app.utils import clean_title, fuzzy_score, media_type_icon

RESULT_ROLE = Qt.ItemDataRole.UserRole + 1


@dataclass
class PaletteCommand:
    label: str
    hint: str = ""
    icon_name: str = "command"
    callback: Callable[[], None] | None = None
    section: str = "Actions"


class _PaletteRow(QWidget):
    def __init__(self, title: str, subtitle: str, icon_name: str, badge: str = "", parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(10)
        self.icon = QLabel(self)
        self.icon.setPixmap(icon_pixmap(icon_name, "#9A9A9A", 16))
        self.icon.setFixedSize(18, 18)
        layout.addWidget(self.icon)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        self.title = QLabel(title, self)
        self.title.setStyleSheet("color:#EDEDED;font-size:12px;background:transparent;")
        column.addWidget(self.title)
        if subtitle:
            self.subtitle = QLabel(subtitle, self)
            self.subtitle.setStyleSheet("color:#767676;font-size:10px;background:transparent;")
            column.addWidget(self.subtitle)
        layout.addLayout(column, 1)
        if badge:
            chip = QLabel(badge.upper(), self)
            chip.setStyleSheet(
                "color:#7E7E7E;font-size:9px;font-weight:700;background:#151515;"
                "border-radius:5px;padding:2px 6px;"
            )
            layout.addWidget(chip)


class CommandPalette(QDialog):
    media_chosen = Signal(dict)
    closed = Signal()

    def __init__(self, config, database=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.db = database
        self.setObjectName("CommandPalette")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.resize(620, 460)
        self._commands: list[PaletteCommand] = []
        self._results: list[tuple[str, Any]] = []
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panel = QFrame(self)
        self.panel.setObjectName("Palette")
        outer.addWidget(self.panel)

        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.setContentsMargins(4, 0, 4, 0)
        row.setSpacing(8)
        search_icon = QLabel(self.panel)
        search_icon.setPixmap(icon_pixmap("search", "#6E6E6E", 16))
        row.addWidget(search_icon)
        self.input = QLineEdit(self.panel)
        self.input.setObjectName("PaletteInput")
        self.input.setPlaceholderText("Search media, pages and actions…")
        self.input.setStyleSheet(
            "QLineEdit#PaletteInput{background:transparent;border:none;padding:6px 0;"
            "font-size:15px;color:#F0F0F0;}"
        )
        self.input.textChanged.connect(self._refresh)
        self.input.returnPressed.connect(self._activate_current)
        row.addWidget(self.input, 1)
        hint = QLabel("ESC", self.panel)
        hint.setStyleSheet(
            "color:#5E5E5E;font-size:9px;font-weight:700;background:#121212;"
            "border-radius:4px;padding:3px 6px;"
        )
        row.addWidget(hint)
        layout.addLayout(row)

        divider = QFrame(self.panel)
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#1B1B1B;")
        layout.addWidget(divider)

        self.list = QListWidget(self.panel)
        self.list.setObjectName("PaletteList")
        self.list.setFrameShape(QListWidget.Shape.NoFrame)
        self.list.setStyleSheet(
            "QListWidget#PaletteList{background:transparent;border:none;}"
            "QListWidget#PaletteList::item{background:transparent;border-radius:8px;}"
            "QListWidget#PaletteList::item:selected{background:#141B19;}"
        )
        self.list.itemActivated.connect(lambda _item: self._activate_current())
        layout.addWidget(self.list, 1)

        self.footer = QLabel("↑ ↓ navigate     ↵ open     Ctrl+K to close", self.panel)
        self.footer.setStyleSheet("color:#5A5A5A;font-size:10px;padding-left:6px;")
        layout.addWidget(self.footer)

    # ------------------------------------------------------------------ public
    def set_commands(self, commands: list[PaletteCommand]) -> None:
        self._commands = list(commands)

    def open_palette(self) -> None:
        self.input.clear()
        self._refresh("")
        self._center()
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def _center(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            rect = parent.window().geometry()
            self.move(rect.center().x() - self.width() // 2, max(rect.top() + 60, rect.center().y() - self.height() // 2))
        else:
            from PySide6.QtGui import QGuiApplication

            screen = QGuiApplication.primaryScreen()
            if screen:
                rect = screen.availableGeometry()
                self.move(rect.center().x() - self.width() // 2, rect.top() + 140)

    # ---------------------------------------------------------------- filtering
    def _refresh(self, text: str = "") -> None:
        query = text.strip()
        entries: list[tuple[int, PaletteCommand, dict | None]] = []
        for command in self._commands:
            score = fuzzy_score(query, f"{command.label} {command.hint}")
            if score >= 0:
                entries.append((score + (40 if command.section == "Pages" and query else 0), command, None))
        media_rows: list[dict] = []
        if self.db is not None and query:
            try:
                media_rows = self.db.search(query, limit=14)
            except Exception:
                media_rows = []
        for media in media_rows:
            title = str(media.get("title") or clean_title(media.get("name") or ""))
            score = fuzzy_score(query, f"{title} {media.get('artist','')} {media.get('path','')}")
            if score >= 0:
                entries.append((score, PaletteCommand(title, str(media.get("path") or ""), media_type_icon(str(media.get("kind") or "file")), section="Library"), media))
        entries.sort(key=lambda row: (-row[0], row[1].section, row[1].label.lower()))

        self.list.clear()
        self._results = []
        for _score, command, media in entries[:40]:
            item = QListWidgetItem(self.list)
            item.setSizeHint(QSize(0, 46 if command.hint else 38))
            badge = "MEDIA" if media is not None else command.section.upper()
            subtitle = command.hint
            if media is not None:
                subtitle = f"{badge} · {command.hint}" if command.hint else badge
                badge = str(media.get("kind") or "").upper()
            self.list.setItemWidget(item, _PaletteRow(command.label, subtitle, command.icon_name, badge))
            self._results.append(("media" if media is not None else "command", media or command))
            if media is not None:
                item.setData(RESULT_ROLE, media)
            else:
                item.setData(RESULT_ROLE, command)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.footer.setText(
            f"{len(entries)} result{'s' if len(entries) != 1 else ''}     ↑ ↓ navigate     ↵ open"
        )

    def _activate_current(self) -> None:
        item = self.list.currentItem()
        if item is None and self.list.count():
            item = self.list.item(0)
        if item is None:
            return
        payload = item.data(RESULT_ROLE)
        if isinstance(payload, PaletteCommand):
            self.hide()
            self.closed.emit()
            if payload.callback is not None:
                payload.callback()
        elif isinstance(payload, dict):
            self.hide()
            self.closed.emit()
            self.media_chosen.emit(dict(payload))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Down:
            self.list.setCurrentRow(min(self.list.currentRow() + 1, self.list.count() - 1))
            event.accept()
            return
        if event.key() == Qt.Key.Key_Up:
            self.list.setCurrentRow(max(self.list.currentRow() - 1, 0))
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.closed.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._activate_current()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
        painter.end()
        super().paintEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.input.setFocus()
