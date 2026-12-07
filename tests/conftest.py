"""Shared pytest fixtures for the Lumora test suite.

The UI modules import PySide6 at module import time, so the offscreen platform
is selected *before* anything else is imported.  Tests that touch widgets get a
single session-scoped ``QApplication``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("LUMORA_ALLOW_MULTI", "1")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def config(tmp_path):
    from app.config_manager import ConfigManager

    manager = ConfigManager(tmp_path / "config.json")
    yield manager
    manager.flush()


@pytest.fixture()
def database(tmp_path):
    from app.database import Database

    db = Database(tmp_path / "library.db")
    yield db
    db.close()


def make_record(path, kind="video", title="", **extra):
    """Build a minimal media record accepted by ``Database.upsert_media``."""
    p = Path(path)
    record = {
        "path": str(p),
        "name": p.name,
        "title": title or p.stem,
        "kind": kind,
        "ext": p.suffix.lower(),
        "folder": str(p.parent),
        "size": len(str(p)),
        "mtime": 0.0,
    }
    record.update(extra)
    return record
