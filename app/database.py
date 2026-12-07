"""SQLite library: media, history, resume points, playlists and collections.

Connections are thread-local so the scanner can write while the UI reads.
WAL mode keeps both paths responsive.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from app import paths
from app.utils import normalize_path, path_key

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    path            TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name            TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL,
    ext             TEXT NOT NULL DEFAULT '',
    folder          TEXT NOT NULL DEFAULT '',
    size            INTEGER NOT NULL DEFAULT 0,
    mtime           REAL NOT NULL DEFAULT 0,
    duration        REAL NOT NULL DEFAULT 0,
    width           INTEGER NOT NULL DEFAULT 0,
    height          INTEGER NOT NULL DEFAULT 0,
    artist          TEXT NOT NULL DEFAULT '',
    album           TEXT NOT NULL DEFAULT '',
    genre           TEXT NOT NULL DEFAULT '',
    year            INTEGER NOT NULL DEFAULT 0,
    track_no        INTEGER NOT NULL DEFAULT 0,
    page_count      INTEGER NOT NULL DEFAULT 0,
    favorite        INTEGER NOT NULL DEFAULT 0,
    origin          TEXT NOT NULL DEFAULT 'scan',
    root            TEXT NOT NULL DEFAULT '',
    added_at        REAL NOT NULL DEFAULT 0,
    updated_at      REAL NOT NULL DEFAULT 0,
    resume_position REAL NOT NULL DEFAULT 0,
    resume_updated_at REAL NOT NULL DEFAULT 0,
    play_count      INTEGER NOT NULL DEFAULT 0,
    last_played_at  REAL NOT NULL DEFAULT 0,
    thumb_path      TEXT NOT NULL DEFAULT '',
    missing         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_media_kind ON media(kind);
CREATE INDEX IF NOT EXISTS idx_media_added ON media(added_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_played ON media(last_played_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_favorite ON media(favorite);
CREATE INDEX IF NOT EXISTS idx_media_root ON media(root);

CREATE TABLE IF NOT EXISTS folders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path        TEXT NOT NULL COLLATE NOCASE UNIQUE,
    added_at    REAL NOT NULL DEFAULT 0,
    last_scan   REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id    INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    played_at   REAL NOT NULL,
    position    REAL NOT NULL DEFAULT 0,
    duration    REAL NOT NULL DEFAULT 0,
    completed   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_history_media ON history(media_id, played_at DESC);
CREATE INDEX IF NOT EXISTS idx_history_played ON history(played_at DESC);

CREATE TABLE IF NOT EXISTS playlists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL COLLATE NOCASE UNIQUE,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    media_id    INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL DEFAULT 0,
    added_at    REAL NOT NULL,
    UNIQUE(playlist_id, media_id)
);
CREATE INDEX IF NOT EXISTS idx_playlist_items ON playlist_items(playlist_id, position);

CREATE TABLE IF NOT EXISTS collections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL COLLATE NOCASE UNIQUE,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    media_id    INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    added_at    REAL NOT NULL,
    UNIQUE(collection_id, media_id)
);
CREATE INDEX IF NOT EXISTS idx_collection_items ON collection_items(collection_id);

CREATE TABLE IF NOT EXISTS bookmarks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id    INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    page        INTEGER NOT NULL DEFAULT 1,
    label       TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    UNIQUE(media_id, page)
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_media ON bookmarks(media_id, page);
"""

_SORT_COLUMNS = {
    "date_added": "m.added_at",
    "name": "m.name COLLATE NOCASE",
    "date_played": "COALESCE(m.last_played_at, 0)",
    "duration": "m.duration",
    "size": "m.size",
    "kind": "m.kind",
}


class Database:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = str(path or paths.database_path())
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self._initialize()

    # ------------------------------------------------------------- connection
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=20000")
        conn.execute("PRAGMA temp_store=MEMORY")
        return conn

    def connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    @contextmanager
    def cursor(self, write: bool = False) -> Iterator[sqlite3.Cursor]:
        conn = self.connection()
        cursor = conn.cursor()
        try:
            yield cursor
            if write:
                conn.commit()
        except Exception:
            if write:
                conn.rollback()
            raise
        finally:
            cursor.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Cursor]:
        conn = self.connection()
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def _initialize(self) -> None:
        with self._init_lock:
            with self.cursor(write=True) as cur:
                cur.executescript(_SCHEMA)
                cur.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ------------------------------------------------------------------ media
    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def get_media(self, media_id: int) -> dict[str, Any] | None:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM media WHERE id = ?", (int(media_id),))
            return self._row(cur.fetchone())

    def media_by_path(self, path: str) -> dict[str, Any] | None:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM media WHERE path = ? COLLATE NOCASE", (normalize_path(path),))
            return self._row(cur.fetchone())

    def media_id_by_path(self, path: str) -> int | None:
        with self.cursor() as cur:
            cur.execute("SELECT id FROM media WHERE path = ? COLLATE NOCASE", (normalize_path(path),))
            row = cur.fetchone()
            return int(row["id"]) if row else None

    def existing_signatures(self) -> dict[str, tuple[int, float, int]]:
        with self.cursor() as cur:
            cur.execute("SELECT id, path, mtime, size FROM media")
            return {
                path_key(row["path"]): (int(row["id"]), float(row["mtime"]), int(row["size"]))
                for row in cur.fetchall()
            }

    def upsert_media(self, record: dict[str, Any]) -> int:
        """Insert or refresh one media row without losing user state."""
        row = self._prepare_record(record)
        with self.cursor(write=True) as cur:
            cur.execute(_UPSERT_SQL, row)
            cur.execute("SELECT id FROM media WHERE path = ? COLLATE NOCASE", (row[0],))
            result = cur.fetchone()
        return int(result["id"]) if result else 0

    def bulk_upsert(self, records: Iterable[dict[str, Any]]) -> int:
        rows = [self._prepare_record(record) for record in records]
        if not rows:
            return 0
        with self.transaction() as cur:
            cur.executemany(_UPSERT_SQL, rows)
        return len(rows)

    @staticmethod
    def _prepare_record(record: dict[str, Any]) -> tuple[Any, ...]:
        path = normalize_path(record["path"])
        now = time.time()
        name = str(record.get("name") or Path(path).name)
        ext = str(record.get("ext") or Path(path).suffix.lower())
        folder = str(record.get("folder") or os.path.dirname(path))
        return (
            path,
            name,
            str(record.get("title") or ""),
            str(record.get("kind") or "document"),
            ext,
            folder,
            int(record.get("size") or 0),
            float(record.get("mtime") or 0),
            float(record.get("duration") or 0),
            int(record.get("width") or 0),
            int(record.get("height") or 0),
            str(record.get("artist") or ""),
            str(record.get("album") or ""),
            str(record.get("genre") or ""),
            int(record.get("year") or 0),
            int(record.get("track_no") or 0),
            int(record.get("page_count") or 0),
            1 if record.get("favorite") else 0,
            str(record.get("origin") or "scan"),
            str(record.get("root") or ""),
            float(record.get("added_at") or now),
            now,
            str(record.get("thumb_path") or ""),
        )

    def list_media(
        self,
        *,
        kinds: Sequence[str] | None = None,
        favorite: bool | None = None,
        query: str = "",
        folder: str | None = None,
        root: str | None = None,
        playlist_id: int | None = None,
        collection_id: int | None = None,
        sort: str = "date_added",
        desc: bool = True,
        limit: int = 5000,
        offset: int = 0,
        played_only: bool = False,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        joins = ""
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            where.append(f"m.kind IN ({placeholders})")
            params.extend(kinds)
        if favorite is not None:
            where.append("m.favorite = ?")
            params.append(1 if favorite else 0)
        if query.strip():
            like = f"%{query.strip()}%"
            where.append(
                "(m.name LIKE ? OR m.title LIKE ? OR m.artist LIKE ? OR m.album LIKE ?)"
            )
            params.extend([like, like, like, like])
        if folder:
            where.append("m.path LIKE ?")
            params.append(os.path.join(normalize_path(folder), "") + "%")
        if root is not None:
            where.append("m.root = ? COLLATE NOCASE")
            params.append(normalize_path(root))
        if played_only:
            where.append("m.last_played_at > 0")
        extra_order = ""
        if playlist_id is not None:
            joins += " JOIN playlist_items pi ON pi.media_id = m.id AND pi.playlist_id = ?"
            params.insert(0, int(playlist_id))
            extra_order = "pi.position ASC, "
        if collection_id is not None:
            joins += " JOIN collection_items ci ON ci.media_id = m.id AND ci.collection_id = ?"
            params.insert(0, int(collection_id))
            extra_order = "ci.added_at DESC, "
        order_col = _SORT_COLUMNS.get(sort, _SORT_COLUMNS["date_added"])
        direction = "DESC" if desc else "ASC"
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        sql = (
            f"SELECT m.* FROM media m{joins} {where_sql} "
            f"ORDER BY {extra_order}{order_col} {direction}, m.name COLLATE NOCASE ASC "
            f"LIMIT ? OFFSET ?"
        )
        params.extend([max(1, int(limit)), max(0, int(offset))])
        with self.cursor() as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    def count_media(
        self,
        *,
        kinds: Sequence[str] | None = None,
        favorite: bool | None = None,
        query: str = "",
        root: str | None = None,
    ) -> int:
        where: list[str] = []
        params: list[Any] = []
        if kinds:
            where.append(f"kind IN ({','.join('?' for _ in kinds)})")
            params.extend(kinds)
        if favorite is not None:
            where.append("favorite = ?")
            params.append(1 if favorite else 0)
        if query.strip():
            like = f"%{query.strip()}%"
            where.append("(name LIKE ? OR title LIKE ? OR artist LIKE ? OR album LIKE ?)")
            params.extend([like, like, like, like])
        if root is not None:
            where.append("root = ? COLLATE NOCASE")
            params.append(normalize_path(root))
        sql = "SELECT COUNT(*) AS c FROM media"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()["c"])

    def continue_watching(self, limit: int = 12, include_audio: bool = False) -> list[dict[str, Any]]:
        kinds = "('video','audio')" if include_audio else "('video')"
        sql = f"""
            SELECT * FROM media
            WHERE kind IN {kinds}
              AND resume_position > 5
              AND (duration <= 0 OR resume_position < duration * 0.95)
              AND last_played_at > 0
            ORDER BY last_played_at DESC
            LIMIT ?
        """
        with self.cursor() as cur:
            cur.execute(sql, (int(limit),))
            return [dict(row) for row in cur.fetchall()]

    def recently_played(self, limit: int = 20, kinds: Sequence[str] | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM media WHERE last_played_at > 0"
        params: list[Any] = []
        if kinds:
            sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
            params.extend(kinds)
        sql += " ORDER BY last_played_at DESC LIMIT ?"
        params.append(int(limit))
        with self.cursor() as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    def recently_added(self, limit: int = 20, kinds: Sequence[str] | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM media WHERE 1=1"
        params: list[Any] = []
        if kinds:
            sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
            params.extend(kinds)
        sql += " ORDER BY added_at DESC, name COLLATE NOCASE ASC LIMIT ?"
        params.append(int(limit))
        with self.cursor() as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    def favorites(self, limit: int = 20, kinds: Sequence[str] | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM media WHERE favorite = 1"
        params: list[Any] = []
        if kinds:
            sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
            params.extend(kinds)
        sql += " ORDER BY COALESCE(NULLIF(last_played_at,0), added_at) DESC LIMIT ?"
        params.append(int(limit))
        with self.cursor() as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    def imported(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                "SELECT * FROM media WHERE origin = 'import' ORDER BY added_at DESC LIMIT ?",
                (int(limit),),
            )
            return [dict(row) for row in cur.fetchall()]

    def set_favorite(self, media_id: int, value: bool) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE media SET favorite = ? WHERE id = ?", (1 if value else 0, int(media_id)))

    def toggle_favorite(self, media_id: int) -> bool:
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE media SET favorite = 1 - favorite WHERE id = ?", (int(media_id),))
            cur.execute("SELECT favorite FROM media WHERE id = ?", (int(media_id),))
            row = cur.fetchone()
            return bool(row and row["favorite"])

    def set_resume(self, media_id: int, position: float, duration: float | None = None) -> None:
        now = time.time()
        with self.cursor(write=True) as cur:
            if duration is not None and duration > 0:
                cur.execute(
                    "UPDATE media SET resume_position = ?, resume_updated_at = ?, duration = ? WHERE id = ?",
                    (max(0.0, float(position)), now, float(duration), int(media_id)),
                )
            else:
                cur.execute(
                    "UPDATE media SET resume_position = ?, resume_updated_at = ? WHERE id = ?",
                    (max(0.0, float(position)), now, int(media_id)),
                )

    def clear_resume(self, media_id: int) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "UPDATE media SET resume_position = 0, resume_updated_at = ? WHERE id = ?",
                (time.time(), int(media_id)),
            )

    def set_duration(self, media_id: int, duration: float) -> None:
        if duration <= 0:
            return
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE media SET duration = ? WHERE id = ?", (float(duration), int(media_id)))

    def set_thumb(self, media_id: int, thumb_path: str) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE media SET thumb_path = ? WHERE id = ?", (str(thumb_path), int(media_id)))

    def set_missing(self, media_id: int, missing: bool) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("UPDATE media SET missing = ? WHERE id = ?", (1 if missing else 0, int(media_id)))

    def mark_path_missing(self, path: str, missing: bool = True) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "UPDATE media SET missing = ? WHERE path = ? COLLATE NOCASE",
                (1 if missing else 0, normalize_path(path)),
            )

    def set_missing_for_paths(self, paths: Sequence[str], missing: bool = True) -> None:
        if not paths:
            return
        value = 1 if missing else 0
        with self.cursor(write=True) as cur:
            cur.executemany(
                "UPDATE media SET missing = ? WHERE path = ? COLLATE NOCASE",
                [(value, normalize_path(path)) for path in paths],
            )

    def relocate_media(self, media_id: int, new_path: str) -> bool:
        path = normalize_path(new_path)
        with self.cursor(write=True) as cur:
            try:
                cur.execute(
                    """UPDATE media SET path = ?, name = ?, folder = ?, ext = ?, missing = 0,
                       updated_at = ? WHERE id = ?""",
                    (
                        path,
                        Path(path).name,
                        os.path.dirname(path),
                        Path(path).suffix.lower(),
                        time.time(),
                        int(media_id),
                    ),
                )
            except sqlite3.IntegrityError:
                return False
        return True

    def remove_media(self, media_id: int) -> None:
        """Remove library records only. The original file is never touched."""
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM media WHERE id = ?", (int(media_id),))

    def remove_media_paths(self, media_ids: Sequence[int]) -> None:
        ids = [int(i) for i in media_ids]
        if not ids:
            return
        with self.cursor(write=True) as cur:
            cur.executemany("DELETE FROM media WHERE id = ?", [(i,) for i in ids])

    # ---------------------------------------------------------------- folders
    def add_folder(self, folder: str) -> int:
        path = normalize_path(folder)
        now = time.time()
        with self.cursor(write=True) as cur:
            cur.execute(
                "INSERT INTO folders(path, added_at, last_scan) VALUES(?,?,0) "
                "ON CONFLICT(path) DO NOTHING",
                (path, now),
            )
            cur.execute("SELECT id FROM folders WHERE path = ? COLLATE NOCASE", (path,))
            row = cur.fetchone()
            return int(row["id"]) if row else 0

    def remove_folder(self, folder: str, remove_media: bool = False) -> None:
        path = normalize_path(folder)
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM folders WHERE path = ? COLLATE NOCASE", (path,))
            if remove_media:
                cur.execute("DELETE FROM media WHERE root = ? COLLATE NOCASE", (path,))

    def touch_folder_scan(self, folder: str) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "UPDATE folders SET last_scan = ? WHERE path = ? COLLATE NOCASE",
                (time.time(), normalize_path(folder)),
            )

    def list_folders(self) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT f.*, (
                       SELECT COUNT(*) FROM media m WHERE m.root = f.path COLLATE NOCASE
                   ) AS count
                   FROM folders f ORDER BY f.path COLLATE NOCASE"""
            )
            return [dict(row) for row in cur.fetchall()]

    def folder_summaries(self) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT root AS path, COUNT(*) AS count, MAX(added_at) AS added_at
                   FROM media WHERE root <> '' GROUP BY root ORDER BY root COLLATE NOCASE"""
            )
            return [dict(row) for row in cur.fetchall()]

    # ---------------------------------------------------------------- history
    def record_start(self, media_id: int, position: float, duration: float) -> int:
        now = time.time()
        with self.cursor(write=True) as cur:
            cur.execute(
                "INSERT INTO history(media_id, played_at, position, duration, completed) VALUES(?,?,?,?,0)",
                (int(media_id), now, float(position), float(duration)),
            )
            history_id = int(cur.lastrowid or 0)
            cur.execute(
                "UPDATE media SET play_count = play_count + 1, last_played_at = ? WHERE id = ?",
                (now, int(media_id)),
            )
        self.prune_history()
        return history_id

    def update_session(
        self,
        history_id: int,
        media_id: int,
        position: float,
        duration: float,
        completed: bool,
    ) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "UPDATE history SET position = ?, duration = ?, completed = ? WHERE id = ?",
                (max(0.0, float(position)), max(0.0, float(duration)), 1 if completed else 0, int(history_id)),
            )
            if duration > 0:
                cur.execute("UPDATE media SET duration = ? WHERE id = ?", (float(duration), int(media_id)))

    def prune_history(self, keep_per_media: int = 60, keep_total: int = 8000) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                """DELETE FROM history WHERE id IN (
                       SELECT id FROM (
                           SELECT id, media_id,
                                  ROW_NUMBER() OVER (PARTITION BY media_id ORDER BY played_at DESC) AS rn
                           FROM history
                       ) WHERE rn > ?
                   )""",
                (int(keep_per_media),),
            )
            cur.execute(
                "DELETE FROM history WHERE id IN (SELECT id FROM history ORDER BY played_at DESC LIMIT -1 OFFSET ?)",
                (int(keep_total),),
            )

    def history(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT h.*, m.name, m.title, m.kind, m.path, m.thumb_path, m.duration AS media_duration,
                          m.artist, m.album
                   FROM history h JOIN media m ON m.id = h.media_id
                   ORDER BY h.played_at DESC LIMIT ?""",
                (int(limit),),
            )
            return [dict(row) for row in cur.fetchall()]

    # -------------------------------------------------------------- playlists
    def list_playlists(self) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT p.*, (SELECT COUNT(*) FROM playlist_items i WHERE i.playlist_id = p.id) AS count
                   FROM playlists p ORDER BY p.updated_at DESC, p.name COLLATE NOCASE"""
            )
            return [dict(row) for row in cur.fetchall()]

    def get_playlist(self, playlist_id: int) -> dict[str, Any] | None:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM playlists WHERE id = ?", (int(playlist_id),))
            return self._row(cur.fetchone())

    def create_playlist(self, name: str) -> int:
        name = name.strip()[:80] or "Untitled playlist"
        now = time.time()
        with self.cursor(write=True) as cur:
            cur.execute(
                "INSERT INTO playlists(name, created_at, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET updated_at = excluded.updated_at",
                (name, now, now),
            )
            cur.execute("SELECT id FROM playlists WHERE name = ? COLLATE NOCASE", (name,))
            row = cur.fetchone()
            return int(row["id"]) if row else 0

    def rename_playlist(self, playlist_id: int, name: str) -> bool:
        name = name.strip()[:80]
        if not name:
            return False
        with self.cursor(write=True) as cur:
            try:
                cur.execute(
                    "UPDATE playlists SET name = ?, updated_at = ? WHERE id = ?",
                    (name, time.time(), int(playlist_id)),
                )
            except sqlite3.IntegrityError:
                return False
        return True

    def delete_playlist(self, playlist_id: int) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM playlists WHERE id = ?", (int(playlist_id),))

    def add_to_playlist(self, playlist_id: int, media_id: int) -> bool:
        now = time.time()
        with self.cursor(write=True) as cur:
            cur.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 AS next FROM playlist_items WHERE playlist_id = ?",
                (int(playlist_id),),
            )
            position = int(cur.fetchone()["next"])
            before = cur.connection.total_changes
            cur.execute(
                "INSERT INTO playlist_items(playlist_id, media_id, position, added_at) "
                "VALUES(?,?,?,?) ON CONFLICT(playlist_id, media_id) DO NOTHING",
                (int(playlist_id), int(media_id), position, now),
            )
            changed = cur.connection.total_changes > before
            cur.execute("UPDATE playlists SET updated_at = ? WHERE id = ?", (now, int(playlist_id)))
        return changed

    def remove_from_playlist(self, playlist_id: int, media_id: int) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "DELETE FROM playlist_items WHERE playlist_id = ? AND media_id = ?",
                (int(playlist_id), int(media_id)),
            )
            cur.execute("UPDATE playlists SET updated_at = ? WHERE id = ?", (time.time(), int(playlist_id)))

    def playlist_media(self, playlist_id: int) -> list[dict[str, Any]]:
        return self.list_media(playlist_id=playlist_id, limit=100000, sort="date_added", desc=False)

    def playlist_cover(self, playlist_id: int) -> str:
        with self.cursor() as cur:
            cur.execute(
                """SELECT m.thumb_path FROM playlist_items i JOIN media m ON m.id = i.media_id
                   WHERE i.playlist_id = ? ORDER BY i.position LIMIT 1""",
                (int(playlist_id),),
            )
            row = cur.fetchone()
            return str(row["thumb_path"]) if row else ""

    def reorder_playlist(self, playlist_id: int, media_ids: Sequence[int]) -> None:
        now = time.time()
        with self.transaction() as cur:
            for index, media_id in enumerate(media_ids):
                cur.execute(
                    "UPDATE playlist_items SET position = ? WHERE playlist_id = ? AND media_id = ?",
                    (index, int(playlist_id), int(media_id)),
                )
            cur.execute("UPDATE playlists SET updated_at = ? WHERE id = ?", (now, int(playlist_id)))

    # ------------------------------------------------------------- collections
    def list_collections(self) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT c.*, (SELECT COUNT(*) FROM collection_items i WHERE i.collection_id = c.id) AS count
                   FROM collections c ORDER BY c.name COLLATE NOCASE"""
            )
            return [dict(row) for row in cur.fetchall()]

    def create_collection(self, name: str) -> int:
        name = name.strip()[:80] or "Untitled collection"
        with self.cursor(write=True) as cur:
            cur.execute(
                "INSERT INTO collections(name, created_at) VALUES(?,?) ON CONFLICT(name) DO NOTHING",
                (name, time.time()),
            )
            cur.execute("SELECT id FROM collections WHERE name = ? COLLATE NOCASE", (name,))
            row = cur.fetchone()
            return int(row["id"]) if row else 0

    def delete_collection(self, collection_id: int) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM collections WHERE id = ?", (int(collection_id),))

    def add_to_collection(self, collection_id: int, media_id: int) -> bool:
        with self.cursor(write=True) as cur:
            before = cur.connection.total_changes
            cur.execute(
                "INSERT INTO collection_items(collection_id, media_id, added_at) VALUES(?,?,?) "
                "ON CONFLICT(collection_id, media_id) DO NOTHING",
                (int(collection_id), int(media_id), time.time()),
            )
            return cur.connection.total_changes > before

    def remove_from_collection(self, collection_id: int, media_id: int) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "DELETE FROM collection_items WHERE collection_id = ? AND media_id = ?",
                (int(collection_id), int(media_id)),
            )

    def collection_media(self, collection_id: int) -> list[dict[str, Any]]:
        return self.list_media(collection_id=collection_id, limit=100000, sort="date_added", desc=False)

    def collection_cover(self, collection_id: int) -> str:
        with self.cursor() as cur:
            cur.execute(
                """SELECT m.thumb_path FROM collection_items i JOIN media m ON m.id = i.media_id
                   WHERE i.collection_id = ? ORDER BY i.added_at DESC LIMIT 1""",
                (int(collection_id),),
            )
            row = cur.fetchone()
            return str(row["thumb_path"]) if row else ""

    # ---------------------------------------------------------------- bookmarks
    def add_bookmark(self, media_id: int, page: int, label: str = "") -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                """INSERT INTO bookmarks(media_id, page, label, created_at) VALUES(?,?,?,?)
                   ON CONFLICT(media_id, page) DO UPDATE SET label = excluded.label""",
                (int(media_id), max(1, int(page)), label.strip()[:120], time.time()),
            )

    def remove_bookmark(self, media_id: int, page: int) -> None:
        with self.cursor(write=True) as cur:
            cur.execute(
                "DELETE FROM bookmarks WHERE media_id = ? AND page = ?",
                (int(media_id), int(page)),
            )

    def list_bookmarks(self, media_id: int | None = None) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            if media_id is None:
                cur.execute(
                    """SELECT b.*, m.name, m.path FROM bookmarks b JOIN media m ON m.id = b.media_id
                       ORDER BY b.created_at DESC"""
                )
            else:
                cur.execute(
                    "SELECT * FROM bookmarks WHERE media_id = ? ORDER BY page",
                    (int(media_id),),
                )
            return [dict(row) for row in cur.fetchall()]

    # ------------------------------------------------------------------- stats
    def stats(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "total": 0,
            "favorites": 0,
            "by_kind": {"video": 0, "audio": 0, "image": 0, "document": 0},
            "size": 0,
            "playtime": 0.0,
            "playlists": 0,
            "folders": 0,
        }
        with self.cursor() as cur:
            cur.execute("SELECT kind, COUNT(*) AS count FROM media GROUP BY kind")
            for row in cur.fetchall():
                kind = str(row["kind"])
                count = int(row["count"])
                result["by_kind"][kind] = count
                result["total"] += count
            cur.execute("SELECT COUNT(*) AS c, COALESCE(SUM(size),0) AS size FROM media WHERE favorite = 1")
            row = cur.fetchone()
            result["favorites"] = int(row["c"])
            cur.execute("SELECT COALESCE(SUM(size),0) AS size FROM media")
            result["size"] = int(cur.fetchone()["size"])
            cur.execute("SELECT COALESCE(SUM(position),0) AS playtime FROM history")
            result["playtime"] = float(cur.fetchone()["playtime"])
            cur.execute("SELECT COUNT(*) AS c FROM playlists")
            result["playlists"] = int(cur.fetchone()["c"])
            cur.execute("SELECT COUNT(*) AS c FROM folders")
            result["folders"] = int(cur.fetchone()["c"])
        return result

    def recent_documents(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.cursor() as cur:
            cur.execute(
                """SELECT * FROM media WHERE kind = 'document' AND last_played_at > 0
                   ORDER BY last_played_at DESC LIMIT ?""",
                (int(limit),),
            )
            return [dict(row) for row in cur.fetchall()]

    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.list_media(query=query, limit=limit, sort="date_played")

    def clear_history(self) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM history")
            cur.execute("UPDATE media SET play_count = 0, last_played_at = 0, resume_position = 0")

    def reset_library(self) -> None:
        with self.cursor(write=True) as cur:
            cur.execute("DELETE FROM media")
            cur.execute("DELETE FROM folders")
            cur.execute("DELETE FROM history")

    def vacuum(self) -> None:
        conn = self.connection()
        conn.execute("PRAGMA optimize")
        conn.execute("VACUUM")

    def backup(self, destination: str | Path) -> bool:
        try:
            target = sqlite3.connect(str(destination))
            with target:
                self.connection().backup(target)
            target.close()
            return True
        except sqlite3.Error:
            log.exception("Database backup failed")
            return False


_UPSERT_SQL = """
INSERT INTO media (
    path, name, title, kind, ext, folder, size, mtime, duration, width, height,
    artist, album, genre, year, track_no, page_count, favorite, origin, root,
    added_at, updated_at, thumb_path
) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(path) DO UPDATE SET
    name = excluded.name,
    title = excluded.title,
    kind = excluded.kind,
    ext = excluded.ext,
    folder = excluded.folder,
    size = excluded.size,
    mtime = excluded.mtime,
    duration = CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE media.duration END,
    width = CASE WHEN excluded.width > 0 THEN excluded.width ELSE media.width END,
    height = CASE WHEN excluded.height > 0 THEN excluded.height ELSE media.height END,
    artist = CASE WHEN excluded.artist <> '' THEN excluded.artist ELSE media.artist END,
    album = CASE WHEN excluded.album <> '' THEN excluded.album ELSE media.album END,
    genre = CASE WHEN excluded.genre <> '' THEN excluded.genre ELSE media.genre END,
    year = CASE WHEN excluded.year > 0 THEN excluded.year ELSE media.year END,
    track_no = CASE WHEN excluded.track_no > 0 THEN excluded.track_no ELSE media.track_no END,
    page_count = CASE WHEN excluded.page_count > 0 THEN excluded.page_count ELSE media.page_count END,
    origin = CASE WHEN media.origin = 'import' THEN 'import' ELSE excluded.origin END,
    root = CASE WHEN media.root = '' THEN excluded.root ELSE media.root END,
    thumb_path = CASE WHEN excluded.thumb_path <> '' THEN excluded.thumb_path ELSE media.thumb_path END,
    missing = 0,
    updated_at = excluded.updated_at
"""
