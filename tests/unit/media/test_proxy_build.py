from pathlib import Path

import pytest
from tests.helpers import media_factory

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import build_proxy, resolve_tools
from vian_studio.media.probe import MediaProbe


@pytest.mark.parametrize("duration_ms", [None, 1000])
def test_build_proxy_without_audio_adds_silence_matching_the_video(
    tmp_path: Path, duration_ms: int | None
) -> None:
    media_factory.ffmpeg_binary()
    tools = resolve_tools(Settings(_env_file=None, data_root=tmp_path))
    source = media_factory.no_audio(tmp_path / "silent.mp4")
    target = tmp_path / "proxy" / "analysis.mp4"

    build_proxy(tools, source, target, has_audio=False, duration_ms=duration_ms)

    info = MediaProbe(tools).probe(target)
    assert info.has_audio is True
    assert info.video_duration_ms is not None and abs(info.video_duration_ms - 1000) <= 100
    assert info.audio_duration_ms is not None and abs(info.audio_duration_ms - 1000) <= 150
    assert media_factory.mean_volume_db(target) < -80.0


@pytest.mark.parametrize("duration_ms", [None, 3000])
def test_build_proxy_keeps_real_audio(tmp_path: Path, duration_ms: int | None) -> None:
    media_factory.ffmpeg_binary()
    tools = resolve_tools(Settings(_env_file=None, data_root=tmp_path))
    source = media_factory.long_audio(tmp_path / "long.mkv")
    target = tmp_path / "proxy" / "analysis.mp4"

    build_proxy(tools, source, target, has_audio=True, duration_ms=duration_ms)

    info = MediaProbe(tools).probe(target)
    assert info.video_duration_ms is not None and abs(info.video_duration_ms - 3000) <= 150
    assert media_factory.mean_volume_db(target) > -50.0
