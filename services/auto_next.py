"""Episode recognition and smart auto-next."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from app.constants import VIDEO_EXTS
from app.utils import clean_title, natural_key

_SEASON_EPISODE = re.compile(r"(?i)\bs(?:eason)?[ ._-]*(\d{1,2})[ ._-]*e(?:p(?:isode)?)?[ ._-]*(\d{1,3})\b")
_SEASON_WORD = re.compile(r"(?i)\bseason[ ._-]*(\d{1,2})[ ._-]*(?:episode|ep)[ ._-]*(\d{1,3})\b")
_CROSS = re.compile(r"(?i)(?:^|[^\d])(\d{1,2})x(\d{1,3})(?:[^\d]|$)")
_EPISODE = re.compile(r"(?i)\b(?:episode|ep)[ ._-]*(\d{1,3})\b")
_PART = re.compile(r"(?i)\b(?:part|pt)[ ._-]*(\d{1,3})\b")


@dataclass(frozen=True)
class EpisodeInfo:
    season: int | None
    episode: int
    prefix: str
    pattern: str

    @property
    def label(self) -> str:
        if self.season is not None:
            return f"S{self.season:02d} E{self.episode:02d}"
        return f"Episode {self.episode}"


def parse_episode(filename: str) -> EpisodeInfo | None:
    stem = Path(filename).stem
    for pattern, kind in (
        (_SEASON_EPISODE, "sxxexx"),
        (_SEASON_WORD, "season"),
        (_CROSS, "cross"),
        (_EPISODE, "episode"),
        (_PART, "part"),
    ):
        match = pattern.search(stem)
        if not match:
            continue
        if kind == "episode" or kind == "part":
            episode = int(match.group(1))
            season = None
        else:
            season = int(match.group(1))
            episode = int(match.group(2))
        prefix = _normalize_prefix(stem[: match.start()])
        return EpisodeInfo(season=season, episode=episode, prefix=prefix, pattern=kind)
    return None


def _normalize_prefix(text: str) -> str:
    text = re.sub(r"(?i)\b(?:1080p|720p|2160p|4k|bluray|blu-ray|webrip|web-dl|hdtv|x264|x265|hevc|aac|dts)\b", " ", text)
    text = re.sub(r"[\[\](){}._-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def _video_files(folder: str) -> list[str]:
    try:
        with os.scandir(folder) as iterator:
            files = [
                entry.path
                for entry in iterator
                if entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in VIDEO_EXTS
            ]
    except OSError:
        return []
    return sorted(files, key=lambda p: natural_key(Path(p).name))


def find_next_episode(current_path: str, candidates: list[str] | None = None) -> str | None:
    """Find the next episode using common release naming conventions.

    If no episode marker exists, the next naturally-sorted video in the same
    directory is used.  The caller decides whether auto-next is enabled.
    """
    current = os.path.abspath(current_path)
    files = candidates if candidates is not None else _video_files(os.path.dirname(current))
    files = [os.path.abspath(path) for path in files if os.path.abspath(path) != current]
    if not files:
        return None

    info = parse_episode(current)
    if info is None:
        ordered = _video_files(os.path.dirname(current))
        try:
            index = ordered.index(current)
        except ValueError:
            return None
        return ordered[index + 1] if index + 1 < len(ordered) else None

    matches: list[tuple[int, int, str, int]] = []
    for path in files:
        other = parse_episode(path)
        if other is None:
            continue
        if info.season is not None and other.season is not None and other.season != info.season:
            continue
        if info.prefix and other.prefix and other.prefix != info.prefix:
            continue
        if other.episode <= info.episode:
            continue
        exact = 0 if other.episode == info.episode + 1 else 1
        matches.append((exact, other.episode - info.episode, path, other.episode))
    if not matches:
        return None
    matches.sort(key=lambda item: (item[0], item[1], natural_key(Path(item[2]).name)))
    return matches[0][2]


def episode_display_name(path: str) -> str:
    info = parse_episode(path)
    title = clean_title(path)
    return f"{info.label} · {title}" if info else title


class AutoNextService:
    def __init__(self, enabled: bool = True, delay: int = 5) -> None:
        self.enabled = enabled
        self.delay = max(0, int(delay))

    def find_next(self, current_path: str, queue: list[str] | None = None, index: int = -1) -> str | None:
        if queue and 0 <= index < len(queue) - 1:
            return queue[index + 1]
        return find_next_episode(current_path)
