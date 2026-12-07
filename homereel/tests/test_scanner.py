import os

import pytest

from homereel.scanner import (
    file_fingerprint,
    parse_filename,
    scan_folder,
    split_part,
)
from tests.conftest import make_video


@pytest.mark.parametrize(
    "stem, expected",
    [
        ("Dune.Part.Two.2024.2160p.WEB-DL", ("Dune Part Two", 2024)),
        ("Oppenheimer (2023)", ("Oppenheimer", 2023)),
        ("Everything.Everywhere.All.at.Once.2022.1080p.BluRay.x264", ("Everything Everywhere All at Once", 2022)),
        ("Spider-Man.Across.the.Spider-Verse.2023.2160p", ("Spider-Man Across the Spider-Verse", 2023)),
        ("Anora (2024) [YTS]", ("Anora", 2024)),
        ("Poor Things (2023) {edition-Director's Cut}", ("Poor Things", 2023)),
        ("Mickey 17 (2025)", ("Mickey 17", 2025)),
        # no year: the title is cut at the first release-noise token
        ("Top.Gun.Maverick.1080p.BluRay.x265", ("Top Gun Maverick", None)),
        ("Sinners", ("Sinners", None)),
    ],
)
def test_parse_filename(stem, expected):
    assert parse_filename(stem) == expected


def test_title_that_is_only_a_year_is_not_lost():
    assert parse_filename("2021") == ("2021", None)


def test_year_like_number_in_a_title_is_kept_when_it_cannot_be_a_release_year():
    # made-up title: 2099 is in the future, so it is part of the title
    assert parse_filename("Some.Future.Film.2099.1080p") == ("Some Future Film 2099", None)


def test_split_part():
    assert split_part("Barbie.2023.CD2") == ("Barbie.2023", 2)
    assert split_part("Barbie 2023 disc 1") == ("Barbie 2023", 1)
    # "Part 2" is a legitimate title ending and must not be treated as an extra disc
    assert split_part("Dune Part 2") == ("Dune Part 2", None)


def test_scan_finds_recursively_and_fills_new_fields(library_dir):
    movies = list(scan_folder(library_dir, min_size_bytes=0))
    by_title = {m.title: m for m in movies}
    assert set(by_title) == {"Dune Part Two", "Oppenheimer", "Everything Everywhere All at Once", "Anora"}
    assert by_title["Anora"].year == 2024  # from the folder name, since the file is 'movie.mkv'
    opp = by_title["Oppenheimer"]
    assert opp.rel_path == "Oppenheimer (2023)/Oppenheimer (2023).mp4"
    assert opp.path.endswith("Oppenheimer (2023).mp4") and os.path.isabs(opp.path)
    assert opp.size_bytes == 3000 and opp.mtime > 0


def test_scan_ignores_non_video_files(library_dir):
    (library_dir / "notes.txt").write_text("hello")
    (library_dir / "poster.jpg").write_bytes(b"\xff\xd8")
    assert len(list(scan_folder(library_dir, min_size_bytes=0))) == 4


def test_scan_skips_samples_extras_hidden_and_nas_clutter(tmp_path):
    root = tmp_path / "lib"
    make_video(root / "Barbie.2023.1080p.mkv")
    make_video(root / "sample.mkv")
    make_video(root / "Barbie.2023.1080p-sample.mkv")
    make_video(root / "Barbie.2023.trailer.mp4")
    make_video(root / "Extras" / "Making.of.Barbie.mkv")
    make_video(root / "@eaDir" / "Barbie.2023.mkv")
    make_video(root / ".hidden" / "Nope.2022.mkv")
    skipped = []
    movies = list(scan_folder(root, min_size_bytes=0, on_skip=lambda p, why: skipped.append((p.name, why))))
    assert [m.title for m in movies] == ["Barbie"]
    assert {name for name, _ in skipped} >= {"sample.mkv", "Extras", "@eaDir", ".hidden"}


def test_a_title_containing_the_word_trailer_is_not_a_trailer(tmp_path):
    root = tmp_path / "lib"
    make_video(root / "The.Trailer.Park.Mystery.2022.mkv")  # made-up title
    assert [m.title for m in scan_folder(root, min_size_bytes=0)] == ["The Trailer Park Mystery"]


def test_scan_keeps_only_first_disc_of_multipart_movies(tmp_path):
    root = tmp_path / "lib"
    make_video(root / "Nope.2022.CD1.avi")
    make_video(root / "Nope.2022.CD2.avi")
    movies = list(scan_folder(root, min_size_bytes=0))
    assert [m.title for m in movies] == ["Nope"]


def test_min_size_filters_small_files(tmp_path):
    root = tmp_path / "lib"
    make_video(root / "Challengers.2024.mkv", size=100)
    make_video(root / "Civil.War.2024.mkv", size=5000)
    assert [m.title for m in scan_folder(root, min_size_bytes=1000)] == ["Civil War"]


def test_generic_filename_at_the_scan_root_keeps_its_own_name(tmp_path):
    root = tmp_path / "lib"
    make_video(root / "movie.mkv")
    assert [m.title for m in scan_folder(root, min_size_bytes=0)] == ["movie"]


def test_broken_symlink_is_reported_not_fatal(tmp_path):
    root = tmp_path / "lib"
    make_video(root / "Wicked.2024.mkv")
    try:
        os.symlink(tmp_path / "does-not-exist.mkv", root / "Broken.2023.mkv")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    errors = []
    movies = list(scan_folder(root, min_size_bytes=0, on_error=lambda p, e: errors.append(p.name)))
    assert [m.title for m in movies] == ["Wicked"]
    assert errors == ["Broken.2023.mkv"]


def test_symlinked_folders_only_followed_when_asked(tmp_path):
    outside = tmp_path / "outside"
    make_video(outside / "Furiosa.2024.mkv")
    root = tmp_path / "lib"
    root.mkdir()
    try:
        os.symlink(outside, root / "linked", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    assert list(scan_folder(root, min_size_bytes=0)) == []
    assert len(list(scan_folder(root, min_size_bytes=0, follow_symlinks=True))) == 1


def test_not_a_folder_raises(tmp_path):
    with pytest.raises(NotADirectoryError):
        list(scan_folder(tmp_path / "nope"))


def test_fingerprint_is_stable_across_locations_and_sensitive_to_content(tmp_path):
    a = make_video(tmp_path / "a" / "Dune.2021.mkv", size=300_000, seed="dune")
    b = tmp_path / "b" / "Renamed.mkv"
    b.parent.mkdir()
    b.write_bytes(a.read_bytes())
    other = make_video(tmp_path / "c.mkv", size=300_000, seed="different")
    assert file_fingerprint(a) == file_fingerprint(b)
    assert file_fingerprint(a) != file_fingerprint(other)
    assert file_fingerprint(a) != file_fingerprint(make_video(tmp_path / "d.mkv", size=300_001, seed="dune"))
