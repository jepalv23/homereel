"""Command-line interface for HomeReel."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sqlite3
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional, TextIO

from homereel import __version__, db
from homereel.scanner import (
    DEFAULT_MIN_SIZE_BYTES,
    MovieFile,
    file_fingerprint,
    scan_folder,
)

log = logging.getLogger("homereel")

MB = 1024 * 1024
EXPORT_COLUMNS = ["id", "title", "year", "watched", "rating", "size_bytes", "path", "watched_at"]


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def info(args: argparse.Namespace, message: str) -> None:
    """Normal progress/result messages. Silenced by --quiet."""
    if not args.quiet:
        print(message)


def configure_logging(args: argparse.Namespace) -> None:
    """Diagnostics go to stderr; stdout stays clean for results and pipes."""
    level = logging.ERROR if args.quiet else logging.DEBUG if args.verbose else logging.WARNING
    handler = logging.StreamHandler(sys.stderr)  # looked up per call so tests can capture it
    handler.setFormatter(logging.Formatter("homereel: %(levelname)s: %(message)s"))
    log.handlers[:] = [handler]
    log.setLevel(level)
    log.propagate = False


def rating_value(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid rating {text!r} (use a whole number 1-5)") from None
    if not 1 <= value <= 5:
        raise argparse.ArgumentTypeError(f"invalid rating {value} (use a whole number 1-5)")
    return value


def confirm(question: str) -> bool:
    """Ask on the terminal. Without a terminal (cron, pipes) the answer is always no."""
    if not sys.stdin.isatty():
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def format_row(row: sqlite3.Row) -> str:
    year = row["year"] or "????"
    seen = "x" if row["watched"] else " "
    line = f"[{seen}] {row['id']:>4}  {row['title']} ({year})"
    if row["rating"]:
        line += "  " + "*" * row["rating"]
    if row["missing_since"]:
        line += "  (missing)"
    return line


def attach_fingerprint(movie: MovieFile, known: dict[str, db.KnownFile]) -> MovieFile:
    """Fingerprint a file, reusing the stored value if size and mtime are unchanged."""
    prior = known.get(movie.path)
    if prior and prior.fingerprint and prior.size_bytes == movie.size_bytes and prior.mtime == movie.mtime:
        return replace(movie, fingerprint=prior.fingerprint)
    try:
        return replace(movie, fingerprint=file_fingerprint(Path(movie.path)))
    except OSError as err:
        log.warning("could not fingerprint %s: %s", movie.path, err)
        return movie


def write_atomic(path: Path, write: Callable[[TextIO], None]) -> None:
    """Write via a temp file in the same folder, so a failure never leaves a partial file."""
    tmp = tempfile.NamedTemporaryFile(
        "w", newline="", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
    )
    try:
        with tmp:
            write(tmp)
        os.replace(tmp.name, path)
    except BaseException:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------
# Commands: each takes (args, conn) and returns an exit code
# --------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    errors = 0

    def on_skip(path: Path, reason: str) -> None:
        log.debug("skipped %s (%s)", path, reason)

    def on_error(path: Path, exc: OSError) -> None:
        nonlocal errors
        errors += 1
        log.warning("cannot read %s: %s", path, exc.strerror or exc)

    movies = scan_folder(
        args.folder,
        min_size_bytes=int(args.min_size * MB),
        follow_symlinks=args.follow_symlinks,
        on_skip=on_skip,
        on_error=on_error,
    )
    known = db.known_files(conn)

    if args.dry_run:
        found = new = 0
        for movie in movies:
            found += 1
            new += movie.path not in known
        info(args, f"Found {found} video file(s), {new} would be new (dry run, nothing saved).")
        counts = {"added": new}
    else:
        counts = db.bulk_add(conn, (attach_fingerprint(m, known) for m in movies))
        found = sum(counts.values())
        message = f"Found {found} video file(s), {counts['added']} new"
        if counts["relinked"]:
            message += f", {counts['relinked']} moved"
        if counts["updated"]:
            message += f", {counts['updated']} updated"
        info(args, message + ".")

    if found == 0:
        info(
            args,
            f"No video files found in {args.folder} (files under {args.min_size:g} MB are "
            "ignored; try --min-size 0 or -v to see what was skipped).",
        )
    if errors:
        log.warning("%d path(s) could not be read; those files were not scanned.", errors)
    return 0


def cmd_list(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    rows = db.list_movies(
        conn,
        args.search,
        args.unwatched,
        watched_only=args.watched,
        min_rating=args.min_rating,
        sort=args.sort,
        descending=args.reverse,
    )
    if not rows:
        info(args, "No movies found.")
    for row in rows:
        print(format_row(row))
    return 0


def cmd_show(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    row = db.get_movie(conn, args.id)
    if row is None:
        print("No movie with that id.", file=sys.stderr)
        return 1
    print(f"{row['title']} ({row['year'] or '????'})")
    print(f"  id:       {row['id']}")
    print(f"  path:     {row['path']}")
    print(f"  size:     {human_size(row['size_bytes'])}")
    if not row["watched"]:
        watched = "no"
    elif row["watched_at"]:
        watched = f"yes, {row['watched_at']} (UTC)"
    else:
        watched = "yes"
    print(f"  watched:  {watched}")
    print(f"  rating:   {'*' * row['rating'] if row['rating'] else '-'}")
    print(f"  added:    {row['added_at']}")
    if row["missing_since"]:
        print(f"  missing since {row['missing_since']} (UTC)")
    return 0


def cmd_watch(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    ok = db.mark_watched(conn, args.id)
    if ok:
        info(args, "Marked as watched.")
    else:
        print("No movie with that id.", file=sys.stderr)
    return 0 if ok else 1


def cmd_unwatch(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    ok = db.mark_unwatched(conn, args.id)
    if ok:
        info(args, "Marked as unwatched.")
    else:
        print("No movie with that id.", file=sys.stderr)
    return 0 if ok else 1


def cmd_rate(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    ok = db.rate_movie(conn, args.id, args.rating)  # range already checked by argparse
    if ok:
        info(args, "Rated.")
    else:
        print("No movie with that id.", file=sys.stderr)
    return 0 if ok else 1


def cmd_remove(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    row = db.get_movie(conn, args.id)
    if row is None:
        print("No movie with that id.", file=sys.stderr)
        return 1
    db.remove_movie(conn, args.id)
    info(args, f"Removed '{row['title']}' from the library (the file on disk was not touched).")
    return 0


def cmd_stats(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    s = db.stats(conn)
    print(f"Movies:  {s['total']}")
    print(f"Watched: {s['watched']} ({s['unwatched']} to go)")
    if s["avg_rating"] is not None:
        print(f"Average rating: {s['avg_rating']:.1f}/5")
    print(f"Storage: {human_size(s['bytes'])}")
    if s["missing"]:
        print(f"Missing: {s['missing']} (run 'homereel prune --dry-run')")
    return 0


def cmd_prune(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    report = db.scan_missing(conn, dry_run=args.dry_run)
    if report.restored:
        info(args, f"{report.restored} previously missing file(s) are back; entries restored.")
    if not report.missing:
        info(args, "Nothing is missing.")
        return 0

    missing_ids = {r["id"] for r in report.missing}
    if args.purge:
        targets = report.missing
    else:
        targets = [r for r in db.expired_missing(conn, args.grace_days) if r["id"] in missing_ids]
    target_ids = {r["id"] for r in targets}

    info(args, f"{len(report.missing)} entr(ies) have files that are not on disk.")
    if args.dry_run:
        for row in report.missing:
            verdict = "would remove" if row["id"] in target_ids else "would keep (grace period)"
            print(f"  {verdict}: {row['title']} ({row['path']})")
        return 0

    if not targets:
        info(
            args,
            f"They are kept for {args.grace_days} days in case a drive is just unmounted. "
            "Use --purge to remove them now.",
        )
        return 0

    if len(report.missing) == report.total and not args.force:
        print(
            "homereel: refusing to remove anything: every entry in the library is missing. "
            "Is the drive mounted? (use --force if you are sure)",
            file=sys.stderr,
        )
        return 1
    if not args.yes and not confirm(f"Remove {len(targets)} entr(ies) and their ratings/history?"):
        print("Aborted. Nothing was removed (use --yes to skip the prompt).", file=sys.stderr)
        return 1

    removed = db.delete_movies(conn, [r["id"] for r in targets])
    info(args, f"Removed {removed} missing entr(ies).")
    return 0


def cmd_export(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    rows = db.list_movies(conn)
    to_stdout = args.output == "-"
    fmt = args.format or ("json" if args.output.lower().endswith(".json") else "csv")

    def write(fh: TextIO) -> None:
        if fmt == "json":
            json.dump([{c: r[c] for c in EXPORT_COLUMNS} for r in rows], fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        else:
            writer = csv.writer(fh)
            writer.writerow(EXPORT_COLUMNS)
            for r in rows:
                writer.writerow([r[c] for c in EXPORT_COLUMNS])

    if to_stdout:
        write(sys.stdout)
    else:
        write_atomic(Path(args.output), write)
        info(args, f"Exported {len(rows)} movie(s) to {args.output}")
    return 0


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    # Shared options, accepted before OR after the subcommand. SUPPRESS keeps a
    # subparser's default from overwriting a value given earlier on the line.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, default=argparse.SUPPRESS,
                        help="Path to the database (default: ~/.homereel/library.db)")  # fmt: skip
    common.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS,
                        help="Only print results and errors")  # fmt: skip
    common.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS,
                        help="Show details such as skipped files")  # fmt: skip

    p = argparse.ArgumentParser(prog="homereel", description="Catalog your home movie collection.", parents=[common])
    p.add_argument("--version", action="version", version=f"homereel {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, handler: Callable, help_text: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_text, description=help_text, parents=[common])
        sp.set_defaults(func=handler)
        return sp

    sp = add("scan", cmd_scan, "Scan a folder and add movies to the library")
    sp.add_argument("folder", type=Path)
    sp.add_argument("--dry-run", action="store_true", help="Show what would be added; save nothing")
    sp.add_argument("--min-size", type=float, default=DEFAULT_MIN_SIZE_BYTES / MB, metavar="MB",
                    help="Ignore files smaller than this (default: %(default)g; 0 disables)")  # fmt: skip
    sp.add_argument("--follow-symlinks", action="store_true", help="Descend into symlinked folders")

    sp = add("list", cmd_list, "List movies")
    sp.add_argument("--search", help="Filter by title")
    group = sp.add_mutually_exclusive_group()
    group.add_argument("--unwatched", action="store_true", help="Only show unwatched movies")
    group.add_argument("--watched", action="store_true", help="Only show watched movies")
    sp.add_argument("--min-rating", type=rating_value, metavar="1-5", help="Only movies rated at least this")
    sp.add_argument("--sort", choices=sorted(db.SORTS), default="title")
    sp.add_argument("--reverse", action="store_true", help="Reverse the sort order")

    sp = add("show", cmd_show, "Show everything known about one movie")
    sp.add_argument("id", type=int)

    sp = add("watch", cmd_watch, "Mark a movie as watched")
    sp.add_argument("id", type=int)

    sp = add("unwatch", cmd_unwatch, "Mark a movie as not watched")
    sp.add_argument("id", type=int)

    sp = add("rate", cmd_rate, "Rate a movie 1-5")
    sp.add_argument("id", type=int)
    sp.add_argument("rating", type=rating_value, metavar="1-5")

    sp = add("remove", cmd_remove, "Remove a movie from the library (never deletes the file)")
    sp.add_argument("id", type=int)

    add("stats", cmd_stats, "Show library statistics")

    sp = add("prune", cmd_prune, "Clean up entries whose files are gone")
    sp.add_argument("--dry-run", action="store_true", help="Show what would happen; change nothing")
    sp.add_argument("--purge", action="store_true", help="Remove missing entries now, ignoring the grace period")
    sp.add_argument("--grace-days", type=int, default=30, metavar="N",
                    help="Remove entries missing for more than N days (default: %(default)s)")  # fmt: skip
    sp.add_argument("-y", "--yes", action="store_true", help="Do not ask for confirmation (for cron)")
    sp.add_argument("--force", action="store_true",
                    help="Allow removal even if EVERY entry is missing (drive probably unmounted)")  # fmt: skip

    sp = add("export", cmd_export, "Export the library to CSV or JSON")
    sp.add_argument("output", help="File to write, or - for stdout")
    sp.add_argument("--format", choices=["csv", "json"], help="Default: from the file extension, else csv")

    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    for name, default in (("db", None), ("quiet", False), ("verbose", False)):
        if not hasattr(args, name):
            setattr(args, name, default)
    configure_logging(args)

    try:
        with db.open_db(args.db) as conn:
            return args.func(args, conn)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except (OSError, sqlite3.Error) as err:
        print(f"homereel: error: {err}", file=sys.stderr)
        return 1
