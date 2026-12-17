# HomeReel 🎬

A tiny command-line catalog for your home movie collection. Point it at the
folder on your NAS, external drive, or media PC, and it builds a searchable
library where you can track what you've watched and rate what you liked.

## Features
- Scans folders recursively for video files, skipping samples, trailers, `Extras/` folders,
  hidden folders, NAS clutter (`@eaDir`, `#recycle`) and tiny files
- Guesses title and year from messy filenames
  (`Dune.Part.Two.2024.2160p.WEB-DL.mkv` → *Dune Part Two (2024)*), including
  `{edition-...}` / `[YTS]` tags, release noise and folder-per-movie layouts
- Stores everything in a local SQLite file, so there's no server and no cloud
- **Survives remounts:** if your NAS comes back under a different path, a re-scan recognises
  the same files and keeps your ratings and watch history
- **Safe cleanup:** `prune` flags missing files first and only deletes after a grace period,
  so an unmounted drive can't wipe your library
- Search, filter (watched / unwatched / minimum rating), sort, mark watched, rate 1-5
- Library stats, CSV and JSON export (or print to stdout for piping)
- Zero runtime dependencies

## Requirements
- Python 3.9 or newer

## Installation
```bash
git clone https://github.com/YOUR-USERNAME/homereel.git
cd homereel
pip install -e .
```

## Usage
```bash
# Add movies from a folder (safe to run again; no duplicates)
homereel scan /mnt/nas/movies
homereel scan /mnt/nas/movies --dry-run      # preview, saves nothing

# See what you have
homereel list
homereel list --search dune
homereel list --unwatched --sort year --reverse
homereel list --watched --min-rating 4
homereel show 3                              # everything known about one movie

# Track your viewing
homereel watch 5
homereel rate 5 5
homereel unwatch 5

# Housekeeping
homereel stats
homereel prune --dry-run                     # see what's missing, change nothing
homereel prune                               # flag missing files; delete after 30 days
homereel remove 4                            # drop one entry (never deletes the file)
homereel export movies.csv
homereel export movies.json
homereel export - --format json | jq '.[].title'
```

Example output:
```
$ homereel list
[ ]    4  Anora (2024)
[ ]    1  Barbie (2023)  ****
[ ]    2  Dune Part Two (2024)
[ ]    3  Everything Everywhere All at Once (2022)
[x]    5  Oppenheimer (2023)  *****

$ homereel stats
Movies:  5
Watched: 1 (4 to go)
Average rating: 4.5/5
Storage: 10.0 KB
```

IDs are assigned in the order movies are first scanned and never change.

### Options that work with every command
| Option | Meaning |
|--------|---------|
| `--db FILE` | Use a different database file (or set the `HOMEREEL_DB` environment variable) |
| `-q`, `--quiet` | Only print results and errors (handy for cron) |
| `-v`, `--verbose` | Also show what was skipped and why (printed to stderr) |

You can also run it without installing: `python -m homereel list`.

### Scanning
By default files smaller than 50 MB are ignored (samples, trailers, extras). Change that with
`--min-size MB` (`--min-size 0` disables it). Symlinked folders are not followed unless you pass
`--follow-symlinks`. Unreadable files or folders are reported as warnings and never abort the scan.

Filenames like `movie.mkv` take their title from the folder (`Anora (2024)/movie.mkv`).
Only the first disc of multi-part files (`Movie.CD1.avi`, `Movie.CD2.avi`) is cataloged.

### If your NAS mounts somewhere new
Just scan the new location. HomeReel matches files by size plus a fingerprint of their first and
last 64 KB, so the entry is *moved* (`Found 1 video file(s), 0 new, 1 moved.`) instead of duplicated.
If you are upgrading from v0.1, run `homereel scan` once on your usual folder first so existing
entries get fingerprints.

### Cleaning up
`homereel prune` never deletes on the first run. Entries whose file is gone are marked
`(missing)` in `list` and `stats`; if the file reappears (drive remounted) they are restored
automatically. Entries missing for more than 30 days (`--grace-days N`) are removed after
confirmation. Use `--purge` to remove missing entries immediately, `--yes` to skip the prompt
(needed in cron), and `--dry-run` to preview. As a last guard, HomeReel refuses to delete anything
when *every* entry is missing, which almost always means the drive isn't mounted (`--force`
overrides).

### Exit codes
`0` success, `1` an error or "not found" (message on stderr), `2` invalid command line,
`130` interrupted.

## Running the tests
```bash
pip install -e ".[dev]"
pytest
ruff check .
```

## Project layout
```
homereel/      application code (scanner, db, cli)
tests/         pytest tests
SPECS.md       requirements, data model, design decisions, roadmap
CHANGELOG.md   what changed in each version
```

## Contributing
Issues and pull requests are welcome. Please add a test for any new behavior.
