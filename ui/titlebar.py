"""Frameless window title bar."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from app.constants import APP_NAME, APP_TAGLINE
from app.icons import icon, logo_pixmap
from ui.widgets import WindowButton


class TitleBar(QFrame):
    minimize_requested = Signal()
    maximize_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(36)
        self.setStyleSheet(
            "QFrame#TitleBar{background:#030303;border-bottom:1px solid #0E0E0E;}"
        )
        self._drag_pos: QPoint | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 0, 0)
        layout.setSpacing(8)

        self.dot = QLabel(self)
        self.dot.setFixedSize(16, 16)
        self.dot.setStyleSheet("background:transparent;border:none;")
        self.dot.setPixmap(logo_pixmap(16))
        layout.addWidget(self.dot)

        self.title = QLabel(APP_NAME, self)
        self.title.setStyleSheet("color:#A8A8A8;font-size:11.5px;font-weight:600;")
        layout.addWidget(self.title)

        self.tagline = QLabel(APP_TAGLINE, self)
        self.tagline.setStyleSheet("color:#4E4E4E;font-size:10px;")
        layout.addWidget(self.tagline)
        layout.addStretch(1)

        self.minimize_button = WindowButton("minus", "Minimize", parent=self)
        self.minimize_button.clicked.connect(self.minimize_requested.emit)
        layout.addWidget(self.minimize_button)

        self.maximize_button = WindowButton("maximize", "Maximize", parent=self)
        self.maximize_button.clicked.connect(self.maximize_requested.emit)
        layout.addWidget(self.maximize_button)

        self.close_button = WindowButton("x", "Close", close=True, parent=self)
        self.close_button.clicked.connect(self.close_requested.emit)
        layout.addWidget(self.close_button)

    def set_maximized(self, maximized: bool) -> None:
        self.maximize_button.setIcon(icon("restore" if maximized else "maximize", "#B0B0B0", 14))
        self.maximize_button.setToolTip("Restore" if maximized else "Maximize")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            window = self.window()
            if window.isMaximized():
                self._drag_pos = None
                return
            window.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.maximize_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
