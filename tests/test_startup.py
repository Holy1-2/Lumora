"""Startup command-line and file-association helpers."""

from __future__ import annotations

from app.associations import supported_extensions
from app.application import _startup_files
from app.constants import ALL_EXTS


def test_startup_files_accepts_existing_files_only(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    missing = tmp_path / "missing.mp4"

    args = ["main.py", str(clip), "--some-flag", str(missing), '"quoted"']
    assert _startup_files(args) == [str(clip.resolve())]


def test_registration_covers_every_supported_extension():
    extensions = supported_extensions()
    assert set(extensions) == set(ALL_EXTS)
    assert len(extensions) == len(set(extensions))
