"""Media grid/list rendering used by the library and dashboard pages."""

from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from app.icons import pixmap as icon_pixmap
from app.theme import font
from app.utils import (
    ext_label,
    format_duration,
    format_size,
    kind_for_path,
    media_type_icon,
    path_key,
    relative_time,
)
from ui.widgets import add_menu_action, make_menu, menu_separator

MEDIA_ROLE = Qt.ItemDataRole.UserRole + 1
KIND_COLORS = {
    "video": "#00D6A3",
    "audio": "#6FA8FF",
    "image": "#E7B65A",
    "document": "#C08BFF",
}


class MediaDelegate(QStyledItemDelegate):
    """Draws a consistent card in grid, list and compact modes."""

    GRID = (236, 214)
    LIST = (760, 72)
    COMPACT = (760, 48)

    def __init__(self, view: "MediaListView") -> None:
        super().__init__(view)
        self.view = view
        self._thumbs: dict[str, QPixmap] = {}
        self.mode = "grid"

    def set_thumb(self, path: str, pixmap: QPixmap) -> None:
        self._thumbs[path_key(path)] = pixmap
        self.view.viewport().update()

    def thumb(self, path: str) -> QPixmap | None:
        return self._thumbs.get(path_key(path))

    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in {"grid", "list", "compact"} else "grid"
        self.view.setViewMode(
            QListWidget.ViewMode.IconMode if self.mode == "grid" else QListWidget.ViewMode.ListMode
        )
        if self.mode == "grid":
            self.view.setGridSize(QSize(*self.GRID))
        elif self.mode == "list":
            self.view.setGridSize(QSize(*self.LIST))
        else:
            self.view.setGridSize(QSize(*self.COMPACT))
        self.view.doItemsLayout()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        if self.mode == "grid":
            return QSize(*self.GRID)
        return QSize(*self.LIST) if self.mode == "list" else QSize(*self.COMPACT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        media = index.data(MEDIA_ROLE) or {}
        if not media:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        rect = QRectF(option.rect).adjusted(4, 4, -4, -4)

        if self.mode == "grid":
            self._paint_grid(painter, rect, media, selected, hovered)
        else:
            self._paint_row(painter, rect, media, selected, hovered, self.mode == "compact")
        painter.restore()

    # ------------------------------------------------------------------ cards
    def _card_bg(self, selected: bool, hovered: bool) -> QColor:
        if selected:
            return QColor("#141B19")
        if hovered:
            return QColor("#101010")
        return QColor("#0A0A0A")

    def _paint_grid(self, painter: QPainter, rect: QRectF, media: dict, selected: bool, hovered: bool) -> None:
        kind = str(media.get("kind") or kind_for_path(media.get("path", "")) or "")
        if kind in {"video", "image"}:
            self._paint_poster(painter, rect, media, selected, hovered)
            return

        radius = 12.0
        painter.setPen(QPen(QColor("#00D6A3") if selected else QColor("#1A1A1A"), 1.2 if selected else 1.0))
        painter.setBrush(self._card_bg(selected, hovered))
        painter.drawRoundedRect(rect, radius, radius)

        thumb_rect = QRectF(rect.x() + 8, rect.y() + 8, rect.width() - 16, rect.height() - 62)
        self._paint_thumb(painter, thumb_rect, media)

        title = str(media.get("title") or media.get("name") or "Untitled")
        text_rect = QRectF(rect.x() + 12, thumb_rect.bottom() + 10, rect.width() - 24, 20)
        painter.setPen(QColor("#EDEDED"))
        painter.setFont(font(12, 600))
        metrics = QFontMetrics(font(12, 600))
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(text_rect.width())),
        )

        sub = self._subtitle(media)
        painter.setPen(QColor("#767676"))
        painter.setFont(font(10, 400))
        sub_rect = QRectF(text_rect.x(), text_rect.bottom() + 1, text_rect.width() - 12, 16)
        metrics = QFontMetrics(font(10, 400))
        painter.drawText(
            sub_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(sub, Qt.TextElideMode.ElideRight, int(sub_rect.width())),
        )

        if media.get("favorite"):
            heart = icon_pixmap("heart", "#00D6A3", 13)
            painter.drawPixmap(
                QPoint(int(rect.right() - 22), int(rect.bottom() - 25)),
                heart,
            )

    def _paint_poster(self, painter: QPainter, rect: QRectF, media: dict, selected: bool, hovered: bool) -> None:
        """Full-bleed cover card used for video and image libraries.

        The thumbnail fills the whole card and a vertical gradient keeps the
        title and metadata readable over bright artwork.
        """
        radius = 12.0
        path = str(media.get("path") or "")
        kind = str(media.get("kind") or kind_for_path(path) or "video")
        color = QColor(KIND_COLORS.get(kind, "#00D6A3"))

        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)
        painter.fillRect(rect, QColor("#0B0B0B"))

        thumb = self.thumb(path) or self.view.thumbnail(path)
        if thumb is not None and not thumb.isNull():
            scaled = thumb.scaled(
                rect.size().toSize(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            source = QRect(
                max(0, (scaled.width() - int(rect.width())) // 2),
                max(0, (scaled.height() - int(rect.height())) // 2),
                min(scaled.width(), int(rect.width())),
                min(scaled.height(), int(rect.height())),
            )
            painter.drawPixmap(rect.toRect(), scaled, source)
        else:
            tint = QColor(color)
            tint.setAlpha(22)
            painter.fillRect(rect, tint)
            badge = icon_pixmap(media_type_icon(kind), color.name(), 30)
            painter.drawPixmap(
                QPoint(
                    int(rect.center().x() - badge.width() / 2),
                    int(rect.center().y() - badge.height() / 2),
                ),
                badge,
            )
        painter.restore()

        # Dark overlay: transparent at the top, near-black under the text.
        painter.save()
        painter.setClipPath(clip)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0.0, QColor(0, 0, 0, 0))
        gradient.setColorAt(0.42, QColor(0, 0, 0, 26))
        gradient.setColorAt(0.72, QColor(0, 0, 0, 154))
        gradient.setColorAt(1.0, QColor(0, 0, 0, 234))
        painter.fillRect(rect, gradient)
        if hovered and not selected:
            painter.fillRect(rect, QColor(255, 255, 255, 8))
        painter.restore()

        painter.save()
        painter.setClipPath(clip)

        duration = float(media.get("duration") or 0.0)
        if duration > 0:
            text = format_duration(duration)
            label_font = font(9, 600)
            metrics = QFontMetrics(label_font)
            width = metrics.horizontalAdvance(text)
            pill = QRectF(rect.right() - width - 22, rect.y() + 10, width + 12, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 170))
            painter.drawRoundedRect(pill, 6, 6)
            painter.setPen(QColor("#F2F2F2"))
            painter.setFont(label_font)
            painter.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), text)

        if media.get("favorite"):
            heart = icon_pixmap("heart", "#00D6A3", 13)
            painter.drawPixmap(QPoint(int(rect.x() + 12), int(rect.y() + 13)), heart)

        if hovered:
            glyph = "play" if kind == "video" else "expand"
            side = 44.0
            circle = QRectF(
                rect.center().x() - side / 2,
                rect.center().y() - side / 2 - 6,
                side,
                side,
            )
            painter.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawEllipse(circle)
            glyph_pix = icon_pixmap(glyph, "#FFFFFF", 18)
            painter.drawPixmap(
                QPoint(
                    int(circle.center().x() - glyph_pix.width() / 2),
                    int(circle.center().y() - glyph_pix.height() / 2),
                ),
                glyph_pix,
            )

        title = str(media.get("title") or media.get("name") or "Untitled")
        title_font = font(12, 600)
        title_rect = QRectF(rect.x() + 14, rect.bottom() - 50, rect.width() - 28, 19)
        painter.setFont(title_font)
        painter.setPen(QColor("#F7F7F7"))
        title_metrics = QFontMetrics(title_font)
        painter.drawText(
            title_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            title_metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(title_rect.width())),
        )

        sub = self._subtitle(media)
        sub_font = font(10, 400)
        sub_rect = QRectF(rect.x() + 14, rect.bottom() - 28, rect.width() - 28, 15)
        painter.setFont(sub_font)
        painter.setPen(QColor(196, 196, 196, 220))
        sub_metrics = QFontMetrics(sub_font)
        painter.drawText(
            sub_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            sub_metrics.elidedText(sub, Qt.TextElideMode.ElideRight, int(sub_rect.width())),
        )

        duration_total = float(media.get("duration") or 0.0)
        resume = float(media.get("resume_position") or 0.0)
        if duration_total > 0 and 0.01 < resume / duration_total < 0.98:
            ratio = max(0.0, min(1.0, resume / duration_total))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#00D6A3"))
            painter.drawRect(QRectF(rect.x(), rect.bottom() - 3, rect.width() * ratio, 3))

        painter.restore()

        painter.save()
        painter.setPen(
            QPen(
                QColor("#00D6A3") if selected else QColor(255, 255, 255, 26),
                1.5 if selected else 1.0,
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, radius, radius)
        painter.restore()

    def _paint_row(self, painter: QPainter, rect: QRectF, media: dict, selected: bool, hovered: bool, compact: bool) -> None:
        radius = 9.0
        painter.setPen(QPen(QColor("#00D6A3") if selected else QColor("#161616"), 1.0))
        painter.setBrush(self._card_bg(selected, hovered))
        painter.drawRoundedRect(rect, radius, radius)

        thumb_w = 56 if compact else 84
        thumb_rect = QRectF(rect.x() + 8, rect.y() + (8 if not compact else 5), thumb_w, rect.height() - (16 if not compact else 10))
        self._paint_thumb(painter, thumb_rect, media, radius=6.0)

        text_x = thumb_rect.right() + (12 if not compact else 10)
        title = str(media.get("title") or media.get("name") or "Untitled")
        painter.setPen(QColor("#EDEDED"))
        title_font = font(12 if compact else 13, 600)
        painter.setFont(title_font)
        metrics = QFontMetrics(title_font)
        title_rect = QRectF(text_x, rect.y() + (7 if compact else 12), rect.width() - (text_x - rect.x()) - 150, 18 if compact else 20)
        painter.drawText(
            title_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(title_rect.width())),
        )

        sub = self._subtitle(media)
        painter.setPen(QColor("#757575"))
        painter.setFont(font(10))
        metrics = QFontMetrics(font(10))
        sub_rect = QRectF(text_x, title_rect.bottom() + 2, title_rect.width(), 15)
        painter.drawText(
            sub_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(sub, Qt.TextElideMode.ElideRight, int(sub_rect.width())),
        )

        right = rect.right() - 14
        if media.get("favorite"):
            painter.drawPixmap(QPoint(int(right - 12), int(rect.center().y() - 7)), icon_pixmap("heart", "#00D6A3", 13))
            right -= 24
        duration = float(media.get("duration") or 0.0)
        if duration > 0:
            text = format_duration(duration)
            painter.setPen(QColor("#6E6E6E"))
            painter.setFont(font(10, 500))
            metrics = QFontMetrics(font(10, 500))
            width = metrics.horizontalAdvance(text)
            painter.drawText(
                QRectF(right - width, rect.y(), width, rect.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
            right -= width + 16
        kind = str(media.get("kind") or kind_for_path(media.get("path", "")) or "")
        badge = ext_label(media.get("path", "")) if kind != "document" else "DOC"
        if badge:
            badge_rect = QRectF(right - 38, rect.center().y() - 8, 38, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#161616"))
            painter.drawRoundedRect(badge_rect, 4, 4)
            painter.setPen(QColor("#8A8A8A"))
            painter.setFont(font(8, 700))
            painter.drawText(badge_rect, int(Qt.AlignmentFlag.AlignCenter), badge[:4])

    def _paint_thumb(self, painter: QPainter, rect: QRectF, media: dict, radius: float = 8.0) -> None:
        path = str(media.get("path") or "")
        kind = str(media.get("kind") or kind_for_path(path) or "video")
        color = QColor(KIND_COLORS.get(kind, "#00D6A3"))
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)
        painter.fillRect(rect, QColor("#0E0E0E"))

        thumb = self.thumb(path) or self.view.thumbnail(path)
        if thumb is not None and not thumb.isNull():
            scaled = thumb.scaled(
                rect.size().toSize(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            source = QRect(
                max(0, (scaled.width() - int(rect.width())) // 2),
                max(0, (scaled.height() - int(rect.height())) // 2),
                min(scaled.width(), int(rect.width())),
                min(scaled.height(), int(rect.height())),
            )
            painter.drawPixmap(rect.toRect(), scaled, source)
        else:
            gradient = QColor(color)
            gradient.setAlpha(20)
            painter.fillRect(rect, gradient)
            badge = icon_pixmap(media_type_icon(kind), color.name(), 26)
            painter.drawPixmap(
                QPoint(
                    int(rect.center().x() - badge.width() / 2),
                    int(rect.center().y() - badge.height() / 2),
                ),
                badge,
            )
        # Bottom scrim for duration/kind overlays.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 90))
        painter.drawRect(QRectF(rect.x(), rect.bottom() - 20, rect.width(), 20))
        painter.restore()

        duration = float(media.get("duration") or 0.0)
        if duration > 0 and kind in {"video", "audio"}:
            text = format_duration(duration)
            painter.setPen(QColor("#F0F0F0"))
            painter.setFont(font(9, 600))
            metrics = QFontMetrics(font(9, 600))
            width = metrics.horizontalAdvance(text)
            painter.drawText(
                QRectF(rect.right() - width - 8, rect.bottom() - 19, width, 16),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
        painter.setPen(QColor(color))
        painter.setFont(font(8, 700))
        painter.drawText(
            QRectF(rect.x() + 8, rect.bottom() - 19, 60, 16),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            kind.upper(),
        )

        duration_total = float(media.get("duration") or 0.0)
        resume = float(media.get("resume_position") or 0.0)
        if duration_total > 0 and 0.01 < resume / duration_total < 0.98:
            ratio = max(0.0, min(1.0, resume / duration_total))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#00D6A3"))
            painter.drawRect(QRectF(rect.x(), rect.bottom() - 3, rect.width() * ratio, 3))

    def _subtitle(self, media: dict) -> str:
        kind = str(media.get("kind") or "")
        if kind == "audio":
            artist = str(media.get("artist") or "").strip()
            album = str(media.get("album") or "").strip()
            if artist and album:
                return f"{artist} · {album}"
            return artist or album or "Audio"
        if kind == "document":
            pages = int(media.get("page_count") or 0)
            return f"{ext_label(media.get('path', ''))}" + (f" · {pages} pages" if pages else "")
        last = media.get("last_played_at") or 0
        if last:
            return f"{ext_label(media.get('path', ''))} · {relative_time(last)}"
        size = format_size(media.get("size"))
        return f"{ext_label(media.get('path', ''))} · {size}" if size != "—" else ext_label(media.get("path", ""))


class MediaListView(QListWidget):
    activated_media = Signal(dict)
    play_requested = Signal(dict)
    favorite_requested = Signal(dict)
    remove_requested = Signal(dict)
    reveal_requested = Signal(dict)
    selection_changed = Signal(object)

    def __init__(self, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = media_manager
        self.setObjectName("MediaListView")
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(2)
        self.setFrameShape(QListWidget.Shape.NoFrame)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)
        self.itemActivated.connect(self._on_activated)
        self.itemDoubleClicked.connect(self._on_activated)
        self.itemClicked.connect(self._on_clicked)
        self.itemSelectionChanged.connect(self._emit_selection)

        self.delegate = MediaDelegate(self)
        self.setItemDelegate(self.delegate)
        self._mode = "grid"
        self._thumbs: dict[str, QPixmap] = {}
        self.set_view_mode("grid")
        if media_manager is not None:
            try:
                media_manager.thumbnails.ready.connect(self._on_thumb)
            except Exception:
                pass

    # ------------------------------------------------------------------ data
    def set_media(self, media: Iterable[dict], *, keep_scroll: bool = False) -> None:
        scroll = self.verticalScrollBar().value() if keep_scroll else 0
        current_path = str((self.current_media() or {}).get("path") or "")
        self.blockSignals(True)
        self.clear()
        for item_media in media:
            if not item_media:
                continue
            item = QListWidgetItem(self)
            item.setData(MEDIA_ROLE, dict(item_media))
            item.setToolTip(str(item_media.get("path") or ""))
            self.addItem(item)
            if self.manager is not None:
                try:
                    cached = self.manager.thumbnails.cached(item_media)
                    if cached is not None:
                        self.delegate.set_thumb(str(item_media.get("path") or ""), cached)
                    else:
                        self.manager.thumbnails.request(dict(item_media))
                except Exception:
                    pass
        self.blockSignals(False)
        if current_path:
            self.select_path(current_path)
        if keep_scroll:
            self.verticalScrollBar().setValue(scroll)
        self.viewport().update()

    def current_media(self) -> dict | None:
        item = self.currentItem()
        return dict(item.data(MEDIA_ROLE)) if item is not None else None

    def media_items(self) -> list[dict]:
        result = []
        for index in range(self.count()):
            data = self.item(index).data(MEDIA_ROLE)
            if data:
                result.append(dict(data))
        return result

    def select_path(self, path: str) -> None:
        key = path_key(path)
        for index in range(self.count()):
            item = self.item(index)
            data = item.data(MEDIA_ROLE) or {}
            if path_key(str(data.get("path") or "")) == key:
                self.setCurrentItem(item)
                return

    def set_view_mode(self, mode: str) -> None:
        self._mode = mode if mode in {"grid", "list", "compact"} else "grid"
        self.delegate.set_mode(self._mode)
        if self._mode == "grid":
            self.setIconSize(QSize(220, 140))
            self.setSpacing(4)
        else:
            self.setIconSize(QSize(1, 1))
            self.setSpacing(1)

    def thumbnail(self, path: str) -> QPixmap | None:
        return self._thumbs.get(path_key(path))

    # --------------------------------------------------------------- internal
    def _on_thumb(self, media_id: int, path: str, pixmap: QPixmap) -> None:
        self._thumbs[path_key(path)] = pixmap
        self.delegate.set_thumb(path, pixmap)

    def _on_activated(self, item: QListWidgetItem) -> None:
        data = item.data(MEDIA_ROLE)
        if data:
            self.activated_media.emit(dict(data))

    def _on_clicked(self, item: QListWidgetItem) -> None:
        self._emit_selection()

    def _emit_selection(self) -> None:
        self.selection_changed.emit(self.current_media())

    def _show_menu(self, point: QPoint) -> None:
        item = self.itemAt(point)
        if item is None:
            return
        self.setCurrentItem(item)
        media = dict(item.data(MEDIA_ROLE) or {})
        if not media:
            return
        menu = make_menu(self)
        add_menu_action(menu, "Open", lambda: self.activated_media.emit(media), "play")
        add_menu_action(menu, "Play", lambda: self.play_requested.emit(media), "monitor-play")
        add_menu_action(
            menu,
            "Remove from favorites" if media.get("favorite") else "Add to favorites",
            lambda: self.favorite_requested.emit(media),
            "heart",
        )
        menu_separator(menu)
        add_menu_action(menu, "Show in Explorer", lambda: self.reveal_requested.emit(media), "folder-open")
        add_menu_action(menu, "Remove from library", lambda: self.remove_requested.emit(media), "trash")
        menu.exec(self.viewport().mapToGlobal(point))


class MediaRail(MediaListView):
    """Horizontal strip of full-size media cards for the home dashboard."""

    def __init__(self, media_manager=None, parent: QWidget | None = None) -> None:
        super().__init__(media_manager, parent)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFixedHeight(216)
        self.set_view_mode("grid")

    def set_media(self, media: Iterable[dict], *, keep_scroll: bool = False) -> None:
        super().set_media(media, keep_scroll=keep_scroll)
        self.setVisible(self.count() > 0)
