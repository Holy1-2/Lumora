"""Background thumbnail generation with disk + memory caching."""

from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import subprocess
import tempfile
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage, QPixmap

from app.database import Database
from app.paths import thumbnails_dir
from app.utils import clean_title, ext_label, path_key
from library.metadata import extract_cover_bytes, ffmpeg_binary, fitz

log = logging.getLogger(__name__)

THUMB_WIDTH = 640
THUMB_HEIGHT = 360
THUMB_VERSION = 2
MEMORY_LIMIT = 420
PAPER_BG = (13, 13, 13)
ACCENT = (0, 214, 163)
MUTED = (94, 94, 94)
LINE = (38, 38, 38)


class ThumbnailSignals(QObject):
    ready = Signal(int, str, QImage)
    failed = Signal(int, str)


class ThumbnailTask(QRunnable):
    def __init__(
        self,
        database: Database,
        media: dict,
        output: Path,
        signals: ThumbnailSignals,
    ) -> None:
        super().__init__()
        self.database = database
        self.media = dict(media)
        self.output = output
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        media_id = int(self.media.get("id") or 0)
        path = str(self.media.get("path") or "")
        try:
            if self.output.exists() and self.output.stat().st_size > 0:
                image = QImage(str(self.output))
                if not image.isNull():
                    self.signals.ready.emit(media_id, path, image)
                    return
            generated = self._generate(path)
            self.output.parent.mkdir(parents=True, exist_ok=True)
            generated.save(str(self.output), "JPEG", quality=86)
            if not self.output.exists() or self.output.stat().st_size <= 0:
                raise RuntimeError("Thumbnail could not be saved")
            if media_id:
                try:
                    self.database.set_thumb(media_id, str(self.output))
                except Exception:
                    log.debug("Could not store thumbnail path", exc_info=True)
            image = QImage(str(self.output))
            if image.isNull():
                raise RuntimeError("Thumbnail could not be read")
            self.signals.ready.emit(media_id, path, image)
        except Exception as exc:  # noqa: BLE001
            log.debug("Thumbnail failed for %s: %s", path, exc)
            try:
                fallback = _placeholder(self.media)
                self.output.parent.mkdir(parents=True, exist_ok=True)
                fallback.save(str(self.output), "JPEG", quality=85)
                image = QImage(str(self.output))
                self.signals.ready.emit(media_id, path, image)
            except Exception:
                self.signals.failed.emit(media_id, path)

    def _generate(self, path: str):
        from PIL import Image

        kind = self.media.get("kind", "")
        if kind == "image":
            with Image.open(path) as source:
                image = _exif_orient(source).convert("RGB")
                return _fit(image)
        if kind == "audio":
            cover = _audio_cover(path)
            if cover is not None:
                return _album_card(cover)
            folder_cover = _folder_cover(path)
            if folder_cover is not None:
                return _album_card(folder_cover)
            return _placeholder(self.media)
        if kind == "video":
            frame = _video_frame(path)
            if frame is not None:
                return frame
            return _placeholder(self.media)
        if kind == "document":
            suffix = Path(path).suffix.lower()
            if suffix == ".pdf":
                rendered = _pdf_cover(path)
                if rendered is not None:
                    return rendered
            return _document_preview(self.media)
        return _placeholder(self.media)


# --------------------------------------------------------------------- helpers
def _exif_orient(image):
    from PIL import ImageOps
    try:
        return ImageOps.exif_transpose(image)
    except Exception:
        return image


def _fit(image):
    from PIL import Image, ImageOps
    image = _exif_orient(image).convert("RGB")
    return ImageOps.fit(
        image,
        (THUMB_WIDTH, THUMB_HEIGHT),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.45),
    )


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    candidates = [
        r"C:\Windows\Fonts\seguisb.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _placeholder(media: dict):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (THUMB_WIDTH, THUMB_HEIGHT), PAPER_BG)
    draw = ImageDraw.Draw(image)
    kind = str(media.get("kind") or "file")
    draw.line((28, 24, 28 + 38, 24), fill=ACCENT, width=2)
    label = ext_label(media.get("path", ""))
    title = clean_title(media.get("title") or media.get("name") or "Untitled")

    if kind == "video":
        _draw_play(draw, THUMB_WIDTH // 2, THUMB_HEIGHT // 2 - 4, 46)
    elif kind == "audio":
        _draw_audio(draw)
    elif kind == "image":
        _draw_image_mark(draw)
    elif kind == "document":
        _draw_doc_mark(draw)
    else:
        _draw_file_mark(draw)

    draw.text((28, THUMB_HEIGHT - 58), label, font=_font(15, True), fill=(126, 126, 126))
    draw.text((28, THUMB_HEIGHT - 34), _truncate(title, 44), font=_font(17), fill=(74, 74, 74))
    return image


def _truncate(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def _draw_play(draw, cx: int, cy: int, radius: int) -> None:
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(52, 52, 52), width=2)
    size = radius * 0.56
    draw.polygon(
        [(cx - size * 0.55, cy - size), (cx + size * 0.9, cy), (cx - size * 0.55, cy + size)],
        outline=(74, 74, 74),
    )


def _draw_audio(draw) -> None:
    cx, cy = THUMB_WIDTH // 2, THUMB_HEIGHT // 2 - 6
    for radius in (78, 58, 38):
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(34, 34, 34), width=2)
    draw.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=ACCENT)


def _draw_image_mark(draw) -> None:
    left, top, right, bottom = 258, 105, 382, 229
    draw.rounded_rectangle((left, top, right, bottom), radius=8, outline=(54, 54, 54), width=2)
    draw.ellipse((left + 20, top + 20, left + 38, top + 38), outline=(74, 74, 74), width=2)
    draw.line((left + 18, bottom - 18, left + 56, bottom - 56, left + 82, bottom - 30, right - 18, bottom - 62),
              fill=(74, 74, 74), width=2, joint="curve")


def _draw_doc_mark(draw) -> None:
    left, top, right, bottom = 274, 92, 366, 252
    draw.polygon([(left, top), (right - 24, top), (right, top + 24), (right, bottom), (left, bottom)],
                 fill=(18, 18, 18), outline=(52, 52, 52))
    for index in range(4):
        y = top + 58 + index * 22
        draw.line((left + 18, y, right - (18 if index == 3 else 34), y), fill=(48, 48, 48), width=2)
    draw.line((left + 18, top + 22, left + 56, top + 22), fill=ACCENT, width=3)


def _draw_file_mark(draw) -> None:
    left, top, right, bottom = 280, 100, 360, 240
    draw.rounded_rectangle((left, top, right, bottom), radius=6, outline=(52, 52, 52), width=2)
    draw.line((left + 16, top + 34, right - 16, top + 34), fill=(48, 48, 48), width=2)
    draw.line((left + 16, top + 56, right - 32, top + 32 + 34), fill=(48, 48, 48), width=2)


def _audio_cover(path: str):
    from PIL import Image
    raw = extract_cover_bytes(path)
    if not raw:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as cover:
            return cover.convert("RGB").copy()
    except Exception:
        return None


def _folder_cover(path: str):
    from PIL import Image
    folder = Path(path).parent
    for name in ("cover.jpg", "folder.jpg", "front.jpg", "artwork.jpg", "cover.png"):
        candidate = folder / name
        if candidate.exists():
            try:
                with Image.open(candidate) as image:
                    return image.convert("RGB").copy()
            except Exception:
                continue
    return None


def _album_card(cover):
    from PIL import ImageDraw
    background = ImageOps_fit_blur(cover)
    draw = ImageDraw.Draw(background)
    size = 236
    square = _exif_orient(cover).convert("RGB")
    square = ImageOps_center_crop(square, size)
    x = (THUMB_WIDTH - size) // 2
    y = (THUMB_HEIGHT - size) // 2
    background.paste(square, (x, y))
    draw.rectangle((x, y, x + size, y + size), outline=(0, 0, 0), width=2)
    return background


def ImageOps_fit_blur(cover):
    from PIL import Image, ImageFilter
    background = _fit(cover).filter(ImageFilter.GaussianBlur(22))
    overlay = Image.new("RGB", background.size, (0, 0, 0))
    return Image.blend(background, overlay, 0.55)


def ImageOps_center_crop(image, size):
    from PIL import Image, ImageOps
    return ImageOps.fit(image, (size, size), method=Image.Resampling.LANCZOS)


def _video_frame(path: str):
    from PIL import Image
    binary = ffmpeg_binary()
    temp_path = Path(tempfile.gettempdir()) / f"lumora_frame_{hash(path_key(path)) & 0xFFFFFF}.jpg"
    filter_chain = (
        f"scale={THUMB_WIDTH}:{THUMB_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={THUMB_WIDTH}:{THUMB_HEIGHT}"
    )
    if binary:
        for seek in ("00:00:04", "00:00:01", "00:00:00"):
            try:
                completed = subprocess.run(
                    [
                        binary, "-y", "-loglevel", "error", "-ss", seek, "-i", path,
                        "-frames:v", "1", "-vf", filter_chain, "-q:v", "3", str(temp_path),
                    ],
                    capture_output=True, timeout=25,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if completed.returncode == 0 and temp_path.exists() and temp_path.stat().st_size > 0:
                    with Image.open(temp_path) as image:
                        result = image.convert("RGB").copy()
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return result
            except Exception:
                continue
    mpv = shutil.which("mpv")
    if mpv:
        try:
            with tempfile.TemporaryDirectory(prefix="lumora_mpv_") as folder:
                completed = subprocess.run(
                    [
                        mpv, "--no-config", "--really-quiet", "--no-audio", "--frames=1",
                        "--start=4", "--vo=image", "--vo-image-format=jpg",
                        f"--vo-image-outdir={folder}", path,
                    ],
                    capture_output=True, timeout=25,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                candidates = list(Path(folder).glob("*.jpg"))
                if completed.returncode == 0 and candidates:
                    with Image.open(candidates[0]) as image:
                        return _fit(image)
        except Exception:
            pass
    return None


def _pdf_cover(path: str):
    from PIL import Image
    if fitz is None:
        return None
    try:
        with fitz.open(path) as document:
            if document.page_count == 0:
                return None
            page = document.load_page(0)
            scale = min(2.2, max(1.0, THUMB_WIDTH / max(1.0, page.rect.width)))
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            return _fit(image)
    except Exception:
        return None


def _document_preview(media: dict):
    from PIL import Image, ImageDraw
    path = str(media.get("path") or "")
    suffix = Path(path).suffix.lower()
    image = Image.new("RGB", (THUMB_WIDTH, THUMB_HEIGHT), PAPER_BG)
    draw = ImageDraw.Draw(image)
    draw.line((28, 24, 64, 24), fill=ACCENT, width=2)
    title = clean_title(media.get("title") or media.get("name") or "Document")
    draw.text((28, THUMB_HEIGHT - 62), suffix.lstrip(".").upper(), font=_font(15, True), fill=(126, 126, 126))
    draw.text((28, THUMB_HEIGHT - 36), _truncate(title, 46), font=_font(17), fill=(74, 74, 74))

    if suffix in {".xlsx", ".csv"}:
        left, top, right, bottom = 216, 84, 424, 252
        draw.rounded_rectangle((left, top, right, bottom), radius=6, fill=(18, 18, 18), outline=(48, 48, 48))
        for index in range(1, 6):
            y = top + index * 28
            draw.line((left, y, right, y), fill=(40, 40, 40), width=1)
        for index in range(1, 4):
            x = left + index * 52
            draw.line((x, top, x, bottom), fill=(40, 40, 40), width=1)
        draw.rectangle((left, top, right, top + 26), fill=(22, 33, 29))
    else:
        left, top, right, bottom = 250, 72, 390, 272
        draw.rectangle((left, top, right, bottom), fill=(19, 19, 19), outline=(48, 48, 48))
        draw.line((left + 24, top + 38, right - 24, top + 38), fill=ACCENT, width=3)
        for index in range(6):
            y = top + 66 + index * 20
            width = (right - 24) - (left + 24) - (0 if index % 3 else 44)
            draw.line((left + 24, y, left + 24 + width, y), fill=(44, 44, 44), width=2)
    return image


# --------------------------------------------------------------------- manager
class ThumbnailManager(QObject):
    ready = Signal(int, str, QPixmap)
    failed = Signal(int, str)

    def __init__(self, database: Database, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.database = database
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(2, min(4, os.cpu_count() or 2)))
        self.signals = ThumbnailSignals(self)
        self.signals.ready.connect(self._on_ready)
        self.signals.failed.connect(self._on_failed)
        self._inflight: set[str] = set()
        self._memory: OrderedDict[str, QPixmap] = OrderedDict()
        self._cache_root = thumbnails_dir()

    @staticmethod
    def cache_path(media: dict) -> Path:
        raw = f"{THUMB_VERSION}|{path_key(media.get('path',''))}|{media.get('mtime',0)}|{media.get('kind','')}".encode("utf-8")
        digest = hashlib.sha1(raw).hexdigest()[:24]
        return thumbnails_dir() / f"{digest}.jpg"

    def cached(self, media_or_path: dict | str) -> QPixmap | None:
        path = media_or_path.get("path") if isinstance(media_or_path, dict) else media_or_path
        if not path:
            return None
        key = path_key(path)
        pixmap = self._memory.get(key)
        if pixmap is not None:
            self._memory.move_to_end(key)
            return pixmap
        if isinstance(media_or_path, dict):
            thumb = str(media_or_path.get("thumb_path") or "")
            if thumb and os.path.exists(thumb):
                loaded = QPixmap(thumb)
                if not loaded.isNull():
                    self._remember(key, loaded)
                    return loaded
        return None

    def request(self, media: dict) -> None:
        path = str(media.get("path") or "")
        if not path:
            return
        key = path_key(path)
        if key in self._inflight:
            return
        if self.cached(media) is not None:
            return
        if not os.path.exists(path):
            self.failed.emit(int(media.get("id") or 0), path)
            return
        self._inflight.add(key)
        output = self.cache_path(media)
        task = ThumbnailTask(self.database, media, output, self.signals)
        self.pool.start(task)

    def remember(self, path: str, pixmap: QPixmap) -> None:
        self._remember(path_key(path), pixmap)

    def _remember(self, key: str, pixmap: QPixmap) -> None:
        self._memory[key] = pixmap
        self._memory.move_to_end(key)
        while len(self._memory) > MEMORY_LIMIT:
            self._memory.popitem(last=False)

    def _on_ready(self, media_id: int, path: str, image: QImage) -> None:
        self._inflight.discard(path_key(path))
        pixmap = QPixmap.fromImage(image)
        self._remember(path_key(path), pixmap)
        self.ready.emit(media_id, path, pixmap)

    def _on_failed(self, media_id: int, path: str) -> None:
        self._inflight.discard(path_key(path))
        self.failed.emit(media_id, path)

    def invalidate(self, path: str) -> None:
        self._memory.pop(path_key(path), None)

    def shutdown(self) -> None:
        self.pool.clear()
        self.pool.waitForDone(1200)
