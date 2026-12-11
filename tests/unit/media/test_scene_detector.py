from pathlib import Path

import pytest
from tests.helpers import media_factory

from vian_studio.media.scene_detector import (
    DETECTOR_ADAPTIVE,
    DETECTOR_CONTENT,
    SceneDetector,
    SceneSpan,
)


@pytest.fixture
def two_scenes(tmp_path: Path) -> Path:
    media_factory.ffmpeg_binary()
    return media_factory.two_scenes_with_audio(tmp_path / "two.mp4")


def test_adaptive_detector_finds_the_hard_cut(two_scenes: Path) -> None:
    spans = SceneDetector().detect(two_scenes)

    assert len(spans) == 2
    assert {span.detector for span in spans} == {DETECTOR_ADAPTIVE}
    assert spans[0].start_ms == 0 and spans[-1].end_ms == pytest.approx(3000, abs=100)
    assert spans[0].end_ms == spans[1].start_ms


def test_content_detector_is_the_fallback_when_adaptive_finds_one_scene(two_scenes: Path) -> None:
    spans = SceneDetector(adaptive_threshold=10_000.0).detect(two_scenes)

    assert len(spans) == 2
    assert {span.detector for span in spans} == {DETECTOR_CONTENT}


def test_single_shot_clip_yields_one_span_covering_it(tmp_path: Path) -> None:
    media_factory.ffmpeg_binary()
    clip = media_factory.no_audio(tmp_path / "one.mp4")

    spans = SceneDetector().detect(clip)

    assert [(s.start_ms, s.end_ms) for s in spans] == [(0, 1000)]


def test_scene_span_rejects_empty_ranges() -> None:
    with pytest.raises(ValueError):
        SceneSpan(500, 500)


def test_os_errors_propagate_for_retry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from vian_studio.domain.errors import InvalidMediaError
    from vian_studio.media import scene_detector

    def busy(_path: str) -> None:
        raise PermissionError("file is locked by another process")

    def broken(_path: str) -> None:
        raise RuntimeError("codec exploded")

    monkeypatch.setattr(scene_detector, "open_video", busy)
    with pytest.raises(PermissionError):
        SceneDetector().detect(tmp_path / "proxy.mp4")

    monkeypatch.setattr(scene_detector, "open_video", broken)
    with pytest.raises(InvalidMediaError):
        SceneDetector().detect(tmp_path / "proxy.mp4")


def test_os_error_while_decoding_propagates(
    monkeypatch: pytest.MonkeyPatch, two_scenes: Path
) -> None:
    from vian_studio.domain.errors import InvalidMediaError
    from vian_studio.media import scene_detector

    def locked(self: object, **_kwargs: object) -> None:
        raise OSError("read failed: device not ready")

    monkeypatch.setattr(scene_detector.SceneManager, "detect_scenes", locked)
    with pytest.raises(OSError, match="device not ready"):
        SceneDetector().detect(two_scenes)

    def broken(self: object, **_kwargs: object) -> None:
        raise RuntimeError("decoder state corrupt")

    monkeypatch.setattr(scene_detector.SceneManager, "detect_scenes", broken)
    with pytest.raises(InvalidMediaError):
        SceneDetector().detect(two_scenes)
