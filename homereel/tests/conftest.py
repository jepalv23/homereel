"""Shared test helpers."""

from pathlib import Path

import pytest


def make_video(path: Path, size: int = 2048, seed: str = "") -> Path:
    """Create a fake video file with deterministic, seed-dependent content."""
    path.parent.mkdir(parents=True, exist_ok=True)
    unit = (seed or path.stem).encode() or b"x"
    path.write_bytes((unit * (size // len(unit) + 1))[:size])
    return path


@pytest.fixture
def library_dir(tmp_path):
    """A small, messy movie folder using real-world style names."""
    root = tmp_path / "movies"
    make_video(root / "Dune.Part.Two.2024.2160p.WEB-DL.mkv", 4000)
    make_video(root / "Oppenheimer (2023)" / "Oppenheimer (2023).mp4", 3000)
    make_video(root / "Everything.Everywhere.All.at.Once.2022.1080p.BluRay.x264.mkv", 5000)
    make_video(root / "Anora (2024)" / "movie.mkv", 2500)  # generic name -> uses the folder name
    return root
