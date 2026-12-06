"""Subtitle discovery and cue parsing.

libmpv renders embedded and external subtitles itself.  The Qt Multimedia
fallback has no dependable text renderer, so this module also supplies parsed
cues for Lumora's own overlay.  SRT, WebVTT and ASS/SSA are supported.
"""

from __future__ import annotations

import codecs
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

SUBTITLE_EXTS = (".srt", ".vtt", ".ass", ".ssa", ".sub")
_ENCODINGS = ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1")

_TIME = r"(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})"
_CUE_TIMING = re.compile(rf"{_TIME}\s*-->\s*{_TIME}")
_TAG_BLOCK = re.compile(r"<[^>]+>")
_ASS_TAG = re.compile(r"\{[^}]*\}")


@dataclass(frozen=True)
class SubtitleCue:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class SubtitleFile:
    path: str
    label: str
    language: str = ""

    @property
    def name(self) -> str:
        return Path(self.path).name


def _seconds(hours: str, minutes: str, seconds: str, fraction: str) -> float:
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(fraction.ljust(3, "0")[:3]) / 1000.0
    )


def _clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ASS_TAG.sub("", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = _TAG_BLOCK.sub("", text)
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    text = text.replace("&nbsp;", " ")
    text = re.sub(r"[ \t]+", " ", text)
    lines = [line.strip() for line in text.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def read_text(path: str, preferred: str = "UTF-8") -> str:
    raw = Path(path).read_bytes()
    candidates: list[str] = []
    if preferred:
        try:
            candidates.append(codecs.lookup(preferred).name)
        except LookupError:
            pass
    candidates.extend(_ENCODINGS)
    for encoding in candidates:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_subtitles(path: str, encoding: str = "UTF-8") -> list[SubtitleCue]:
    suffix = Path(path).suffix.lower()
    text = read_text(path, encoding)
    if suffix in {".ass", ".ssa"}:
        cues = _parse_ass(text)
    else:
        cues = _parse_cue_blocks(text)
    cues = [cue for cue in cues if cue.text]
    cues.sort(key=lambda cue: cue.start)
    return cues


def _parse_cue_blocks(text: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    normalized = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", normalized)
    for block in blocks:
        lines = [line for line in block.split("\n")]
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), -1)
        if timing_index < 0:
            continue
        match = _CUE_TIMING.search(lines[timing_index])
        if not match:
            continue
        start = _seconds(*match.group(1, 2, 3, 4))
        end = _seconds(*match.group(5, 6, 7, 8))
        body = "\n".join(lines[timing_index + 1 :])
        cleaned = _clean_text(body)
        if cleaned and end > start:
            cues.append(SubtitleCue(start, end, cleaned))
    return cues


def _ass_time(value: str) -> float:
    match = re.match(r"\s*(\d+):(\d{1,2}):(\d{1,2})[.,](\d{1,3})", value)
    if not match:
        return 0.0
    return _seconds(*match.group(1, 2, 3, 4))


def _parse_ass(text: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    in_events = False
    columns = ["Layer", "Start", "End", "Style", "Name", "MarginL", "MarginR", "MarginV", "Effect", "Text"]
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("["):
            in_events = stripped.lower() == "[events]"
            continue
        if not in_events:
            continue
        if stripped.lower().startswith("format:"):
            columns = [part.strip() for part in stripped.split(":", 1)[1].split(",")]
            continue
        if not stripped.lower().startswith("dialogue:"):
            continue
        payload = stripped.split(":", 1)[1]
        try:
            start_index = columns.index("Start")
            end_index = columns.index("End")
            text_index = columns.index("Text")
        except ValueError:
            start_index, end_index, text_index = 1, 2, 9
        parts = payload.split(",", text_index)
        if len(parts) <= text_index:
            parts = payload.split(",", 9)
        if len(parts) <= max(start_index, end_index):
            continue
        start = _ass_time(parts[start_index])
        end = _ass_time(parts[end_index])
        body = ",".join(parts[text_index:])
        cleaned = _clean_text(body)
        if cleaned and end > start:
            cues.append(SubtitleCue(start, end, cleaned))
    return cues


_LANGUAGE_NAMES = {
    "en": "English",
    "eng": "English",
    "es": "Spanish",
    "spa": "Spanish",
    "fr": "French",
    "fre": "French",
    "fra": "French",
    "de": "German",
    "ger": "German",
    "deu": "German",
    "it": "Italian",
    "ita": "Italian",
    "pt": "Portuguese",
    "por": "Portuguese",
    "ru": "Russian",
    "rus": "Russian",
    "ja": "Japanese",
    "jpn": "Japanese",
    "ko": "Korean",
    "kor": "Korean",
    "zh": "Chinese",
    "chi": "Chinese",
    "zho": "Chinese",
    "ar": "Arabic",
    "ara": "Arabic",
    "hi": "Hindi",
    "hin": "Hindi",
    "nl": "Dutch",
    "dut": "Dutch",
    "nld": "Dutch",
    "pl": "Polish",
    "pol": "Polish",
    "tr": "Turkish",
    "tur": "Turkish",
    "sv": "Swedish",
    "swe": "Swedish",
    "no": "Norwegian",
    "nor": "Norwegian",
    "da": "Danish",
    "dan": "Danish",
    "fi": "Finnish",
    "fin": "Finnish",
    "cs": "Czech",
    "ces": "Czech",
    "el": "Greek",
    "ell": "Greek",
    "he": "Hebrew",
    "heb": "Hebrew",
}


def _language_for(stem_tail: str) -> str:
    tokens = re.split(r"[.\-_\[\]() ]+", stem_tail.lower())
    for token in reversed(tokens):
        if token in _LANGUAGE_NAMES:
            return _LANGUAGE_NAMES[token]
    return ""


def discover_subtitles(media_path: str) -> list[SubtitleFile]:
    """Find adjacent subtitle files, including a ``Subs`` sidecar folder."""
    media = Path(media_path)
    stem = media.stem
    folder = media.parent
    roots = [folder]
    for name in ("Subs", "subs", "Subtitles", "subtitles"):
        candidate = folder / name
        if candidate.is_dir():
            roots.append(candidate)
    found: dict[str, SubtitleFile] = {}
    for root in roots:
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or entry.suffix.lower() not in SUBTITLE_EXTS:
                continue
            if not entry.stem.lower().startswith(stem.lower()):
                continue
            tail = entry.stem[len(stem) :]
            language = _language_for(tail)
            label = language or "Subtitle"
            if entry.parent != folder:
                label = f"{label} · {entry.parent.name}"
            suffix = entry.suffix.lstrip(".").upper()
            file = SubtitleFile(path=str(entry), label=f"{label} ({suffix})", language=language)
            found[file.path] = file
    order = {".srt": 0, ".vtt": 1, ".ass": 2, ".ssa": 3, ".sub": 4}
    return sorted(found.values(), key=lambda f: (order.get(Path(f.path).suffix.lower(), 9), f.name.lower()))


class SubtitleManager:
    """Holds parsed external cues and resolves the active line by position."""

    def __init__(self, encoding: str = "UTF-8") -> None:
        self.encoding = encoding
        self.files: list[SubtitleFile] = []
        self.active_path = ""
        self.cues: list[SubtitleCue] = []
        self.visible = True
        self.delay = 0.0
        self._last_index = 0

    def scan(self, media_path: str) -> list[SubtitleFile]:
        self.files = discover_subtitles(media_path)
        return list(self.files)

    def load(self, path: str) -> list[SubtitleCue]:
        try:
            self.cues = parse_subtitles(path, self.encoding)
            self.active_path = path
            self._last_index = 0
        except Exception:
            log.exception("Could not parse subtitle file %s", path)
            self.cues = []
            self.active_path = ""
        return list(self.cues)

    def auto_load(self, media_path: str, preferred_language: str = "") -> bool:
        files = self.scan(media_path)
        if not files:
            self.clear()
            return False
        chosen = next(
            (f for f in files if preferred_language and f.language.lower() == preferred_language.lower()),
            files[0],
        )
        self.load(chosen.path)
        return bool(self.cues)

    def clear(self) -> None:
        self.files = []
        self.active_path = ""
        self.cues = []
        self._last_index = 0

    def text_at(self, position: float) -> str:
        if not self.visible or not self.cues:
            return ""
        position = max(0.0, float(position)) - self.delay
        index = self._last_index
        if not (0 <= index < len(self.cues)):
            index = 0
        # Fast path: usually playback moves forward through cues.
        while index < len(self.cues) and self.cues[index].end < position:
            index += 1
        if index < len(self.cues) and self.cues[index].start <= position <= self.cues[index].end:
            self._last_index = index
            return self.cues[index].text
        # Backwards or a seek: binary search once, then reuse the index.
        low, high = 0, len(self.cues) - 1
        while low <= high:
            mid = (low + high) // 2
            cue = self.cues[mid]
            if position < cue.start:
                high = mid - 1
            elif position > cue.end:
                low = mid + 1
            else:
                self._last_index = mid
                return cue.text
        self._last_index = max(0, min(low, len(self.cues) - 1))
        return ""

    def offset(self, seconds: float) -> None:
        self.delay += seconds
