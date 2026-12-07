"""SQLite storage for the movie library. This module never prints."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, NamedTuple, Optional

from homereel.scanner import MovieFile

# Schema changes are appended here, never edited. The position in the list is
# the schema version, stored in SQLite's PRAGMA user_version.
MIGRATIONS: list[tuple[str, ...]] = [
    # 1: the original v0.1 schema (a no-op on databases that already have it)
    (
        """
        CREATE TABLE IF NOT EXISTS movies (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            title      TEXT NOT NULL,
            year       INTEGER,
            path       TEXT NOT NULL UNIQUE,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            watched    INTEGER NOT NULL DEFAULT 0,
            rating     INTEGER CHECK (rating BETWEEN 1 AND 5),
            added_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
    ),
    # 2: v0.2 (remount-proof identity, safe pruning, watch history)
    (
        "ALTER TABLE movies ADD COLUMN rel_path TEXT",
        "ALTER TABLE movies ADD COLUMN mtime REAL",
        "ALTER TABLE movies ADD COLUMN fingerprint TEXT",
        "ALTER TABLE movies ADD COLUMN missing_since TEXT",
        "ALTER TABLE movies ADD COLUMN watched_at TEXT",
        "UPDATE movies SET watched_at = added_at WHERE watched = 1",
        "CREATE INDEX IF NOT EXISTS idx_movies_title ON movies (title COLLATE NOCASE)",
        "CREATE INDEX IF NOT EXISTS idx_movies_fingerprint ON movies (fingerprint)",
    ),
]

SCHEMA_VERSION = len(MIGRATIONS)

# Outcomes of storing one scanned file.
OUTCOMES = ("added", "relinked", "updated", "unchanged")

# Whitelisted sort keys. User input is only ever used as a key into this dict,
# never interpolated into SQL.
SORTS = {
    "title": ("title COLLATE NOCASE", "COALESCE(year, 0)"),
    "year": ("COALESCE(year, 0)", "title COLLATE NOCASE"),
    "rating": ("COALESCE(rating, 0)", "title COLLATE NOCASE"),
    "added": ("added_at",),
    "size": ("size_bytes",),
}


class KnownFile(NamedTuple):
    size_bytes: int
    mtime: Optional[float]
    fingerprint: Optional[str]


@dataclass
class MissingReport:
    total: int  # entries in the library
    missing: list[sqlite3.Row]  # entries whose file is not on disk right now
    restored: int  # entries that were flagged missing but have come back


# --------------------------------------------------------------------------
# Connection and migrations
# --------------------------------------------------------------------------


def default_db_path() -> Path:
    env = os.environ.get("HOMEREEL_DB")
    return Path(env).expanduser() if env else Path.home() / ".homereel" / "library.db"


def migrate(conn: sqlite3.Connection) -> None:
    """Bring the database up to SCHEMA_VERSION, one atomic step at a time."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise sqlite3.DatabaseError(
            f"Database schema v{version} was created by a newer HomeReel "
            f"(this version understands up to v{SCHEMA_VERSION}). Please upgrade."
        )
    for target, statements in enumerate(MIGRATIONS, start=1):
        if target <= version:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Another process may have migrated while we waited for the lock.
            if conn.execute("PRAGMA user_version").fetchone()[0] >= target:
                conn.rollback()
                continue
            for statement in statements:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {target}")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(db_path).expanduser() if db_path else default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("PRAGMA journal_mode = WAL")  # CLI and a future web UI can share the file
        except sqlite3.DatabaseError:
            pass  # some network filesystems refuse WAL; the default mode still works
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def open_db(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """Connect, and always close, even if the command fails."""
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Adding movies
# --------------------------------------------------------------------------


def known_files(conn: sqlite3.Connection) -> dict[str, KnownFile]:
    """Everything the library already knows about, keyed by path."""
    rows = conn.execute("SELECT path, size_bytes, mtime, fingerprint FROM movies")
    return {r["path"]: KnownFile(r["size_bytes"], r["mtime"], r["fingerprint"]) for r in rows}


def _exists(path: str) -> bool:
    """True if the file exists. If we cannot tell, assume it does (never delete on doubt)."""
    try:
        return Path(path).exists()
    except OSError:
        return True


def _upsert(conn: sqlite3.Connection, movie: MovieFile) -> str:
    """Store one scanned file without committing. Returns one of OUTCOMES."""
    rel_path = movie.rel_path or None
    mtime = movie.mtime or None

    row = conn.execute("SELECT * FROM movies WHERE path = ?", (movie.path,)).fetchone()
    if row is not None:
        fingerprint = movie.fingerprint
        if fingerprint is None and row["size_bytes"] == movie.size_bytes:
            fingerprint = row["fingerprint"]
        new = (movie.title, movie.year, movie.size_bytes, rel_path or row["rel_path"],
               mtime or row["mtime"], fingerprint)  # fmt: skip
        old = (row["title"], row["year"], row["size_bytes"], row["rel_path"],
               row["mtime"], row["fingerprint"])  # fmt: skip
        if new == old and row["missing_since"] is None:
            return "unchanged"
        conn.execute(
            "UPDATE movies SET title=?, year=?, size_bytes=?, rel_path=?, mtime=?, "
            "fingerprint=?, missing_since=NULL WHERE id=?",
            (*new, row["id"]),
        )
        return "updated"

    # New path. Is it a known movie whose file moved (NAS remounted, folder renamed)?
    if movie.fingerprint:
        candidates = conn.execute(
            "SELECT id, path FROM movies WHERE fingerprint = ? AND size_bytes = ?",
            (movie.fingerprint, movie.size_bytes),
        ).fetchall()
        for cand in candidates:
            if not _exists(cand["path"]):  # a second real copy elsewhere is NOT a move
                conn.execute(
                    "UPDATE movies SET path=?, rel_path=?, mtime=?, title=?, year=?, missing_since=NULL WHERE id=?",
                    (movie.path, rel_path, mtime, movie.title, movie.year, cand["id"]),
                )
                return "relinked"

    conn.execute(
        "INSERT INTO movies (title, year, path, size_bytes, rel_path, mtime, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (movie.title, movie.year, movie.path, movie.size_bytes, rel_path, mtime, movie.fingerprint),
    )
    return "added"


def bulk_add(conn: sqlite3.Connection, movies: Iterable[MovieFile]) -> dict[str, int]:
    """Store many movies in ONE transaction. Returns a count per outcome.

    `movies` may be a lazy generator. If it raises, nothing is written.
    """
    counts = dict.fromkeys(OUTCOMES, 0)
    with conn:
        for movie in movies:
            counts[_upsert(conn, movie)] += 1
    return counts


def add_movie(conn: sqlite3.Connection, movie: MovieFile) -> bool:
    """Store one movie. Returns True if it is new, False if it was already known."""
    return bulk_add(conn, [movie])["added"] == 1


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_movies(
    conn: sqlite3.Connection,
    search: Optional[str] = None,
    unwatched_only: bool = False,
    *,
    watched_only: bool = False,
    min_rating: Optional[int] = None,
    sort: str = "title",
    descending: bool = False,
) -> list[sqlite3.Row]:
    if sort not in SORTS:
        raise ValueError(f"Unknown sort {sort!r}; choose from {', '.join(SORTS)}")
    sql = "SELECT * FROM movies WHERE 1=1"
    params: list = []
    if search:
        sql += " AND title LIKE ? ESCAPE '\\'"
        params.append(f"%{_escape_like(search)}%")
    if unwatched_only:
        sql += " AND watched = 0"
    if watched_only:
        sql += " AND watched = 1"
    if min_rating is not None:
        sql += " AND rating >= ?"
        params.append(min_rating)
    direction = "DESC" if descending else "ASC"
    order = [f"{col} {direction}" for col in SORTS[sort]] + ["id ASC"]
    sql += " ORDER BY " + ", ".join(order)
    return conn.execute(sql, params).fetchall()


def get_movie(conn: sqlite3.Connection, movie_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM movies WHERE id = ?", (movie_id,)).fetchone()


def stats(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(watched), 0) AS watched, "
        "COALESCE(SUM(size_bytes), 0) AS bytes, "
        "AVG(rating) AS avg_rating, "
        "COALESCE(SUM(missing_since IS NOT NULL), 0) AS missing "
        "FROM movies"
    ).fetchone()
    return {
        "total": row["total"],
        "watched": row["watched"],
        "unwatched": row["total"] - row["watched"],
        "bytes": row["bytes"],
        "avg_rating": row["avg_rating"],  # None when nothing is rated yet
        "missing": row["missing"],
    }


# --------------------------------------------------------------------------
# Updating
# --------------------------------------------------------------------------


def mark_watched(conn: sqlite3.Connection, movie_id: int) -> bool:
    cur = conn.execute("UPDATE movies SET watched = 1, watched_at = datetime('now') WHERE id = ?", (movie_id,))
    conn.commit()
    return cur.rowcount == 1


def mark_unwatched(conn: sqlite3.Connection, movie_id: int) -> bool:
    cur = conn.execute("UPDATE movies SET watched = 0, watched_at = NULL WHERE id = ?", (movie_id,))
    conn.commit()
    return cur.rowcount == 1


def rate_movie(conn: sqlite3.Connection, movie_id: int, rating: int) -> bool:
    # bool is a subclass of int, so True would otherwise sneak through as 1
    if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
        raise ValueError("Rating must be a whole number between 1 and 5")
    cur = conn.execute("UPDATE movies SET rating = ? WHERE id = ?", (rating, movie_id))
    conn.commit()
    return cur.rowcount == 1


def remove_movie(conn: sqlite3.Connection, movie_id: int) -> bool:
    """Remove a library entry. The file on disk is never touched."""
    cur = conn.execute("DELETE FROM movies WHERE id = ?", (movie_id,))
    conn.commit()
    return cur.rowcount == 1


# --------------------------------------------------------------------------
# Missing files (two-step pruning)
# --------------------------------------------------------------------------


def scan_missing(conn: sqlite3.Connection, *, dry_run: bool = False) -> MissingReport:
    """Check every entry against the disk.

    Entries whose file is gone get a `missing_since` timestamp (kept if already
    set); entries whose file is back are cleared. Nothing is deleted here, so
    an unmounted NAS cannot destroy ratings and watch history.
    """
    rows = conn.execute("SELECT * FROM movies").fetchall()
    missing: list[sqlite3.Row] = []
    to_flag: list[tuple[int]] = []
    to_clear: list[tuple[int]] = []
    for row in rows:
        if _exists(row["path"]):
            if row["missing_since"] is not None:
                to_clear.append((row["id"],))
        else:
            missing.append(row)
            if row["missing_since"] is None:
                to_flag.append((row["id"],))
    if not dry_run:
        with conn:
            conn.executemany("UPDATE movies SET missing_since = datetime('now') WHERE id = ?", to_flag)
            conn.executemany("UPDATE movies SET missing_since = NULL WHERE id = ?", to_clear)
    return MissingReport(total=len(rows), missing=missing, restored=len(to_clear))


def expired_missing(conn: sqlite3.Connection, grace_days: int) -> list[sqlite3.Row]:
    """Entries that have been flagged missing for more than `grace_days`."""
    return conn.execute(
        "SELECT * FROM movies WHERE missing_since IS NOT NULL "
        "AND missing_since <= datetime('now', ?) ORDER BY title COLLATE NOCASE",
        (f"-{int(grace_days)} days",),
    ).fetchall()


def delete_movies(conn: sqlite3.Connection, ids: Iterable[int]) -> int:
    """Delete library entries by id. Returns how many were removed."""
    with conn:
        cur = conn.executemany("DELETE FROM movies WHERE id = ?", [(i,) for i in ids])
    return max(cur.rowcount, 0)
