import pytest

from vian_studio.domain.errors import InvalidMediaError
from vian_studio.media.analysis_service import check_proxy_duration
from vian_studio.media.probe import MediaInfo


def _info(video_ms: int | None) -> MediaInfo:
    return MediaInfo(
        duration_ms=video_ms or 5000,
        video_duration_ms=video_ms,
        audio_duration_ms=None,
        width=16,
        height=16,
        fps=24.0,
        nominal_fps=24.0,
        rotation=0,
        has_audio=False,
        video_codec="h264",
        audio_codec=None,
        bit_rate=None,
    )


@pytest.mark.parametrize(
    ("expected", "actual", "ok"),
    [
        (3000, 3400, True),  # within the 500 ms floor
        (3000, 3600, False),
        (60_000, 61_700, True),  # within 3 %
        (100_000, 98_500, True),  # 1.5 s < 2 s cap
        (100_000, 97_500, False),  # 2.5 s < 3 % but above the 2 s cap
    ],
)
def test_proxy_duration_tolerance_is_capped(expected: int, actual: int, ok: bool) -> None:
    if ok:
        check_proxy_duration("clip.mp4", _info(expected), _info(actual))
    else:
        with pytest.raises(InvalidMediaError, match="proxy duration"):
            check_proxy_duration("clip.mp4", _info(expected), _info(actual))


def test_unknown_source_video_duration_skips_the_check() -> None:
    check_proxy_duration("clip.mkv", _info(None), _info(1000))
