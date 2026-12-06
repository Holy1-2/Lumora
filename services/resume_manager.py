"""Resume-point policy for playback sessions."""

from __future__ import annotations

from dataclasses import dataclass

from app.config_manager import ConfigManager
from app.database import Database


@dataclass(frozen=True)
class ResumeInfo:
    position: float
    duration: float
    ask: bool


class ResumeManager:
    def __init__(self, database: Database, config: ConfigManager) -> None:
        self.db = database
        self.config = config

    def threshold(self) -> float:
        return float(self.config.get("playback.resume_threshold", 10))

    def behavior(self) -> str:
        return str(self.config.get("playback.resume_behavior", "ask"))

    def enabled(self) -> bool:
        return bool(self.config.get("playback.remember_position", True))

    def offer(self, media: dict) -> ResumeInfo | None:
        if not self.enabled() or self.behavior() == "never":
            return None
        position = float(media.get("resume_position") or 0)
        duration = float(media.get("duration") or 0)
        if position < self.threshold():
            return None
        if duration > 0 and position >= duration * 0.96:
            self.clear(int(media.get("id") or 0))
            return None
        return ResumeInfo(position=position, duration=duration, ask=self.behavior() == "ask")

    def start_position(self, media: dict) -> float:
        info = self.offer(media)
        if info is None:
            return 0.0
        return info.position if not info.ask else 0.0

    def save(self, media_id: int, position: float, duration: float) -> None:
        if not self.enabled() or media_id <= 0:
            return
        if duration > 0 and position >= duration * 0.96:
            self.db.clear_resume(media_id)
            return
        self.db.set_resume(media_id, max(0.0, position), duration if duration > 0 else None)

    def clear(self, media_id: int) -> None:
        if media_id > 0:
            self.db.clear_resume(media_id)
