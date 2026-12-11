"""`strip_audio`: a clip from Flow carries sound that cannot be turned off; at import only the
picture is kept (copied as it is), and the source file is left alone."""

from pathlib import Path

import pytest
from tests.helpers.media_factory import no_audio, two_scenes_with_audio
from tests.helpers.scenes import make_settings

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import MediaCommandError, resolve_tools, run_tool, strip_audio


def streams(settings: Settings, path: Path) -> list[str]:
    tools = resolve_tools(settings)
    out = run_tool(
        [tools.ffprobe, "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
         str(path)]
    )  # fmt: skip
    return [line.strip() for line in out.decode().splitlines() if line.strip()]


def duration(settings: Settings, path: Path) -> float:
    tools = resolve_tools(settings)
    out = run_tool(
        [tools.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=duration", "-of", "csv=p=0", str(path)]
    )  # fmt: skip
    return float(out.decode().strip())


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


def test_the_audio_is_cut_and_the_picture_is_kept(tmp_path: Path, settings: Settings) -> None:
    source = two_scenes_with_audio(tmp_path / "flow.mp4")
    assert streams(settings, source) == ["video", "audio"]
    target = tmp_path / "out" / "clean.mp4"
    strip_audio(resolve_tools(settings), source, target)
    assert streams(settings, target) == ["video"]
    assert abs(duration(settings, target) - duration(settings, source)) < 0.1
    assert streams(settings, source) == ["video", "audio"]  # the source is only read
    assert [p.name for p in target.parent.iterdir()] == ["clean.mp4"]  # no temp file left


def test_a_clip_with_no_audio_is_copied_the_same_way(tmp_path: Path, settings: Settings) -> None:
    source = no_audio(tmp_path / "silent.mp4")
    target = tmp_path / "clean.mp4"
    strip_audio(resolve_tools(settings), source, target)
    assert streams(settings, target) == ["video"]


def test_an_unreadable_file_fails_and_leaves_nothing(tmp_path: Path, settings: Settings) -> None:
    source = tmp_path / "bad.mp4"
    source.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 64)
    target = tmp_path / "clean.mp4"
    with pytest.raises(MediaCommandError):
        strip_audio(resolve_tools(settings), source, target)
    assert not target.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["bad.mp4"]
