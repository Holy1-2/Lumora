"""Application bootstrap: logging, single-instance guard and lifecycle."""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from typing import Any

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from app.constants import APP_NAME, APP_VERSION
from app.config_manager import ConfigManager
from app.database import Database
from app.paths import data_dir, ensure_all, log_dir
from app.theme import apply_theme
from library.media_manager import MediaManager
from ui.main_window import MainWindow

log = logging.getLogger(__name__)

_runtime: dict[str, Any] = {}


def setup_logging(level: int = logging.INFO) -> None:
    ensure_all()
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir() / "lumora.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    stream = logging.StreamHandler(stream=sys.stderr)
    stream.setFormatter(formatter)
    stream.setLevel(logging.WARNING)
    root.addHandler(stream)


def _acquire_lock() -> QLockFile | None:
    if os.environ.get("LUMORA_ALLOW_MULTI") == "1":
        return None
    lock = QLockFile(str(data_dir() / "lumora.lock"))
    lock.setStaleLockTime(30_000)
    if lock.tryLock(150):
        return lock
    return None


def _theme_args(config: ConfigManager) -> tuple[str, str, str, int, str]:
    return (
        str(config.get("theme.preset", "onyx")),
        str(config.get("theme.accent", "#00D6A3")),
        str(config.get("theme.density", "comfortable")),
        int(config.get("theme.corner_radius", 10) or 10),
        str(config.get("theme.font_family", "Inter")),
    )


def run(argv: list[str] | None = None) -> int:
    setup_logging()
    log.info("Starting %s %s", APP_NAME, APP_VERSION)

    app = QApplication.instance()
    if app is None:
        app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("Lumora")

    lock = _acquire_lock()
    if lock is None and os.environ.get("LUMORA_ALLOW_MULTI") != "1":
        QMessageBox.information(
            None,
            APP_NAME,
            "Lumora is already running.\n\nSwitch to the existing window or close it first.",
        )
        return 0

    config = ConfigManager()
    database = Database()
    manager = MediaManager(database, config)
    apply_theme(app, *_theme_args(config))

    window = MainWindow(config, database, manager)
    _runtime.update(
        {
            "app": app,
            "config": config,
            "database": database,
            "manager": manager,
            "window": window,
            "lock": lock,
        }
    )

    def shutdown() -> None:
        window = _runtime.pop("window", None)
        if window is not None:
            try:
                window.shutdown()
            except Exception:
                log.exception("Window shutdown failed")
        manager_ref = _runtime.pop("manager", None)
        if manager_ref is not None:
            try:
                manager_ref.shutdown()
            except Exception:
                log.exception("Media manager shutdown failed")
        database_ref = _runtime.pop("database", None)
        if database_ref is not None:
            try:
                database_ref.close()
            except Exception:
                log.exception("Database close failed")
        lock_ref = _runtime.pop("lock", None)
        if lock_ref is not None:
            try:
                lock_ref.unlock()
            except Exception:
                pass
        log.info("Lumora shut down cleanly")

    app.aboutToQuit.connect(shutdown)

    window.show()
    window.start()

    try:
        code = app.exec()
    finally:
        shutdown()
    return int(code)


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
