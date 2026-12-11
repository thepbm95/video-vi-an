"""Defence in depth for `resolve_under_data_root`: Windows-only path tricks."""

from pathlib import Path

import pytest

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_root=tmp_path)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "relative",
    [
        "uploads/clip.mp4:hidden",  # alternate data stream
        "uploads/x:ads",
        "x:ads",
        "uploads/clip.mp4:$DATA",
        "C:evil.txt",  # drive-relative
        "CON",
        "con",
        "NUL.txt",
        "uploads/aux.tar.gz",
        "uploads/COM1",
        "uploads/lpt9.log",
        "PRN",
        "uploads/trailing-dot.",
        "uploads/trailing-space ",
        "uploads\\back\\NUL",
        "uploads/dir./file.mp4",
        "uploads/COM¹",  # superscript digits are reserved too
        "COM².txt",
        "uploads/lpt³",
    ],
)
def test_windows_tricks_are_refused(tmp_path: Path, relative: str) -> None:
    with pytest.raises(UnsafePathError):
        resolve_under_data_root(relative, settings=_settings(tmp_path))


@pytest.mark.parametrize(
    "relative",
    [
        "uploads/clip.mp4",
        "projects/a/../b/out.mp4",
        "connection/comet.txt",  # starts like con/com but is not reserved
        "COM10/file",
        "console.log",
        "uploads/.hidden",
        "uploads/file.name.with.dots.mp4",
    ],
)
def test_ordinary_paths_still_resolve(tmp_path: Path, relative: str) -> None:
    resolved = resolve_under_data_root(relative, settings=_settings(tmp_path))
    assert resolved.is_relative_to(tmp_path.resolve())


def test_an_absolute_path_inside_the_data_root_keeps_working(tmp_path: Path) -> None:
    inside = tmp_path / "uploads" / "a.mp4"
    resolved = resolve_under_data_root(str(inside), settings=_settings(tmp_path))
    assert resolved == inside.resolve()
