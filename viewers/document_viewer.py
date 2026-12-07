"""Document reader for PDF, text, Markdown, DOCX and spreadsheets."""

from __future__ import annotations

import csv
import html
import logging
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut, QTextDocument
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.utils import clean_title, ext_label, format_size, open_path
from ui.widgets import ElidedLabel, IconButton, Toast

log = logging.getLogger(__name__)

TEXT_SUFFIXES = {".txt", ".log", ".md", ".markdown", ".rtf"}
DOCX_SUFFIXES = {".docx", ".doc"}
SHEET_SUFFIXES = {".xlsx", ".xls", ".csv"}
SUPPORTED_SUFFIXES = TEXT_SUFFIXES | DOCX_SUFFIXES | SHEET_SUFFIXES | {".pdf"}


class DocumentViewer(QWidget):
    back_requested = Signal()
    media_changed = Signal(object)
    favorite_toggled = Signal()

    def __init__(self, config, database=None, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DocumentViewer")
        self.setStyleSheet("QWidget#DocumentViewer{background:#000000;}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.config = config
        self.db = database
        self.media_manager = media_manager
        self._current: dict[str, Any] | None = None
        self._path = ""
        self._doc = None  # fitz document
        self._page = 0
        self._page_count = 0
        self._zoom = 1.0
        self._fit_width = bool(config.get("documents.width_fit", False))
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(120)
        self._render_timer.timeout.connect(self._render_pdf_page)
        self._build_ui()
        self._build_shortcuts()

    # -------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = QFrame(self)
        self.topbar.setObjectName("DocumentBar")
        self.topbar.setFixedHeight(56)
        self.topbar.setStyleSheet(
            "QFrame#DocumentBar{background:#040404;border-bottom:1px solid #141414;}"
        )
        bar = QHBoxLayout(self.topbar)
        bar.setContentsMargins(10, 8, 12, 8)
        bar.setSpacing(6)

        self.back_button = IconButton("arrow-left", "Back", size=34, icon_size=18, object_name="PlayerIcon", parent=self.topbar)
        self.back_button.clicked.connect(self.back_requested.emit)
        bar.addWidget(self.back_button)

        self.title_label = ElidedLabel("", self.topbar)
        self.title_label.setStyleSheet("color:#F0F0F0;font-size:14px;font-weight:600;")
        bar.addWidget(self.title_label, 1)

        self.page_label = QLabel("", self.topbar)
        self.page_label.setStyleSheet("color:#8A8A8A;font-size:11px;")
        bar.addWidget(self.page_label)

        self.prev_button = IconButton("chevron-left", "Previous page", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.prev_button.clicked.connect(self.previous_page)
        bar.addWidget(self.prev_button)

        self.next_button = IconButton("chevron-right", "Next page", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.next_button.clicked.connect(self.next_page)
        bar.addWidget(self.next_button)

        bar.addSpacing(6)
        self.zoom_out_button = IconButton("zoom-out", "Zoom out", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.zoom_out_button.clicked.connect(lambda: self.zoom_by(1 / 1.2))
        bar.addWidget(self.zoom_out_button)

        self.zoom_in_button = IconButton("zoom-in", "Zoom in", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.zoom_in_button.clicked.connect(lambda: self.zoom_by(1.2))
        bar.addWidget(self.zoom_in_button)

        self.fit_button = IconButton("scan", "Fit width", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.fit_button.setCheckable(True)
        self.fit_button.clicked.connect(self.toggle_fit_width)
        bar.addWidget(self.fit_button)

        self.zoom_label = QLabel("100%", self.topbar)
        self.zoom_label.setFixedWidth(52)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.zoom_label.setStyleSheet("color:#8A8A8A;font-size:11px;")
        bar.addWidget(self.zoom_label)

        self.favorite_button = IconButton("heart", "Favorite", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.favorite_button.setCheckable(True)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        bar.addWidget(self.favorite_button)

        self.open_button = IconButton("external-link", "Open in default app", size=32, icon_size=16, object_name="PlayerIcon", parent=self.topbar)
        self.open_button.clicked.connect(self._open_external)
        bar.addWidget(self.open_button)

        root.addWidget(self.topbar)

        self.stack = QStackedWidget(self)

        self.scroll = QScrollArea(self.stack)
        self.scroll.setObjectName("DocumentScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.scroll.setStyleSheet(
            "QScrollArea#DocumentScroll{background:#070707;border:none;}"
            "QScrollArea#DocumentScroll > QWidget > QWidget{background:#070707;}"
        )
        self.page_view = QLabel(self.scroll)
        self.page_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_view.setStyleSheet("background:#070707;")
        self.page_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.scroll.setWidget(self.page_view)
        self.stack.addWidget(self.scroll)

        self.text_view = QTextBrowser(self.stack)
        self.text_view.setObjectName("DocumentText")
        self.text_view.setOpenExternalLinks(True)
        self.text_view.setStyleSheet(
            "QTextBrowser#DocumentText{background:#080808;border:none;color:#DADADA;"
            "selection-background-color:#0A3B31;padding:28px 40px;}"
        )
        from app.theme import font as theme_font

        self.text_view.document().setDefaultFont(
            theme_font(14, 400, config_font(self.config))
        )
        self.stack.addWidget(self.text_view)

        root.addWidget(self.stack, 1)

        self.status = QFrame(self)
        self.status.setObjectName("DocumentFoot")
        self.status.setFixedHeight(34)
        self.status.setStyleSheet(
            "QFrame#DocumentFoot{background:#040404;border-top:1px solid #141414;}"
        )
        foot = QHBoxLayout(self.status)
        foot.setContentsMargins(14, 6, 14, 6)
        self.info_label = QLabel("", self.status)
        self.info_label.setStyleSheet("color:#6E6E6E;font-size:10px;")
        foot.addWidget(self.info_label, 1)
        self.hint_label = QLabel("", self.status)
        self.hint_label.setStyleSheet("color:#4E4E4E;font-size:10px;")
        foot.addWidget(self.hint_label)
        root.addWidget(self.status)

        self._set_pdf_controls(False)

    def _build_shortcuts(self) -> None:
        bindings = [
            ("Escape", self.back_requested.emit),
            ("PageDown", self.next_page),
            ("PageUp", self.previous_page),
            ("Right", self.next_page),
            ("Left", self.previous_page),
            ("+", lambda: self.zoom_by(1.2)),
            ("-", lambda: self.zoom_by(1 / 1.2)),
            ("0", self.toggle_fit_width),
        ]
        self._shortcuts = []
        for key, slot in bindings:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

    # ------------------------------------------------------------------ public
    def open_document(self, path: str) -> bool:
        path = os.path.abspath(str(path))
        if not os.path.exists(path):
            Toast.show_message(self, "Document not found.", "alert-circle")
            return False
        suffix = Path(path).suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            Toast.show_message(
                self,
                f"{suffix.lstrip('.').upper() or 'This'} files can't be previewed yet.",
                "file-text",
                4200,
            )
            return False
        self._close_document()
        self._path = path
        self._page = 0
        self._zoom = float(self.config.get("documents.zoom", 1.0) or 1.0)
        self.zoom_label.setText(f"{int(round(self._zoom * 100))}%")

        try:
            if suffix == ".pdf":
                ok = self._open_pdf(path)
            elif suffix in DOCX_SUFFIXES:
                ok = self._open_docx(path)
            elif suffix in SHEET_SUFFIXES:
                ok = self._open_sheet(path)
            else:
                ok = self._open_text(path)
        except Exception as exc:  # noqa: BLE001
            log.exception("Could not open document %s", path)
            self.stack.setCurrentWidget(self.text_view)
            self.text_view.setPlainText(
                f"{Path(path).name}\n\nThis document could not be opened.\n\n{exc}"
            )
            self._set_pdf_controls(False)
            ok = False

        if not ok and not self._doc:
            return False

        media = None
        if self.db is not None:
            try:
                media = self.db.media_by_path(path)
            except Exception:
                media = None
        media = dict(media or {})
        media.setdefault("path", path)
        media.setdefault("title", clean_title(Path(path).name))
        media.setdefault("kind", "document")
        self._current = media
        self.title_label.setText(str(media.get("title") or Path(path).name))
        self.favorite_button.blockSignals(True)
        self.favorite_button.setChecked(bool(media.get("favorite")))
        self.favorite_button.blockSignals(False)
        try:
            size = format_size(os.path.getsize(path))
        except OSError:
            size = "—"
        self.info_label.setText(f"{ext_label(path)}    ·    {size}    ·    {path}")
        self.media_changed.emit(media)
        return True

    def previous_page(self) -> None:
        if self._doc is None or self._page <= 0:
            return
        self._page -= 1
        self._render_pdf_page()

    def next_page(self) -> None:
        if self._doc is None or self._page >= self._page_count - 1:
            return
        self._page += 1
        self._render_pdf_page()

    def go_to_page(self, page: int) -> None:
        if self._doc is None:
            return
        self._page = max(0, min(int(page), max(0, self._page_count - 1)))
        self._render_pdf_page()

    def zoom_by(self, factor: float) -> None:
        self._zoom = max(0.35, min(6.0, self._zoom * factor))
        self.zoom_label.setText(f"{int(round(self._zoom * 100))}%")
        self._write_config("documents.zoom", round(self._zoom, 3))
        if self._doc is not None:
            self._render_timer.start()
        else:
            if factor >= 1:
                self.text_view.zoomIn(1)
            else:
                self.text_view.zoomOut(1)

    def toggle_fit_width(self) -> None:
        if self._doc is not None:
            self._fit_width = not self._fit_width
            self.fit_button.blockSignals(True)
            self.fit_button.setChecked(self._fit_width)
            self.fit_button.blockSignals(False)
            self._write_config("documents.width_fit", self._fit_width)
            self._render_pdf_page()
        else:
            self.text_view.setLineWrapMode(QTextBrowser.LineWrapMode.WidgetWidth)

    # ---------------------------------------------------------------- formats
    def _open_pdf(self, path: str) -> bool:
        import fitz  # PyMuPDF

        doc = fitz.open(path)
        if doc.page_count <= 0:
            doc.close()
            Toast.show_message(self, "This PDF has no pages.", "file-text")
            return False
        self._doc = doc
        self._page_count = doc.page_count
        self.stack.setCurrentWidget(self.scroll)
        self._set_pdf_controls(True)
        self.fit_button.blockSignals(True)
        self.fit_button.setChecked(self._fit_width)
        self.fit_button.blockSignals(False)
        self._render_pdf_page()
        self.hint_label.setText("PageUp / PageDown to turn pages · +/- to zoom")
        return True

    def _render_pdf_page(self) -> None:
        if self._doc is None:
            return
        try:
            page = self._doc.load_page(self._page)
            zoom = self._zoom
            if self._fit_width:
                available = max(200, self.scroll.viewport().width() - 56)
                zoom = max(0.35, min(6.0, available / max(1.0, page.rect.width)))
                self._zoom = zoom
                self.zoom_label.setText(f"{int(round(zoom * 100))}%")
            matrix = __import__("fitz").Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            image = QPixmap()
            image.loadFromData(pix.tobytes("png"), "PNG")
            if not image.isNull():
                self.page_view.setPixmap(image)
                self.page_view.resize(image.size())
            self.page_label.setText(f"Page {self._page + 1} / {self._page_count}")
            self.prev_button.setEnabled(self._page > 0)
            self.next_button.setEnabled(self._page < self._page_count - 1)
        except Exception:
            log.exception("PDF page render failed")

    def _open_text(self, path: str) -> bool:
        suffix = Path(path).suffix.lower()
        text = _read_text(path)
        if suffix in {".md", ".markdown"}:
            document = QTextDocument()
            document.setMarkdown(text)
            self.text_view.setDocument(document)
        else:
            self.text_view.setPlainText(text)
        self.stack.setCurrentWidget(self.text_view)
        self._set_pdf_controls(False)
        self.page_label.setText("")
        self.hint_label.setText("Ctrl + scroll to zoom · select text to copy")
        return True

    def _open_docx(self, path: str) -> bool:
        try:
            import docx
        except ImportError:
            Toast.show_message(self, "python-docx is required to read Word documents.", "alert-circle", 5000)
            return False
        document = docx.Document(path)
        parts: list[str] = []
        for paragraph in document.paragraphs:
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name or "").lower()
            if style.startswith("title"):
                parts.append(f"<h1>{html.escape(text)}</h1>")
            elif style.startswith("heading 1"):
                parts.append(f"<h2>{html.escape(text)}</h2>")
            elif style.startswith("heading"):
                parts.append(f"<h3>{html.escape(text)}</h3>")
            else:
                parts.append(f"<p>{html.escape(text)}</p>")
        for table in document.tables:
            rows = []
            for row in table.rows:
                cells = "".join(f"<td>{html.escape(cell.text.strip())}</td>" for cell in row.cells)
                rows.append(f"<tr>{cells}</tr>")
            parts.append(f"<table>{''.join(rows)}</table>")
        self.text_view.setHtml(
            "<style>body{color:#DADADA;font-size:14px;line-height:1.65;}"
            "h1,h2,h3{color:#F2F2F2;font-weight:600;}"
            "table{border-collapse:collapse;margin:12px 0;}"
            "td,th{border:1px solid #2A2A2A;padding:6px 10px;}</style>"
            + "".join(parts)
        )
        self.stack.setCurrentWidget(self.text_view)
        self._set_pdf_controls(False)
        self.hint_label.setText("Scanned and formatted from the Word document")
        return True

    def _open_sheet(self, path: str) -> bool:
        suffix = Path(path).suffix.lower()
        sections: list[str] = []
        if suffix == ".csv":
            with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as handle:
                rows = list(csv.reader(handle))
            sections.append(_table_html("CSV", rows))
        else:
            try:
                import openpyxl
            except ImportError:
                Toast.show_message(self, "openpyxl is required to read spreadsheets.", "alert-circle", 5000)
                return False
            workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                for sheet in workbook.worksheets[:8]:
                    rows = []
                    for row in sheet.iter_rows(values_only=True):
                        rows.append(["" if cell is None else str(cell) for cell in row])
                        if len(rows) >= 400:
                            break
                    sections.append(_table_html(sheet.title, rows))
            finally:
                workbook.close()
        self.text_view.setHtml(
            "<style>body{color:#DADADA;font-size:12px;}"
            "h2{color:#F0F0F0;font-size:14px;margin-top:22px;}"
            "table{border-collapse:collapse;margin:8px 0 18px;}"
            "td,th{border:1px solid #262626;padding:4px 8px;white-space:nowrap;}"
            "th{background:#111111;color:#E8E8E8;}</style>" + "".join(sections)
        )
        self.stack.setCurrentWidget(self.text_view)
        self._set_pdf_controls(False)
        self.hint_label.setText("Sheets are shown up to 400 rows each")
        return True

    # ---------------------------------------------------------------- helpers
    def _set_pdf_controls(self, enabled: bool) -> None:
        for widget in (self.prev_button, self.next_button):
            widget.setEnabled(bool(enabled))
        self.fit_button.setVisible(bool(enabled))
        self.page_label.setVisible(bool(enabled))
        if not enabled:
            self._page = 0
            self._page_count = 0
            self.page_view.clear()
            self.page_label.setText("")

    def _close_document(self) -> None:
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
        self._doc = None
        self._page_count = 0
        self.page_view.clear()
        self.text_view.clear()

    def _toggle_favorite(self) -> None:
        if not self._current:
            return
        media_id = int(self._current.get("id") or 0)
        if media_id <= 0 and self.media_manager is not None:
            row = self.media_manager.ensure_media(str(self._current.get("path") or ""))
            if row:
                media_id = int(row.get("id") or 0)
                self._current["id"] = media_id
        if media_id <= 0:
            Toast.show_message(self, "This document is not in your library yet.", "info")
            return
        try:
            favorite = (
                self.media_manager.toggle_favorite(media_id)
                if self.media_manager is not None
                else self.db.toggle_favorite(media_id)
            )
        except Exception:
            log.exception("Favorite toggle failed")
            return
        self._current["favorite"] = 1 if favorite else 0
        self.favorite_button.blockSignals(True)
        self.favorite_button.setChecked(bool(favorite))
        self.favorite_button.blockSignals(False)
        self.favorite_toggled.emit()
        Toast.show_message(self, "Added to favorites" if favorite else "Removed from favorites", "heart")

    def _open_external(self) -> None:
        if self._path and not open_path(self._path):
            Toast.show_message(self, "Could not open the file externally.", "alert-circle")

    def _write_config(self, key: str, value: Any) -> None:
        try:
            self.config.set(key, value)
        except Exception:
            log.debug("Could not persist %s", key, exc_info=True)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._doc is not None and self._fit_width:
            self._render_timer.start()

    def shutdown(self) -> None:
        self._close_document()


def config_font(config) -> str:
    return str(config.get("theme.font_family", "Segoe UI") or "Segoe UI")


def _read_text(path: str) -> str:
    encodings = ["utf-8-sig", "utf-16", "cp1252", "latin-1"]
    raw = Path(path).read_bytes()
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _table_html(title: str, rows: list[list[str]]) -> str:
    if not rows:
        return f"<h2>{html.escape(title)}</h2><p>This sheet is empty.</p>"
    width = max((len(row) for row in rows[:50]), default=0)
    out = [f"<h2>{html.escape(title)}</h2><table>"]
    for index, row in enumerate(rows):
        padded = list(row) + [""] * max(0, width - len(row))
        tag = "th" if index == 0 else "td"
        out.append("<tr>" + "".join(f"<{tag}>{html.escape(value)}</{tag}>" for value in padded) + "</tr>")
    out.append("</table>")
    return "".join(out)
