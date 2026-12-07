"""Find video files in a folder and guess title/year from the filename.

This module knows about the filesystem and filenames only. It has no
database knowledge and never prints; problems are reported through callbacks.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Iterator, Optional

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".wmv"}

# Files smaller than this are almost always samples, trailers or extras.
DEFAULT_MIN_SIZE_BYTES = 50 * 1024 * 1024

# How much of each end of a file goes into its fingerprint.
FINGERPRINT_CHUNK = 64 * 1024

YEAR_PATTERN = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")

# {edition-Director's Cut}, [YTS], [1080p] ...
TAG_GROUPS = re.compile(r"\{[^}]*\}|\[[^\]]*\]")

# Release-name noise. Deliberately conservative: only resolutions, sources and
# codecs, which are very unlikely to be part of a real title.
JUNK_TOKENS = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"(?:480|576|720|1080|1440|2160)[pi]|4k|uhd|hdr10?|blu-?ray|bdrip|brrip|"
    r"web-?dl|webrip|hdrip|dvdrip|hdtv|x26[45]|h[ .]?26[45]|hevc|xvid|remux"
    r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# 'Movie.CD2' / 'Movie disc 2'. "Part 2" is NOT matched on purpose: plenty of
# real titles end that way (e.g. "Dune Part 2" style names).
PART_SUFFIX = re.compile(r"[ ._-]+(?:cd|disc|disk)[ ._-]?(\d{1,2})$", re.IGNORECASE)

# sample.mkv, Movie-sample.mkv, Movie.trailer.mkv (but not "The Trailer Park...")
SAMPLE_NAME = re.compile(r"^sample(?:[ ._-]|$)|[ ._-](?:sample|trailer)$|^trailer$", re.IGNORECASE)

# Filenames that say nothing, so the folder name is used instead.
GENERIC_STEMS = {"movie", "video", "film", "main", "feature"}

# Folder names (lowercase) that never contain a library movie. Hidden folders
# (starting with '.') are skipped as well.
SKIP_DIR_NAMES = {
    "extras", "extra", "featurettes", "behind the scenes", "deleted scenes",
    "trailers", "sample", "samples",
    "@eadir", "#recycle", "lost+found", "$recycle.bin", "system volume information",
}  # fmt: skip

SkipCallback = Callable[[Path, str], None]
ErrorCallback = Callable[[Path, OSError], None]


@dataclass
class MovieFile:
    title: str
    year: Optional[int]
    path: str
    size_bytes: int
    rel_path: str = ""  # path relative to the scanned folder (survives remounts)
    mtime: float = 0.0
    fingerprint: Optional[str] = None  # filled in by the caller, see file_fingerprint()


def parse_filename(stem: str, max_year: Optional[int] = None) -> tuple[str, Optional[int]]:
    """Turn 'Dune.Part.Two.2024.2160p' or 'Oppenheimer (2023)' into (title, year).

    Years later than `max_year` (default: next year) are not treated as release
    years, so a title that contains a number stays intact.
    """
    if max_year is None:
        max_year = date.today().year + 1

    text = TAG_GROUPS.sub(" ", stem)
    year: Optional[int] = None
    title_part = text
    for match in reversed(list(YEAR_PATTERN.finditer(text))):
        if int(match.group(1)) > max_year:
            continue
        candidate = text[: match.start()]
        if candidate.strip(" ([-._"):  # avoid empty titles like '2021.mkv'
            title_part = candidate
            year = int(match.group(1))
            break

    title = re.sub(r"[._]+", " ", title_part)
    junk = JUNK_TOKENS.search(title)
    if junk and title[: junk.start()].strip(" ([-"):
        title = title[: junk.start()]
    title = re.sub(r"\s+", " ", title).strip(" ([-")
    return title, year


def split_part(stem: str) -> tuple[str, Optional[int]]:
    """Split 'Movie.CD2' into ('Movie', 2). Returns (stem, None) if no part marker."""
    match = PART_SUFFIX.search(stem)
    if match:
        return stem[: match.start()], int(match.group(1))
    return stem, None


def file_fingerprint(path: Path, chunk: int = FINGERPRINT_CHUNK) -> str:
    """Cheap content fingerprint: size plus the first and last `chunk` bytes.

    Reads at most 2 * chunk bytes, so it is fast even on a NAS. Used to
    recognise the same file after a folder was renamed or a drive remounted.
    """
    size = os.path.getsize(path)
    digest = hashlib.sha1(usedforsecurity=False)
    digest.update(str(size).encode())
    with open(path, "rb") as fh:
        if size <= 2 * chunk:
            digest.update(fh.read())
        else:
            digest.update(fh.read(chunk))
            fh.seek(size - chunk)
            digest.update(fh.read(chunk))
    return digest.hexdigest()


def _skip_dir(name: str) -> bool:
    return name.startswith(".") or name.lower() in SKIP_DIR_NAMES


def scan_folder(
    folder: Path,
    *,
    min_size_bytes: int = DEFAULT_MIN_SIZE_BYTES,
    follow_symlinks: bool = False,
    on_skip: Optional[SkipCallback] = None,
    on_error: Optional[ErrorCallback] = None,
) -> Iterator[MovieFile]:
    """Yield a MovieFile for every video found under `folder` (recursive).

    Files that look like samples, trailers, extras, extra discs of a multi-part
    movie, or that are smaller than `min_size_bytes` are skipped (reported via
    `on_skip(path, reason)`). Unreadable files or folders never abort the scan;
    they are reported via `on_error(path, exception)`.
    """
    root = Path(folder)
    if not root.is_dir():
        raise NotADirectoryError(f"Not a folder: {folder}")
    root = root.resolve()

    def walk_error(exc: OSError) -> None:
        if on_error:
            on_error(Path(exc.filename) if exc.filename else root, exc)

    for dirpath, dirnames, filenames in os.walk(root, followlinks=follow_symlinks, onerror=walk_error):
        kept = []
        for name in sorted(dirnames):
            if _skip_dir(name):
                if on_skip:
                    on_skip(Path(dirpath) / name, "ignored folder")
            else:
                kept.append(name)
        dirnames[:] = kept  # prune the walk in place

        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue

            stem, part = split_part(path.stem)
            if SAMPLE_NAME.search(stem):
                if on_skip:
                    on_skip(path, "sample or trailer")
                continue
            if part is not None and part > 1:
                if on_skip:
                    on_skip(path, f"extra disc of a multi-part movie (part {part})")
                continue

            try:
                info = path.stat()
            except OSError as exc:  # broken symlink, vanished file, permissions...
                if on_error:
                    on_error(path, exc)
                continue
            if not path.is_file():
                continue
            if info.st_size < min_size_bytes:
                if on_skip:
                    on_skip(path, f"smaller than {min_size_bytes} bytes")
                continue

            parse_from = stem
            if stem.lower() in GENERIC_STEMS and Path(dirpath) != root:
                parse_from = Path(dirpath).name  # 'Barbie (2023)/movie.mkv'
            title, year = parse_filename(parse_from)

            yield MovieFile(
                title=title,
                year=year,
                path=str(path),
                size_bytes=info.st_size,
                rel_path=path.relative_to(root).as_posix(),
                mtime=info.st_mtime,
            )
