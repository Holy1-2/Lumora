"""Small, dependency-light helpers shared across Lumora."""

from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from app.constants import (
    ALL_EXTS,
    AUDIO_EXTS,
    DOCUMENT_EXTS,
    IMAGE_EXTS,
    VIDEO_EXTS,
)


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def kind_for_path(path: str | os.PathLike[str]) -> str | None:
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in DOCUMENT_EXTS:
        return "document"
    return None


def supported_extension(path: str | os.PathLike[str]) -> bool:
    return Path(path).suffix.lower() in ALL_EXTS


def normalize_path(path: str | os.PathLike[str]) -> str:
    return os.path.abspath(os.path.expanduser(str(path)))


def path_key(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def format_duration(seconds: float | int | None, zero_as_dash: bool = False) -> str:
    if seconds is None:
        return "--:--" if zero_as_dash else ""
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "--:--" if zero_as_dash else ""
    if total <= 0 and zero_as_dash:
        return "--:--"
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_duration_compact(seconds: float | int | None) -> str:
    if not seconds:
        return "0m"
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes = remainder // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m"
    return f"{total}s"


def format_size(size: int | float | None) -> str:
    if not size or size < 0:
        return "—"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return "—"


def human_date(timestamp: float | None) -> str:
    if not timestamp:
        return "—"
    try:
        dt = datetime.fromtimestamp(timestamp)
    except (OSError, OverflowError, ValueError):
        return "—"
    now = datetime.now()
    today = now.date()
    delta = (today - dt.date()).days
    if delta == 0:
        return f"Today, {dt.strftime('%H:%M')}"
    if delta == 1:
        return f"Yesterday, {dt.strftime('%H:%M')}"
    if delta < 7:
        return dt.strftime("%A, %H:%M")
    if dt.year == now.year:
        return dt.strftime("%b %d")
    return dt.strftime("%b %d, %Y")


def relative_time(timestamp: float | None) -> str:
    if not timestamp:
        return "Never"
    diff = max(0, time.time() - timestamp)
    if diff < 60:
        return "Just now"
    if diff < 3600:
        return f"{int(diff // 60)} min ago"
    if diff < 86400:
        return f"{int(diff // 3600)} hr ago"
    if diff < 604800:
        return f"{int(diff // 86400)} days ago"
    return human_date(timestamp)


def clean_title(name: str, strip_extension: bool = True) -> str:
    title = Path(name).name if strip_extension else name
    if strip_extension:
        title = Path(title).stem
    title = title.replace("_", " ").replace(".", " ")
    title = re.sub(r"\s+", " ", title).strip()
    return title or "Untitled"


def ext_label(path: str | os.PathLike[str]) -> str:
    return Path(path).suffix.lstrip(".").upper() or "FILE"


def natural_key(value: str) -> list[object]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value)]


def natural_sort(values: list[str]) -> list[str]:
    return sorted(values, key=natural_key)


def safe_filename(name: str, fallback: str = "file") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1F]', " ", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:180] or fallback


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(1, 1000):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{stem}-{int(time.time())}{suffix}")


def screenshot_name(prefix: str = "Lumora", ext: str = "png") -> str:
    return f"{prefix} {time.strftime('%Y-%m-%d %H-%M-%S')}.{ext}"


def open_path(path: str | os.PathLike[str]) -> bool:
    target = str(path)
    if not os.path.exists(target):
        return False
    try:
        if sys.platform == "win32":
            os.startfile(target)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
        return True
    except OSError:
        return False


def reveal_in_explorer(path: str | os.PathLike[str]) -> bool:
    target = os.path.abspath(str(path))
    if not os.path.exists(target):
        return False
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", target])
        else:
            open_path(Path(target).parent)
        return True
    except OSError:
        return False


def fuzzy_score(query: str, text: str) -> int:
    """Subsequence matcher with bonuses for word starts and consecutive runs."""
    query = query.strip().lower()
    if not query:
        return 1
    haystack = text.lower()
    if query in haystack:
        return 1000 - haystack.index(query) * 2 - (len(haystack) - len(query))
    score = 0
    cursor = 0
    previous = -2
    for char in query:
        found = haystack.find(char, cursor)
        if found < 0:
            return -1
        score += 12
        if found == previous + 1:
            score += 18
        if found == 0 or haystack[found - 1] in " _-/.:(":
            score += 24
        score -= max(0, found - cursor)
        previous = found
        cursor = found + 1
    return score - max(0, len(haystack) - len(query)) // 4


def ellipsize(text: str, length: int = 80) -> str:
    text = text.strip()
    if len(text) <= length:
        return text
    return text[: max(1, length - 1)].rstrip() + "…"


def is_network_path(path: str) -> bool:
    return path.startswith("\\\\")


def short_path(path: str, max_parts: int = 3) -> str:
    try:
        relative = os.path.relpath(path, Path.home())
        if not relative.startswith(".."):
            parts = relative.split(os.sep)
        else:
            parts = Path(path).parts
    except ValueError:
        parts = Path(path).parts
    if len(parts) > max_parts:
        parts = ["…"] + list(parts[-max_parts:])
    return os.sep.join(parts)


def parse_float(value: object, fallback: float = 0.0) -> float:
    try:
        result = float(value)  # type: ignore[arg-type]
        if math.isnan(result) or math.isinf(result):
            return fallback
        return result
    except (TypeError, ValueError):
        return fallback


def media_type_icon(kind: str) -> str:
    return {
        "video": "film",
        "audio": "music",
        "image": "image",
        "document": "file-text",
    }.get(kind, "file")
