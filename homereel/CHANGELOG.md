# Changelog

## 0.2.0
### Added
- `show`, `unwatch` and `remove` commands
- `list --watched`, `--min-rating`, `--sort title|year|rating|added|size`, `--reverse`
- `scan --dry-run`, `--min-size`, `--follow-symlinks`
- `prune --dry-run`, `--purge`, `--grace-days`, `--yes`, `--force`
- `export --format json` and `export -` (stdout)
- `-q/--quiet`, `-v/--verbose`, and `--db` accepted before or after the command
- Library stats now show unwatched count, average rating and missing entries
- Watch dates (`watched_at`)

### Changed
- A moved or remounted library is recognised by file fingerprint; ratings and history are kept
- `prune` flags missing files first and deletes only after a grace period (or `--purge`), with a
  confirmation prompt and a guard against an unmounted drive
- Re-scanning refreshes size, title and year of known files
- Scanning skips samples, trailers, extras, hidden/NAS folders, extra discs and files under 50 MB;
  unreadable files no longer abort a scan
- Title parsing strips release noise (`1080p`, `BluRay`, `x265`...), `[tags]` and `{tags}`, and falls
  back to the folder name for generic filenames such as `movie.mkv`
- Whole scans are written in a single transaction (much faster on large libraries)
- Exports are written atomically; errors print a clean message instead of a traceback
- Database upgrades use versioned migrations; the database uses WAL mode
- Version number lives only in `homereel/__init__.py`

### Fixed
- `LIKE` wildcards (`%`, `_`) in a search are now matched literally
- `rate_movie` no longer accepts `True` as a rating
- Database connections are always closed

## 0.1.0
- Initial release: scan, list, watch, rate, stats, prune, CSV export
