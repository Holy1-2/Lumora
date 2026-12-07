"""Fast metadata extraction for scanned media.

All optional readers are guarded so the library still works when an optional
dependency is unavailable; the UI simply gets less information.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.utils import clean_title, kind_for_path, normalize_path

log = logging.getLogger(__name__)

try:
    import pymupdf as fitz  # type: ignore
except Exception:  # pragma: no cover - older PyMuPDF exposes ``fitz``
    try:
        import fitz  # type: ignore
    except Exception:
        fitz = None

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover
    Image = ImageOps = None  # type: ignore

try:
    import mutagen
except Exception:  # pragma: no cover
    mutagen = None


def base_record(path: str, *, origin: str = "scan", root: str = "") -> dict[str, Any] | None:
    p = Path(path)
    kind = kind_for_path(p)
    if kind is None:
        return None
    try:
        stat = p.stat()
    except OSError:
        return None
    return {
        "path": normalize_path(p),
        "name": p.name,
        "title": clean_title(p.name),
        "kind": kind,
        "ext": p.suffix.lower(),
        "folder": str(p.parent),
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "origin": origin,
        "root": root,
    }


def enrich_record(record: dict[str, Any]) -> dict[str, Any]:
    """Add cheap format-specific metadata. Never raises."""
    path = record.get("path", "")
    kind = record.get("kind", "")
    try:
        if kind == "audio":
            record.update(_audio_metadata(path))
        elif kind == "image":
            record.update(_image_metadata(path))
        elif kind == "document":
            record.update(_document_metadata(path))
        elif kind == "video":
            record.update(_video_metadata(path))
    except Exception as exc:  # noqa: BLE001
        log.debug("Metadata failed for %s: %s", path, exc)
    return record


def _audio_metadata(path: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if mutagen is None:
        return result
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            return result
        info = getattr(audio, "info", None)
        if info is not None and getattr(info, "length", None):
            result["duration"] = float(info.length)
        tags = audio.tags or {}
        def first(key: str) -> str:
            value = tags.get(key)
            if isinstance(value, list):
                return str(value[0]) if value else ""
            return str(value) if value else ""
        result["title"] = first("title") or clean_title(path)
        result["artist"] = first("artist") or first("albumartist")
        result["album"] = first("album")
        result["genre"] = first("genre")
        year = first("date")[:4]
        if year.isdigit():
            result["year"] = int(year)
        track = first("track").split("/")[0]
        if track.isdigit():
            result["track_no"] = int(track)
    except Exception:
        pass
    return result


def _image_metadata(path: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if Image is None:
        return result
    try:
        with Image.open(path) as image:
            result["width"], result["height"] = image.size
    except Exception:
        pass
    return result


def _document_metadata(path: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf" and fitz is not None:
        try:
            with fitz.open(path) as doc:
                result["page_count"] = int(doc.page_count)
                if doc.metadata:
                    title = (doc.metadata.get("title") or "").strip()
                    if title:
                        result["title"] = title
        except Exception:
            pass
    elif suffix == ".docx":
        try:
            import docx  # type: ignore
            document = docx.Document(path)
            result["page_count"] = max(1, len(document.paragraphs) // 38 + 1)
            if document.core_properties.title:
                result["title"] = document.core_properties.title
            elif document.core_properties.author:
                result["artist"] = document.core_properties.author
        except Exception:
            pass
    elif suffix == ".xlsx":
        try:
            import openpyxl  # type: ignore
            workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
            result["page_count"] = max(1, len(workbook.sheetnames))
            workbook.close()
        except Exception:
            pass
    elif suffix in {".txt", ".md", ".markdown", ".log"}:
        try:
            count = 0
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for _ in handle:
                    count += 1
                    if count > 4000:
                        break
            result["page_count"] = max(1, count // 55 + 1)
        except Exception:
            pass
    return result


def _video_metadata(path: str) -> dict[str, Any]:
    # Video duration is deliberately resolved by the playback engine (or an
    # optional ffprobe) rather than by opening every file during a scan.
    return {}


def extract_cover_bytes(path: str) -> bytes:
    """Return embedded album art for an audio file, if present."""
    if mutagen is None:
        return b""
    try:
        audio = mutagen.File(path)
        if audio is None:
            return b""
        tags = audio.tags
        if tags is None:
            return b""
        if hasattr(tags, "getall"):
            pictures = tags.getall("APIC")
            if pictures:
                return bytes(pictures[0].data)
        if "covr" in tags:
            covr = tags["covr"]
            return bytes(covr[0]) if covr else b""
        if hasattr(tags, "pictures") and tags.pictures:
            return bytes(tags.pictures[0].data)
    except Exception:
        pass
    return b""


def _ffprobe_binary() -> str | None:
    found = shutil.which("ffprobe")
    if found:
        return found
    from app.paths import VENDOR_DIR
    for candidate in (VENDOR_DIR / "ffmpeg" / "ffprobe.exe", VENDOR_DIR / "ffprobe.exe"):
        if candidate.exists():
            return str(candidate)
    return None


def probe_media(path: str, timeout: float = 8.0) -> dict[str, Any]:
    """Optional, accurate stream info via ffprobe when it is installed."""
    binary = _ffprobe_binary()
    if not binary:
        return {}
    try:
        completed = subprocess.run(
            [
                binary, "-v", "error", "-show_entries",
                "format=duration:stream=width,height,codec_name,codec_type",
                "-of", "json", path,
            ],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0:
            return {}
        payload = json.loads(completed.stdout or "{}")
        result: dict[str, Any] = {}
        duration = payload.get("format", {}).get("duration")
        if duration:
            result["duration"] = float(duration)
        for stream in payload.get("streams", []):
            if stream.get("codec_type") == "video":
                result["width"] = int(stream.get("width") or 0)
                result["height"] = int(stream.get("height") or 0)
                result["codec"] = stream.get("codec_name", "")
                break
        return result
    except Exception:
        return {}


def ffmpeg_binary() -> str | None:
    """Locate an ffmpeg executable for video thumbnails.

    Resolution order: PATH, Lumora's vendor folder, then the binary shipped by
    the ``imageio-ffmpeg`` package.  That last fallback means video covers work
    on a clean machine without a system-wide ffmpeg install.
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    from app.paths import VENDOR_DIR
    for candidate in (VENDOR_DIR / "ffmpeg" / "ffmpeg.exe", VENDOR_DIR / "ffmpeg.exe"):
        if candidate.exists():
            return str(candidate)
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).exists():
            return bundled
    except Exception:
        log.debug("imageio-ffmpeg is not available", exc_info=True)
    return None
