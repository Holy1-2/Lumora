"""Playback session lifecycle and periodic position persistence."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.config_manager import ConfigManager
from app.database import Database
from services.resume_manager import ResumeManager


@dataclass
class PlaybackSession:
    media_id: int
    path: str
    history_id: int = 0
    duration: float = 0.0
    position: float = 0.0
    started_at: float = field(default_factory=time.time)
    last_saved: float = 0.0
    completed: bool = False
    play_counted: bool = True
    finished: bool = False

    def progress(self) -> float:
        return (self.position / self.duration) if self.duration > 0 else 0.0


class PlaybackHistoryService:
    """Persists resume positions and history rows without blocking playback."""

    def __init__(self, database: Database, config: ConfigManager) -> None:
        self.db = database
        self.config = config
        self.resume = ResumeManager(database, config)

    def begin(self, media: dict, position: float = 0.0) -> PlaybackSession:
        media_id = int(media.get("id") or 0)
        duration = float(media.get("duration") or 0)
        session = PlaybackSession(media_id=media_id, path=str(media.get("path") or ""), duration=duration)
        session.position = max(0.0, float(position))
        if media_id > 0 and bool(self.config.get("playback.save_history", True)):
            try:
                session.history_id = self.db.record_start(media_id, session.position, duration)
            except Exception:
                session.history_id = 0
        return session

    def update(self, session: PlaybackSession, position: float, duration: float, force: bool = False) -> None:
        session.position = max(0.0, float(position))
        if duration > 0:
            session.duration = float(duration)
        now = time.time()
        if force or now - session.last_saved >= 8.0:
            session.last_saved = now
            if session.media_id > 0:
                self.resume.save(session.media_id, session.position, session.duration)
                if session.duration > 0:
                    try:
                        self.db.set_duration(session.media_id, session.duration)
                    except Exception:
                        pass

    def pause(self, session: PlaybackSession, position: float, duration: float) -> None:
        self.update(session, position, duration, force=True)

    def finish(
        self,
        session: PlaybackSession,
        position: float,
        duration: float,
        *,
        completed: bool = False,
    ) -> None:
        if session.finished:
            return
        session.position = max(0.0, float(position))
        if duration > 0:
            session.duration = float(duration)
        near_end = session.duration > 0 and session.position >= session.duration - 5
        completed = completed or near_end
        session.completed = completed
        session.finished = True
        if session.media_id <= 0:
            return
        try:
            if session.history_id:
                self.db.update_session(
                    session.history_id, session.media_id, session.position,
                    session.duration, completed,
                )
            if completed:
                self.resume.clear(session.media_id)
            elif bool(self.config.get("playback.remember_position", True)):
                self.resume.save(session.media_id, session.position, session.duration)
            if session.duration > 0:
                self.db.set_duration(session.media_id, session.duration)
        except Exception:
            pass
