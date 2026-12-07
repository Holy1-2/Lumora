"""SQLite library: media CRUD, search, resume, playlists and stats."""

from __future__ import annotations

from pathlib import Path


def make_record(path, kind="video", title="", **extra):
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


def _seed(database, tmp_path):
    rows = [
        make_record(tmp_path / "Movies" / "Arrival.mkv", "video", "Arrival", duration=7000),
        make_record(tmp_path / "Movies" / "Dune.mkv", "video", "Dune", duration=9300),
        make_record(tmp_path / "Music" / "Ambient Tone.wav", "audio", "Ambient Tone"),
        make_record(tmp_path / "Pictures" / "Poster.png", "image", "Poster"),
        make_record(tmp_path / "Docs" / "Notes.txt", "document", "Notes"),
    ]
    for row in rows:
        database.upsert_media(row)
    return rows


def test_upsert_is_idempotent(database, tmp_path):
    row = make_record(tmp_path / "a.mkv", "video", "Alpha")
    first = database.upsert_media(row)
    second = database.upsert_media({**row, "title": "Alpha Renamed"})
    assert first == second
    stored = database.media_by_path(row["path"])
    assert stored["title"] == "Alpha Renamed"
    assert database.stats()["total"] == 1


def test_list_filter_and_search(database, tmp_path):
    _seed(database, tmp_path)
    assert len(database.list_media(kinds=["video"])) == 2
    assert len(database.list_media(query="ambient")) == 1
    assert len(database.list_media(query="AMBIENT")) == 1
    names = [row["name"] for row in database.list_media(kinds=["video"], sort="name", desc=False)]
    assert names == ["Arrival.mkv", "Dune.mkv"]
    assert len(database.search("poster")) == 1


def test_favorite_toggle(database, tmp_path):
    _seed(database, tmp_path)
    row = database.media_by_path(str(tmp_path / "Movies" / "Dune.mkv"))
    assert database.toggle_favorite(row["id"]) is True
    assert len(database.favorites()) == 1
    assert database.toggle_favorite(row["id"]) is False
    assert database.stats()["favorites"] == 0


def test_resume_and_continue_watching(database, tmp_path):
    _seed(database, tmp_path)
    row = database.media_by_path(str(tmp_path / "Movies" / "Dune.mkv"))
    database.set_resume(row["id"], 1200, 9300)
    database.record_start(row["id"], 1200, 9300)

    watching = database.continue_watching()
    assert [item["name"] for item in watching] == ["Dune.mkv"]

    database.clear_resume(row["id"])
    assert database.continue_watching() == []


def test_playlists(database, tmp_path):
    _seed(database, tmp_path)
    rows = database.list_media(kinds=["video"])
    playlist_id = database.create_playlist("Sci-Fi")
    for row in rows:
        assert database.add_to_playlist(playlist_id, row["id"])

    items = database.playlist_media(playlist_id)
    assert len(items) == 2
    assert database.get_playlist(playlist_id)["name"] == "Sci-Fi"

    # Adding the same item twice must not duplicate it.
    database.add_to_playlist(playlist_id, rows[0]["id"])
    assert len(database.playlist_media(playlist_id)) == 2

    database.remove_from_playlist(playlist_id, rows[0]["id"])
    assert len(database.playlist_media(playlist_id)) == 1


def test_folders_and_summaries(database, tmp_path):
    rows = _seed(database, tmp_path)
    root = str(tmp_path / "Movies")
    database.add_folder(root)
    for row in rows:
        database.upsert_media({**row, "root": root})
    summaries = database.folder_summaries()
    assert if_summary(summaries, root) == 5
    assert database.list_folders()[0]["path"] == root


def if_summary(summaries, path):
    for item in summaries:
        if item["path"] == path:
            return item["count"]
    return 0


def test_remove_and_reset(database, tmp_path):
    _seed(database, tmp_path)
    row = database.media_by_path(str(tmp_path / "Docs" / "Notes.txt"))
    database.remove_media(row["id"])
    assert database.media_by_path(row["path"]) is None
    database.reset_library()
    assert database.stats()["total"] == 0
