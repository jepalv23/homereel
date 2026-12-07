import sqlite3

import pytest

from homereel import db
from homereel.scanner import MovieFile, file_fingerprint
from tests.conftest import make_video


@pytest.fixture
def conn(tmp_path):
    with db.open_db(tmp_path / "lib.db") as c:
        yield c


def movie(path, title="Dune Part Two", year=2024, size=100, **kw):
    return MovieFile(title, year, str(path), size, **kw)


# ---- migrations -----------------------------------------------------------


def test_fresh_database_is_at_the_latest_version(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_v01_database_is_upgraded_without_losing_data(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE movies (
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, year INTEGER,
            path TEXT NOT NULL UNIQUE, size_bytes INTEGER NOT NULL DEFAULT 0,
            watched INTEGER NOT NULL DEFAULT 0,
            rating INTEGER CHECK (rating BETWEEN 1 AND 5),
            added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO movies (title, year, path, watched, rating)
            VALUES ('Oppenheimer', 2023, '/old/Oppenheimer.mkv', 1, 5);
        """
    )
    old.commit()
    old.close()

    with db.open_db(path) as conn:
        row = db.list_movies(conn)[0]
        assert (row["title"], row["rating"], row["watched"]) == ("Oppenheimer", 5, 1)
        assert row["watched_at"] is not None  # backfilled from added_at
        assert row["fingerprint"] is None and row["missing_since"] is None


def test_database_from_a_newer_version_is_refused(tmp_path):
    path = tmp_path / "future.db"
    c = sqlite3.connect(path)
    c.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    c.commit()
    c.close()
    with pytest.raises(sqlite3.DatabaseError, match="newer HomeReel"):
        db.connect(path)


# ---- adding ---------------------------------------------------------------


def test_add_movie_is_idempotent(conn):
    m = movie("/nas/Dune.mkv")
    assert db.add_movie(conn, m) is True
    assert db.add_movie(conn, m) is False
    assert len(db.list_movies(conn)) == 1


def test_bulk_add_counts_outcomes_and_is_one_transaction(conn):
    first = db.bulk_add(conn, [movie("/nas/a.mkv"), movie("/nas/b.mkv", "Barbie", 2023)])
    assert first == {"added": 2, "relinked": 0, "updated": 0, "unchanged": 0}
    second = db.bulk_add(conn, [movie("/nas/a.mkv"), movie("/nas/b.mkv", "Barbie", 2023)])
    assert second["unchanged"] == 2

    def exploding():
        yield movie("/nas/c.mkv", "Nope", 2022)
        raise RuntimeError("disk fell off")

    with pytest.raises(RuntimeError):
        db.bulk_add(conn, exploding())
    assert len(db.list_movies(conn)) == 2  # the half-finished batch was rolled back


def test_rescan_refreshes_size_and_keeps_user_data(conn):
    db.add_movie(conn, movie("/nas/Barbie.mkv", "Barbie", 2023, size=100))
    db.rate_movie(conn, 1, 4)
    outcome = db.bulk_add(conn, [movie("/nas/Barbie.mkv", "Barbie", 2023, size=999)])
    assert outcome["updated"] == 1
    row = db.get_movie(conn, 1)
    assert row["size_bytes"] == 999 and row["rating"] == 4


# ---- remounts -------------------------------------------------------------


def test_moved_file_is_relinked_and_keeps_rating_and_history(conn, tmp_path):
    new = make_video(tmp_path / "Volumes" / "Poor.Things.2023.mkv", size=3000, seed="poor-things")
    fp = file_fingerprint(new)
    gone = tmp_path / "mnt" / "Poor.Things.2023.mkv"  # old mount point: the file is not there any more
    db.add_movie(conn, movie(gone, "Poor Things", 2023, size=3000, fingerprint=fp))
    db.rate_movie(conn, 1, 5)
    db.mark_watched(conn, 1)

    outcome = db.bulk_add(conn, [movie(new, "Poor Things", 2023, size=3000, fingerprint=fp)])

    assert outcome["relinked"] == 1
    rows = db.list_movies(conn)
    assert len(rows) == 1
    assert rows[0]["path"] == str(new) and rows[0]["rating"] == 5 and rows[0]["watched"] == 1


def test_a_second_real_copy_is_not_mistaken_for_a_move(conn, tmp_path):
    original = make_video(tmp_path / "a" / "Anora.2024.mkv", size=3000, seed="anora")
    copy = make_video(tmp_path / "b" / "Anora.2024.mkv", size=3000, seed="anora")
    fp = file_fingerprint(original)
    db.add_movie(conn, movie(original, "Anora", 2024, size=3000, fingerprint=fp))
    outcome = db.bulk_add(conn, [movie(copy, "Anora", 2024, size=3000, fingerprint=fp)])
    assert outcome["added"] == 1 and len(db.list_movies(conn)) == 2


def test_known_files_reports_what_is_stored(conn):
    db.add_movie(conn, movie("/nas/a.mkv", size=7, fingerprint="abc", mtime=12.5))
    assert db.known_files(conn) == {"/nas/a.mkv": db.KnownFile(7, 12.5, "abc")}


# ---- querying -------------------------------------------------------------


@pytest.fixture
def stocked(conn):
    db.bulk_add(
        conn,
        [
            movie("/nas/1.mkv", "Dune Part Two", 2024, size=300),
            movie("/nas/2.mkv", "Barbie", 2023, size=100),
            movie("/nas/3.mkv", "100% Wolf", 2020, size=200),
            movie("/nas/4.mkv", "Nope", 2022, size=400),
        ],
    )
    return conn


def test_default_order_is_alphabetical_ignoring_case(stocked):
    assert [r["title"] for r in db.list_movies(stocked)] == ["100% Wolf", "Barbie", "Dune Part Two", "Nope"]


def test_search_treats_wildcards_literally(stocked):
    assert [r["title"] for r in db.list_movies(stocked, "%")] == ["100% Wolf"]
    assert db.list_movies(stocked, "_") == []
    assert [r["title"] for r in db.list_movies(stocked, "dune")] == ["Dune Part Two"]


def test_filters_and_sorting(stocked):
    db.mark_watched(stocked, 2)
    db.rate_movie(stocked, 2, 5)
    db.rate_movie(stocked, 1, 3)
    assert [r["title"] for r in db.list_movies(stocked, unwatched_only=True)] == ["100% Wolf", "Dune Part Two", "Nope"]
    assert [r["title"] for r in db.list_movies(stocked, watched_only=True)] == ["Barbie"]
    assert [r["title"] for r in db.list_movies(stocked, min_rating=4)] == ["Barbie"]
    assert [r["year"] for r in db.list_movies(stocked, sort="year")] == [2020, 2022, 2023, 2024]
    assert [r["title"] for r in db.list_movies(stocked, sort="size", descending=True)][0] == "Nope"
    by_rating = db.list_movies(stocked, sort="rating", descending=True)
    assert [r["title"] for r in by_rating][:2] == ["Barbie", "Dune Part Two"]


def test_unknown_sort_is_rejected_not_interpolated(stocked):
    with pytest.raises(ValueError):
        db.list_movies(stocked, sort="title; DROP TABLE movies")


# ---- updating -------------------------------------------------------------


def test_watch_and_unwatch_track_the_date(stocked):
    assert db.mark_watched(stocked, 1) is True
    assert db.get_movie(stocked, 1)["watched_at"] is not None
    assert db.mark_unwatched(stocked, 1) is True
    row = db.get_movie(stocked, 1)
    assert row["watched"] == 0 and row["watched_at"] is None
    assert db.mark_watched(stocked, 999) is False


@pytest.mark.parametrize("bad", [0, 6, -1, True, 4.5, "5"])
def test_rate_rejects_bad_values(stocked, bad):
    with pytest.raises(ValueError):
        db.rate_movie(stocked, 1, bad)


def test_rate_unknown_id_returns_false(stocked):
    assert db.rate_movie(stocked, 999, 3) is False


def test_remove_movie(stocked):
    assert db.remove_movie(stocked, 1) is True
    assert db.remove_movie(stocked, 1) is False
    assert db.get_movie(stocked, 1) is None


def test_stats(stocked):
    assert db.stats(stocked)["avg_rating"] is None
    db.mark_watched(stocked, 1)
    db.rate_movie(stocked, 1, 4)
    db.rate_movie(stocked, 2, 5)
    s = db.stats(stocked)
    assert (s["total"], s["watched"], s["unwatched"], s["bytes"], s["missing"]) == (4, 1, 3, 1000, 0)
    assert s["avg_rating"] == 4.5


# ---- missing files --------------------------------------------------------


def test_missing_files_are_flagged_not_deleted_and_restored_when_they_return(conn, tmp_path):
    here = make_video(tmp_path / "Barbie.2023.mkv")
    there = make_video(tmp_path / "Nope.2022.mkv")
    db.bulk_add(conn, [movie(here, "Barbie", 2023), movie(there, "Nope", 2022)])
    db.rate_movie(conn, 2, 5)

    there.unlink()
    report = db.scan_missing(conn)
    assert (report.total, [r["title"] for r in report.missing], report.restored) == (2, ["Nope"], 0)
    assert len(db.list_movies(conn)) == 2  # still there, with its rating
    assert db.get_movie(conn, 2)["missing_since"] is not None
    assert db.stats(conn)["missing"] == 1

    make_video(there)  # the drive comes back
    report = db.scan_missing(conn)
    assert report.missing == [] and report.restored == 1
    assert db.get_movie(conn, 2)["missing_since"] is None and db.get_movie(conn, 2)["rating"] == 5


def test_dry_run_changes_nothing(conn, tmp_path):
    gone = tmp_path / "Gone.2022.mkv"
    db.add_movie(conn, movie(gone, "Gone", 2022))
    report = db.scan_missing(conn, dry_run=True)
    assert len(report.missing) == 1
    assert db.get_movie(conn, 1)["missing_since"] is None


def test_expired_missing_respects_the_grace_period(conn, tmp_path):
    db.bulk_add(conn, [movie(tmp_path / "a.mkv", "Old", 2021), movie(tmp_path / "b.mkv", "Recent", 2022)])
    db.scan_missing(conn)
    conn.execute("UPDATE movies SET missing_since = datetime('now', '-40 days') WHERE title = 'Old'")
    conn.commit()
    assert [r["title"] for r in db.expired_missing(conn, 30)] == ["Old"]
    assert len(db.expired_missing(conn, 0)) == 2


def test_delete_movies(stocked):
    assert db.delete_movies(stocked, [1, 2]) == 2
    assert db.delete_movies(stocked, []) == 0
    assert len(db.list_movies(stocked)) == 2
