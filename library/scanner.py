"""Asynchronous, cancellable folder scanner."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QObject, QRunnable, Signal

from app.database import Database
from app.utils import path_key, supported_extension
from library.metadata import base_record, enrich_record

log = logging.getLogger(__name__)

SKIP_DIRECTORIES = {
    "$recycle.bin", "system volume information", "node_modules", ".git", ".svn",
    ".hg", "__pycache__", ".venv", "venv", "env", "$winreagent", "windows",
    "winsxs", "programdata", "appdata", "recovery",
}

BATCH_SIZE = 60


class ScanSignals(QObject):
    progress = Signal(int, int, str)  # processed, found, current file
    finished = Signal(dict)
    failed = Signal(str)


class ScanTask(QRunnable):
    """Scan folder roots or individual files and upsert metadata in batches."""

    def __init__(
        self,
        database: Database,
        *,
        roots: Iterable[str] | None = None,
        files: Iterable[str] | None = None,
        origin: str = "scan",
        signals: ScanSignals | None = None,
        mark_missing: bool = True,
    ) -> None:
        super().__init__()
        self.database = database
        self.roots = [os.path.abspath(r) for r in (roots or [])]
        self.files = [os.path.abspath(f) for f in (files or [])]
        self.origin = origin
        self.signals = signals or ScanSignals()
        self.mark_missing = mark_missing and origin == "scan"
        self._cancel = threading.Event()
        self.setAutoDelete(True)

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:  # noqa: C901 - scanning is intentionally linear
        started = time.time()
        summary: dict[str, Any] = {
            "roots": list(self.roots),
            "added": 0,
            "updated": 0,
            "skipped": 0,
            "missing": 0,
            "errors": 0,
            "found": 0,
            "cancelled": False,
            "elapsed": 0.0,
        }
        try:
            existing = self.database.existing_signatures()
            seen: dict[str, set[str]] = {root: set() for root in self.roots}
            batch: list[dict[str, Any]] = []
            processed = 0
            last_emit = 0.0

            def flush() -> None:
                nonlocal batch
                if not batch:
                    return
                try:
                    self.database.bulk_upsert(batch)
                except Exception:
                    summary["errors"] += len(batch)
                    log.exception("Could not write scan batch")
                batch = []

            def process_file(path: str, root: str) -> None:
                nonlocal processed
                if not supported_extension(path):
                    return
                processed += 1
                summary["found"] += 1
                key = path_key(path)
                seen.setdefault(root, set()).add(key)
                try:
                    stat = os.stat(path)
                except OSError:
                    summary["errors"] += 1
                    return
                signature = existing.get(key)
                if (
                    signature
                    and abs(signature[1] - stat.st_mtime) < 0.5
                    and signature[2] == stat.st_size
                ):
                    summary["skipped"] += 1
                    return
                record = base_record(path, origin=self.origin if not root else "scan", root=root)
                if not record:
                    return
                record["mtime"] = stat.st_mtime
                record["size"] = stat.st_size
                enrich_record(record)
                if signature:
                    summary["updated"] += 1
                else:
                    summary["added"] += 1
                batch.append(record)
                if len(batch) >= BATCH_SIZE:
                    flush()

            for root in self.roots:
                if self._cancel.is_set():
                    break
                if not os.path.isdir(root):
                    summary["errors"] += 1
                    self.signals.failed.emit(f"The folder no longer exists: {root}")
                    continue
                self.database.add_folder(root)
                try:
                    for candidate in self._walk(root):
                        if self._cancel.is_set():
                            break
                        if supported_extension(candidate):
                            process_file(candidate, root)
                        now = time.monotonic()
                        if now - last_emit > 0.12:
                            last_emit = now
                            self.signals.progress.emit(processed, summary["found"], candidate)
                    if batch:
                        flush()
                except Exception as exc:  # noqa: BLE001
                    summary["errors"] += 1
                    log.exception("Folder scan failed for %s", root)
                    self.signals.failed.emit(str(exc))

                if not self._cancel.is_set() and self.mark_missing:
                    try:
                        missing_paths = self._missing_paths(root, seen.get(root, set()))
                        if missing_paths:
                            self.database.set_missing_for_paths(missing_paths, True)
                            summary["missing"] = len(missing_paths)
                        self.database.touch_folder_scan(root)
                    except Exception:
                        log.exception("Could not update missing files for %s", root)

            if self.files and not self._cancel.is_set():
                for path in self.files:
                    if self._cancel.is_set():
                        break
                    if not os.path.isfile(path):
                        summary["errors"] += 1
                        continue
                    if self.origin == "import":
                        record = base_record(path, origin="import", root="")
                        if record:
                            record["mtime"] = os.stat(path).st_mtime
                            enrich_record(record)
                            batch.append(record)
                            summary["found"] += 1
                            if path_key(path) in existing:
                                summary["updated"] += 1
                            else:
                                summary["added"] += 1
                            if len(batch) >= BATCH_SIZE:
                                flush()
                    else:
                        process_file(path, "")
                    if time.monotonic() - last_emit > 0.12:
                        last_emit = time.monotonic()
                        self.signals.progress.emit(processed, summary["found"], path)
            flush()
            summary["cancelled"] = self._cancel.is_set()
            summary["elapsed"] = time.time() - started
            self.signals.finished.emit(summary)
        except Exception as exc:  # noqa: BLE001
            log.exception("Scan task crashed")
            summary["elapsed"] = time.time() - started
            summary["cancelled"] = self._cancel.is_set()
            self.signals.failed.emit(str(exc))
            self.signals.finished.emit(summary)

    def _walk(self, root: str):
        stack = [root]
        while stack and not self._cancel.is_set():
            current = stack.pop()
            try:
                with os.scandir(current) as iterator:
                    for entry in iterator:
                        if self._cancel.is_set():
                            return
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                name = entry.name.lower()
                                if name in SKIP_DIRECTORIES or entry.name.startswith("."):
                                    continue
                                stack.append(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                yield entry.path
                        except OSError:
                            continue
            except (PermissionError, OSError):
                continue

    def _missing_paths(self, root: str, seen: set[str]) -> list[str]:
        rows = self.database.list_media(root=root, limit=200000, sort="name")
        missing: list[str] = []
        for row in rows:
            if path_key(row["path"]) not in seen:
                if row["missing"]:
                    continue
                missing.append(row["path"])
        return missing


def quick_import_file(database: Database, path: str, origin: str = "import") -> dict[str, Any] | None:
    """Upsert one file immediately (used when opening a file outside the library)."""
    if not os.path.isfile(path):
        return None
    record = base_record(path, origin=origin, root="")
    if not record:
        return None
    enrich_record(record)
    database.upsert_media(record)
    return database.media_by_path(path)
