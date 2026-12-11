"""Text in the frames a carousel shows (sources/frame_text.py)."""

import pytest

from vian_studio.config import Settings
from vian_studio.intelligence.protocols import OcrSpan
from vian_studio.sources import frame_text
from vian_studio.sources.frame_text import (
    HEAVY_TEXT_NOTICE,
    SWIRL_TEXT_SHARE,
    SWIRL_TEXT_WORDS,
    frame_has_text,
    frame_ocr,
    heavy_text,
    ocr_available,
    scene_has_heavy_text,
)


def span(text: str, confidence: float) -> OcrSpan:
    return OcrSpan(text, confidence, ((0, 0), (10, 0), (10, 10), (0, 10)))


def test_a_confident_reading_of_two_characters_or_more_is_text() -> None:
    assert frame_has_text([span("Trang", 0.68)])
    assert frame_has_text([span("OK", 0.9)])
    assert frame_has_text([span("a", 0.9), span("12", 0.8)])


def test_noise_and_single_marks_are_not_text() -> None:
    assert not frame_has_text([])
    assert not frame_has_text([span("Tr ,", 0.33)])  # the OCR's guess at a texture
    assert not frame_has_text([span("a", 0.99), span("-", 0.99), span("  ", 0.99)])
    assert frame_has_text([span("Tr ,", 0.33)], min_confidence=0.3)


def test_without_the_package_or_with_the_provider_off_there_is_no_engine(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    off = Settings(_env_file=None, ocr_provider="none")
    assert ocr_available(off) is False and frame_ocr(off) is None
    on = Settings(_env_file=None, ocr_provider="easyocr")
    monkeypatch.setattr(frame_text, "find_spec", lambda name: None)
    assert ocr_available(on) is False
    with caplog.at_level("WARNING"):
        assert frame_ocr(on) is None
    assert "not checked for text" in caplog.text


def test_scene_has_heavy_text_uses_swirl_threshold_and_exempts_animated_and_flow() -> None:
    def size_of(_: str) -> tuple[int, int]:
        return (1000, 1000)

    words = [{"text": "một hai ba", "keyframe": "k1.webp"}]
    assert SWIRL_TEXT_WORDS == 3 and SWIRL_TEXT_SHARE == 0.015
    assert heavy_text(words, size_of)
    assert scene_has_heavy_text(words, size_of, origin=None)
    assert not scene_has_heavy_text(words, size_of, origin="animated")
    assert not scene_has_heavy_text(words, size_of, origin="flow")

    box_area = SWIRL_TEXT_SHARE * 1000 * 1000
    side = int(box_area**0.5) + 1
    big = [
        {
            "text": "Vị An",
            "keyframe": "k1.webp",
            "box": [[0, 0], [side, 0], [side, side], [0, side]],
        }
    ]
    small = [{"text": "Vị An", "keyframe": "k1.webp", "box": [[0, 0], [40, 0], [40, 20], [0, 20]]}]
    assert scene_has_heavy_text(big, size_of)
    assert not scene_has_heavy_text(small, size_of)
    assert HEAVY_TEXT_NOTICE == "AI lưu ý: cảnh có chữ in sẵn"
