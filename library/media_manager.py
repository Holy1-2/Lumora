"""Coordinates the database, scanner queue and thumbnail workers."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Iterable

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal

from app.config_manager import ConfigManager
from app.database import Database
from app.utils import normalize_path, path_key
from library.scanner import ScanSignals, ScanTask, quick_import_file
from library.thumbnails import ThumbnailManager

log = logging.getLogger(__name__)


@dataclass
class ScanRequest:
    roots: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    origin: str = "scan"
    label: str = ""


class MediaManager(QObject):
    scan_started = Signal(str)
    scan_progress = Signal(int, int, str)
    scan_finished = Signal(dict)
    scan_error = Signal(str)
    library_changed = Signal()
    scan_state_changed = Signal(bool)

    def __init__(
        self,
        database: Database,
        config: ConfigManager,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = database
        self.config = config
        self.thumbnails = ThumbnailManager(database, self)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._queue: list[ScanRequest] = []
        self._active: ScanTask | None = None
        self._active_signals: ScanSignals | None = None
        self._active_request: ScanRequest | None = None
        self.last_summary: dict = {}

    # ------------------------------------------------------------------ folders
    def add_folder(self, folder: str, scan: bool = True) -> bool:
        folder = normalize_path(folder)
        if not os.path.isdir(folder):
            self.scan_error.emit(f"Folder not found: {folder}")
            return False
        self.db.add_folder(folder)
        folders = self.config.get("library.folders", [])
        if not any(path_key(existing) == path_key(folder) for existing in folders):
            folders.append(folder)
            self.config.set("library.folders", folders)
        if scan:
            self.request_scan(ScanRequest(roots=[folder], origin="scan", label=os.path.basename(folder) or folder))
        self.library_changed.emit()
        return True

    def remove_folder(self, folder: str, remove_records: bool = False) -> None:
        folder = normalize_path(folder)
        self.db.remove_folder(folder, remove_media=remove_records)
        folders = [f for f in self.config.get("library.folders", []) if path_key(f) != path_key(folder)]
        self.config.set("library.folders", folders)
        self.library_changed.emit()

    def folder_summaries(self) -> list[dict]:
        return self.db.folder_summaries()

    # -------------------------------------------------------------------- scans
    @property
    def scanning(self) -> bool:
        return self._active is not None or bool(self._queue)

    def request_scan(self, request: ScanRequest) -> None:
        if not request.roots and not request.files:
            return
        self._queue.append(request)
        self.scan_state_changed.emit(True)
        self._start_next()

    def scan_all(self) -> None:
        folders = [row["path"] for row in self.db.list_folders()]
        if not folders:
            self.scan_error.emit("Add a media folder first.")
            return
        self.request_scan(ScanRequest(roots=folders, origin="scan", label="All folders"))

    def scan_folder(self, folder: str) -> None:
        self.request_scan(ScanRequest(roots=[folder], origin="scan", label=os.path.basename(folder) or folder))

    def import_files(self, paths: Iterable[str]) -> None:
        files = [normalize_path(p) for p in paths if os.path.isfile(p)]
        if not files:
            self.scan_error.emit("No supported files were selected.")
            return
        self.request_scan(ScanRequest(files=files, origin="import", label="Imported files"))

    def import_dropped(self, paths: Iterable[str]) -> None:
        files: list[str] = []
        folders: list[str] = []
        for raw in paths:
            path = normalize_path(raw)
            if os.path.isdir(path):
                folders.append(path)
            elif os.path.isfile(path):
                files.append(path)
        for folder in folders:
            self.add_folder(folder, scan=True)
        if files:
            self.import_files(files)

    def cancel_scan(self) -> None:
        self._queue.clear()
        if self._active is not None:
            self._active.cancel()
        self.scan_state_changed.emit(bool(self._active))

    def _start_next(self) -> None:
        if self._active is not None or not self._queue:
            if self._active is None and not self._queue:
                self.scan_state_changed.emit(False)
            return
        request = self._queue.pop(0)
        signals = ScanSignals(self)
        task = ScanTask(
            self.db,
            roots=request.roots,
            files=request.files,
            origin=request.origin,
            signals=signals,
        )
        self._active = task
        self._active_signals = signals
        self._active_request = request
        signals.progress.connect(self.scan_progress)
        signals.failed.connect(self.scan_error)
        signals.finished.connect(self._on_scan_finished)
        self.scan_started.emit(request.label or "Scanning")
        self.pool.start(task)

    def _on_scan_finished(self, summary: dict) -> None:
        self.last_summary = dict(summary)
        self.scan_finished.emit(summary)
        self.library_changed.emit()
        self._active = None
        self._active_request = None
        if self._active_signals is not None:
            self._active_signals.deleteLater()
            self._active_signals = None
        QTimer.singleShot(0, self._start_next)

    # ---------------------------------------------------------------- utilities
    def ensure_media(self, path: str, origin: str = "import") -> dict | None:
        path = normalize_path(path)
        row = self.db.media_by_path(path)
        if row:
            if row.get("missing"):
                self.db.set_missing(int(row["id"]), False)
                row["missing"] = 0
            return row
        return quick_import_file(self.db, path, origin=origin)

    def toggle_favorite(self, media_id: int) -> bool:
        value = self.db.toggle_favorite(media_id)
        self.library_changed.emit()
        return value

    def remove_from_library(self, media_id: int) -> None:
        self.db.remove_media(media_id)
        self.library_changed.emit()

    def shutdown(self) -> None:
        self.cancel_scan()
        self.pool.waitForDone(1500)
        self.thumbnails.shutdown()
