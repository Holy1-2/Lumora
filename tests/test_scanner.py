"""Scanner: directory walks, incremental rescans and missing detection."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from library.scanner import ScanTask, quick_import_file


def _make_media(root: Path) -> list[Path]:
    (root / "Notes.txt").write_text("hello world\n", encoding="utf-8")
    Image.new("RGB", (32, 18), (10, 20, 16)).save(root / "Poster.png")
    nested = root / "Music"
    nested.mkdir()
    (nested / "Track.md").write_text("# Track\n", encoding="utf-8")
    return [root / "Notes.txt", root / "Poster.png", nested / "Track.md"]


def _scan(database, **kwargs):
    task = ScanTask(database, **kwargs)
    task.run()
    return task


def test_scan_adds_supported_media(database, tmp_path):
    _make_media(tmp_path)
    _scan(database, roots=[str(tmp_path)], origin="scan")

    stats = database.stats()
    assert stats["total"] == 3
    assert stats["by_kind"]["image"] == 1
    assert stats["by_kind"]["document"] == 2

    poster = database.media_by_path(str(tmp_path / "Poster.png"))
    assert poster["width"] == 32 and poster["height"] == 18


def test_rescan_skips_unchanged(database, tmp_path):
    _make_media(tmp_path)
    _scan(database, roots=[str(tmp_path)], origin="scan")
    before = database.media_by_path(str(tmp_path / "Notes.txt"))

    summary = {}
    task = ScanTask(database, roots=[str(tmp_path)], origin="scan")
    task.signals.finished.connect(lambda data: summary.update(data))
    task.run()

    assert summary["added"] == 0
    assert summary["skipped"] == 3
    after = database.media_by_path(str(tmp_path / "Notes.txt"))
    assert after["id"] == before["id"]


def test_deleted_file_marks_missing(database, tmp_path):
    media = _make_media(tmp_path)
    _scan(database, roots=[str(tmp_path)], origin="scan")
    media[0].unlink()
    _scan(database, roots=[str(tmp_path)], origin="scan")

    missing = database.media_by_path(str(media[0]))
    assert missing["missing"] == 1


def test_import_scan_marks_origin(database, tmp_path):
    source = tmp_path / "External"
    source.mkdir()
    file = source / "Clip.mp4"
    file.write_bytes(b"fake video bytes")

    _scan(database, files=[str(file)], origin="import")
    row = database.media_by_path(str(file))
    assert row is not None
    assert row["origin"] == "import"
    assert any(item["path"] == str(file) for item in database.imported())


def test_quick_import_file(database, tmp_path):
    file = tmp_path / "Photo.png"
    Image.new("RGB", (8, 8), (0, 0, 0)).save(file)
    row = quick_import_file(database, str(file))
    assert row is not None
    assert row["kind"] == "image"
    assert database.media_by_path(str(file))["id"] == row["id"]


def test_scan_ignores_unsupported(database, tmp_path):
    (tmp_path / "installer.exe").write_bytes(b"nope")
    (tmp_path / "readme.xyz").write_text("nope", encoding="utf-8")
    _scan(database, roots=[str(tmp_path)], origin="scan")
    assert database.stats()["total"] == 0
