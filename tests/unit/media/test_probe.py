from pathlib import Path

import pytest
from tests.helpers import media_factory

from vian_studio.config import Settings
from vian_studio.domain.errors import InvalidMediaError
from vian_studio.media.ffmpeg import (
    MediaToolNotFoundError,
    MediaToolTimeoutError,
    resolve_tools,
    run_tool,
)
from vian_studio.media.probe import MediaProbe, parse_probe_output


@pytest.fixture
def probe(tmp_path: Path) -> MediaProbe:
    media_factory.ffmpeg_binary()  # skips when ffmpeg is missing
    return MediaProbe(resolve_tools(Settings(_env_file=None, data_root=tmp_path)))


def test_probe_two_scene_clip_reports_duration_fps_and_audio(
    probe: MediaProbe, tmp_path: Path
) -> None:
    info = probe.probe(media_factory.two_scenes_with_audio(tmp_path / "two.mp4"))

    assert abs(info.duration_ms - 3000) <= 100
    assert info.fps == pytest.approx(24.0)
    assert (info.width, info.height) == (160, 120)
    assert info.rotation == 0
    assert info.has_audio is True
    assert info.video_codec == "h264"
    assert info.is_vfr is False


def test_probe_detects_missing_audio(probe: MediaProbe, tmp_path: Path) -> None:
    info = probe.probe(media_factory.no_audio(tmp_path / "silent.mp4"))

    assert info.has_audio is False
    assert info.audio_codec is None


def test_probe_reads_rotation_and_swaps_display_size(probe: MediaProbe, tmp_path: Path) -> None:
    info = probe.probe(media_factory.rotated(tmp_path / "rot.mp4", rotation=90))

    assert info.rotation in (90, 270)
    assert (info.width, info.height) == (160, 120)
    assert (info.display_width, info.display_height) == (120, 160)


def test_probe_flags_variable_frame_rate(probe: MediaProbe, tmp_path: Path) -> None:
    info = probe.probe(media_factory.vfr_like(tmp_path / "vfr.mp4"))

    assert info.is_vfr is True
    assert 20.0 <= info.fps <= 26.0  # average rate, not the 1/90000 timebase


def test_probe_corrupt_input_raises_invalid_media_with_sanitized_output(
    probe: MediaProbe, tmp_path: Path
) -> None:
    secret_dir = tmp_path / "token=abc123secret"
    secret_dir.mkdir()
    bad = media_factory.corrupt(secret_dir / "broken.mp4")

    with pytest.raises(InvalidMediaError) as excinfo:
        probe.probe(bad)

    message = str(excinfo.value)
    assert "broken.mp4" in message
    assert str(secret_dir) not in message
    assert "abc123secret" not in message
    assert len(message) <= 1000


def test_probe_missing_file_is_invalid_media(probe: MediaProbe, tmp_path: Path) -> None:
    with pytest.raises(InvalidMediaError):
        probe.probe(tmp_path / "missing.mp4")


def test_resolve_tools_rejects_missing_override(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_root=tmp_path, ffmpeg_path=tmp_path / "nope.exe")

    with pytest.raises(MediaToolNotFoundError):
        resolve_tools(settings)


def test_run_tool_kills_process_on_timeout(tmp_path: Path) -> None:
    tools = resolve_tools(Settings(_env_file=None, data_root=tmp_path))
    endless = [tools.ffmpeg, "-nostdin", "-f", "lavfi", "-i", "testsrc", "-f", "null", "-"]

    with pytest.raises(MediaToolTimeoutError):
        run_tool(endless, timeout=0.5)


def test_probe_mkv_derives_video_duration_from_packets_not_container(
    probe: MediaProbe, tmp_path: Path
) -> None:
    info = probe.probe(media_factory.long_audio(tmp_path / "long.mkv"))

    assert abs(info.duration_ms - 5000) <= 100  # container = longest stream (audio)
    assert info.video_duration_ms is not None
    assert abs(info.video_duration_ms - 3000) <= 100


def test_parse_probe_output_leaves_unknown_video_duration_unknown() -> None:
    data = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 16, "height": 16,
             "r_frame_rate": "24/1", "avg_frame_rate": "24/1"},
        ],
        "format": {"duration": "5.0"},
    }  # fmt: skip

    info = parse_probe_output(data, "clip.mkv")

    assert info.duration_ms == 5000
    assert info.video_duration_ms is None
