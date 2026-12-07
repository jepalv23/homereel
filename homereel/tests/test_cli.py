import csv
import json
import re

import pytest

from homereel.cli import human_size, main
from tests.conftest import make_video


@pytest.fixture
def run(tmp_path, capsys):
    """Run the CLI against a throwaway database; returns (exit_code, stdout, stderr)."""
    dbfile = tmp_path / "test.db"

    def _run(*argv):
        code = main(["--db", str(dbfile), *argv])
        out, err = capsys.readouterr()
        return code, out, err

    return _run


@pytest.fixture
def scanned(run, library_dir):
    code, out, _ = run("scan", str(library_dir), "--min-size", "0")
    assert code == 0
    return library_dir


def movie_id(run, title):
    """Look up a movie's id by title (ids follow scan order, not alphabetical order)."""
    for line in run("list", "--search", title)[1].splitlines():
        return int(line[3:].split()[0])
    raise AssertionError(f"{title!r} not in library")


def test_human_size():
    assert human_size(0) == "0.0 B"
    assert human_size(1536) == "1.5 KB"
    assert human_size(5 * 1024**4) == "5.0 TB"


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "homereel 0.2.0" in capsys.readouterr().out


def test_scan_is_idempotent(run, library_dir):
    _, out, _ = run("scan", str(library_dir), "--min-size", "0")
    assert "Found 4 video file(s), 4 new." in out
    _, out, _ = run("scan", str(library_dir), "--min-size", "0")
    assert "Found 4 video file(s), 0 new." in out


def test_scan_dry_run_saves_nothing(run, library_dir):
    _, out, _ = run("scan", str(library_dir), "--min-size", "0", "--dry-run")
    assert "4 would be new" in out
    _, out, _ = run("list")
    assert "No movies found." in out


def test_scan_default_min_size_hints_when_nothing_qualifies(run, library_dir):
    _, out, _ = run("scan", str(library_dir))  # fixture files are tiny, default threshold is 50 MB
    assert "Found 0 video file(s)" in out and "--min-size 0" in out


def test_scan_bad_folder_fails_cleanly(run, tmp_path):
    code, out, err = run("scan", str(tmp_path / "nope"))
    assert code == 1 and "Not a folder" in err and "Traceback" not in err


def test_list_output_and_filters(run, scanned):
    _, out, _ = run("list")
    lines = out.strip().splitlines()
    assert [re.sub(r"^\[.\]\s+\d+  ", "", ln) for ln in lines] == [
        "Anora (2024)",
        "Dune Part Two (2024)",
        "Everything Everywhere All at Once (2022)",
        "Oppenheimer (2023)",
    ]
    assert lines[0].startswith("[ ]")

    anora = str(movie_id(run, "Anora"))
    run("watch", anora)
    run("rate", anora, "5")
    _, out, _ = run("list", "--unwatched")
    assert "Anora" not in out and "Dune" in out
    _, out, _ = run("list", "--watched")
    assert out.strip() == f"[x] {int(anora):>4}  Anora (2024)  *****"
    _, out, _ = run("list", "--min-rating", "5")
    assert "Anora" in out and "Dune" not in out
    _, out, _ = run("list", "--search", "everything")
    assert out.count("\n") == 1
    _, out, _ = run("list", "--sort", "year", "--reverse")
    assert "2024" in out.splitlines()[0]


def test_watch_unwatch_rate_and_unknown_ids(run, scanned):
    assert run("watch", "1")[0] == 0
    assert run("unwatch", "1")[0] == 0
    assert run("rate", "1", "4")[0] == 0
    code, _, err = run("watch", "999")
    assert code == 1 and "No movie with that id." in err
    assert run("rate", "999", "3")[0] == 1
    assert run("unwatch", "999")[0] == 1


@pytest.mark.parametrize("bad", ["0", "6", "abc", "4.5"])
def test_invalid_rating_is_a_usage_error(run, scanned, bad):
    with pytest.raises(SystemExit) as exc:
        run("rate", "1", bad)
    assert exc.value.code == 2


def test_show(run, scanned):
    dune = str(movie_id(run, "Dune"))
    run("watch", dune)
    _, out, _ = run("show", dune)
    assert "Dune Part Two (2024)" in out and "watched:  yes" in out
    assert run("show", "999")[0] == 1


def test_remove_never_touches_the_file(run, scanned):
    anora = str(movie_id(run, "Anora"))
    code, out, _ = run("remove", anora)
    assert code == 0 and "Anora" in out
    assert (scanned / "Anora (2024)" / "movie.mkv").exists()
    assert "Anora" not in run("list")[1]
    assert run("remove", anora)[0] == 1


def test_stats(run, scanned):
    run("watch", "1")
    run("rate", "1", "4")
    _, out, _ = run("stats")
    assert "Movies:  4" in out and "Watched: 1 (3 to go)" in out and "Average rating: 4.0/5" in out


def test_quiet_silences_progress_but_not_results(run, library_dir):
    _, out, _ = run("--quiet", "scan", str(library_dir), "--min-size", "0")
    assert out == ""
    _, out, _ = run("list", "-q")
    assert out.count("\n") == 4


def test_verbose_reports_skipped_files_on_stderr(run, tmp_path):
    root = tmp_path / "lib"
    make_video(root / "Barbie.2023.mkv")
    make_video(root / "sample.mkv")
    _, out, err = run("scan", str(root), "--min-size", "0", "-v")
    assert "sample.mkv" in err and "Found 1 video file(s)" in out


def test_moved_library_is_relinked_with_history_intact(run, tmp_path):
    old_root = tmp_path / "mnt" / "movies"
    make_video(old_root / "Poor.Things.2023.1080p.mkv", size=4000, seed="poor-things")
    run("scan", str(old_root), "--min-size", "0")
    run("rate", "1", "5")
    run("watch", "1")

    new_root = tmp_path / "Volumes" / "movies"  # the NAS came back under a different mount point
    new_root.parent.mkdir()
    old_root.rename(new_root)

    _, out, _ = run("scan", str(new_root), "--min-size", "0")
    assert "1 new" not in out and "1 moved" in out
    _, out, _ = run("list")
    assert out.strip() == "[x]    1  Poor Things (2023)  *****"


# ---- export ---------------------------------------------------------------


def test_export_csv_and_json_and_stdout(run, scanned, tmp_path):
    run("rate", str(movie_id(run, "Anora")), "5")
    csv_path = tmp_path / "movies.csv"
    assert run("export", str(csv_path))[0] == 0
    with open(csv_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4 and rows[0]["title"] == "Anora" and rows[0]["rating"] == "5"
    assert list(rows[0])[:3] == ["id", "title", "year"]

    json_path = tmp_path / "movies.json"
    run("export", str(json_path))
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data[0]["title"] == "Anora" and data[0]["rating"] == 5

    _, out, _ = run("export", "-", "--format", "json")
    assert json.loads(out)[1]["title"] == "Dune Part Two"
    assert list(tmp_path.glob("*.tmp")) == []  # no temp files left behind


def test_export_to_unwritable_path_fails_cleanly(run, scanned, tmp_path):
    code, _, err = run("export", str(tmp_path / "no-such-folder" / "out.csv"))
    assert code == 1 and "homereel: error:" in err


# ---- prune ----------------------------------------------------------------


@pytest.fixture
def with_one_missing(run, scanned):
    (scanned / "Anora (2024)" / "movie.mkv").unlink()
    return scanned


def test_prune_first_flags_then_keeps_during_grace_period(run, with_one_missing):
    code, out, _ = run("prune")
    assert code == 0 and "kept for 30 days" in out
    _, out, _ = run("list")
    assert "Anora (2024)  (missing)" in out
    assert "Missing: 1" in run("stats")[1]


def test_prune_dry_run_changes_nothing(run, with_one_missing):
    _, out, _ = run("prune", "--dry-run")
    assert "would keep (grace period): Anora" in out
    assert "(missing)" not in run("list")[1]  # not even flagged
    _, out, _ = run("prune", "--dry-run", "--purge")
    assert "would remove: Anora" in out
    assert "Anora" in run("list")[1]


def test_prune_purge_removes_with_yes(run, with_one_missing):
    code, out, _ = run("prune", "--purge", "--yes")
    assert code == 0 and "Removed 1 missing" in out
    assert "Anora" not in run("list")[1]


def test_prune_without_yes_and_without_a_terminal_aborts(run, with_one_missing):
    code, _, err = run("prune", "--purge")
    assert code == 1 and "Aborted" in err
    assert "Anora" in run("list")[1]


def test_prune_refuses_when_everything_is_missing(run, scanned):
    for path in scanned.rglob("*.*"):
        path.unlink()  # simulates an unmounted drive
    code, _, err = run("prune", "--purge", "--yes")
    assert code == 1 and "every entry in the library is missing" in err
    assert run("list")[1].count("\n") == 4
    code, out, _ = run("prune", "--purge", "--yes", "--force")
    assert code == 0 and "Removed 4" in out


def test_prune_restores_entries_when_the_drive_returns(run, with_one_missing):
    run("prune")
    make_video(with_one_missing / "Anora (2024)" / "movie.mkv", size=2500)
    _, out, _ = run("prune")
    assert "1 previously missing file(s) are back" in out
    assert "(missing)" not in run("list")[1]


def test_prune_expired_entries_are_removed_after_the_grace_period(run, with_one_missing, tmp_path):
    import sqlite3

    run("prune")
    conn = sqlite3.connect(tmp_path / "test.db")
    conn.execute("UPDATE movies SET missing_since = datetime('now', '-45 days') WHERE missing_since IS NOT NULL")
    conn.commit()
    conn.close()
    code, out, _ = run("prune", "--yes")
    assert code == 0 and "Removed 1 missing" in out


def test_subcommand_options_work_before_or_after(run, scanned):
    assert run("list", "--quiet")[0] == 0
    assert run("--quiet", "list")[0] == 0
