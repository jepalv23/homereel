# HomeReel Specifications

## Purpose
Keep track of the movies stored on a home NAS, external drive, or media PC:
what you own, what you've watched, and what you thought of it.

## Functional requirements
| ID  | Requirement | Since |
|-----|-------------|-------|
| F1  | Recursively scan a folder for video files (`.mkv .mp4 .avi .mov .m4v .wmv`). | 0.1 |
| F2  | Guess title and year from filenames such as `Dune.Part.Two.2024.2160p.mkv` or `Oppenheimer (2023).mkv`. | 0.1 |
| F3  | Store movies in a local SQLite database; re-scanning must not create duplicates. | 0.1 |
| F4  | List and search movies by title; filter to unwatched only. | 0.1 |
| F5  | Mark a movie as watched and rate it 1-5. | 0.1 |
| F6  | Show library stats (count, watched count, total storage). | 0.1 |
| F7  | Remove entries whose files no longer exist (`prune`). | 0.1 |
| F8  | Export the library to CSV. | 0.1 |
| F9  | Ignore samples, trailers, extras folders, hidden/NAS-clutter folders, extra discs of multi-part movies, and files under a minimum size (default 50 MB). | 0.2 |
| F10 | Recognise a moved or remounted file as the same movie and keep its rating and watch history. | 0.2 |
| F11 | `prune` never deletes on first sight: missing entries are flagged, restored if the file returns, and removed only after a grace period or an explicit `--purge`, with confirmation. | 0.2 |
| F12 | Filter by watched state and minimum rating; sort by title, year, rating, date added or size. | 0.2 |
| F13 | `show`, `unwatch` and `remove` commands; record *when* a movie was watched. | 0.2 |
| F14 | Export to JSON, and to stdout (`-`) for piping. | 0.2 |
| F15 | `scan --dry-run`, `--quiet` and `--verbose` modes; database upgrades automatically between versions. | 0.2 |

## Non-functional requirements
- **Language:** Python 3.9+
- **Dependencies:** none at runtime (standard library only); `pytest` and `ruff` for development
- **Storage:** single SQLite file, default `~/.homereel/library.db`, override with `--db` or `HOMEREEL_DB`
- **Privacy:** fully local, no network access
- **Performance:** scanning ~10,000 files should complete in seconds. Writes happen in one transaction,
  and files that have not changed (same path, size and mtime) are never re-fingerprinted.
- **Safety:** HomeReel never modifies or deletes your video files, only its own database.
- **Compatibility:** an existing v0.1 database is migrated in place without data loss; a database from a
  *newer* version is refused rather than corrupted.
- **Exit codes:** `0` ok, `1` error or not found, `2` bad usage, `130` interrupted. Diagnostics go to
  stderr, results to stdout.

## Data model
`movies(id, title, year, path UNIQUE, size_bytes, watched, rating 1-5, added_at,`
`rel_path, mtime, fingerprint, missing_since, watched_at)`

| Column | Purpose |
|--------|---------|
| `path` | Absolute path at last scan; the primary dedupe key |
| `rel_path` | Path relative to the scanned folder (independent of the mount point) |
| `mtime`, `size_bytes` | Detect changed files cheaply, so only those are re-fingerprinted |
| `fingerprint` | SHA-1 of size + first 64 KB + last 64 KB; identifies a file that moved |
| `missing_since` | UTC time the file was first seen missing; NULL when present |
| `watched_at` | UTC time of the last "watched"; NULL when unwatched |

The schema version lives in SQLite's `PRAGMA user_version`. Migrations are an append-only list in
`db.py`; each runs in a single transaction. Never edit an old migration, add a new one.

## Architecture
```
homereel/
  scanner.py   filesystem walking, filename parsing, file fingerprints (no database knowledge, never prints)
  db.py        all SQLite access, migrations (never prints)
  cli.py       argparse commands, one handler per command, glue between scanner and db
```
Each layer has one job, which keeps it easy to test and extend. The scanner reports problems through
callbacks (`on_skip`, `on_error`) rather than printing or raising, and the CLI decides what to show.

## Design decisions
- **Identity is path first, fingerprint second.** A new path is only treated as a move if a stored entry
  has the same size and fingerprint *and its old path no longer exists*. A genuine second copy of a
  movie therefore becomes its own entry.
- **Fingerprints are cheap on purpose.** Reading two 64 KB chunks keeps NAS scans fast; the size check
  makes a false match between two different movies very unlikely.
- **Deleting is a two-step process.** Missing files are flagged first. If the existence of a file
  cannot be determined (for example a permission error), HomeReel assumes it exists.
- **User input never reaches SQL as code.** Search text is escaped for `LIKE`, and sort keys are looked up
  in a whitelist.
- **Title parsing is conservative.** It would rather keep a little release noise than cut a real title
  short, so `Part 2` is never treated as a disc number and numbers that cannot be a release year stay in
  the title.

## Out of scope (for now)
Posters/metadata from online APIs, a web UI, TV episode tracking, playback, editing titles by hand.

## Roadmap ideas
- ~~v0.2: hardening: migrations, remount-proof identity, safe prune, richer queries~~ (done)
- v0.3: fetch plot/poster from a movie API (TMDB) using an optional API key (`urllib`, so still no
  dependencies); `homereel fix <id> --title ... --year ...` for filenames the parser gets wrong
- v0.4: small Flask web page to browse the library from any device at home (SQLite is already in WAL
  mode so the CLI and web page can share the file)
- v0.5: Java port or Java companion app for a desktop GUI
