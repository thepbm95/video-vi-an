from pathlib import Path

import pytest
from PIL import Image, ImageFilter

from vian_studio.media.quality import QualityAnalyzer, keyframe_luma
from vian_studio.media.scene_detector import SceneSpan

SPAN = SceneSpan(start_ms=0, end_ms=1000)


def _checkerboard(size: int = 128, cell: int = 8) -> Image.Image:
    image = Image.new("RGB", (size, size))
    for y in range(size):
        for x in range(size):
            on = (x // cell + y // cell) % 2 == 0
            image.putpixel((x, y), (230, 200, 120) if on else (40, 60, 30))
    return image


def _save(image: Image.Image, path: Path) -> Path:
    image.save(path, format="WEBP", quality=90)
    return path


def _frames(tmp_path: Path, image: Image.Image) -> list[Path]:
    return [_save(image, tmp_path / f"keyframe_0{i}.webp") for i in (1, 2, 3)]


def _in_unit_range(*values: float) -> bool:
    return all(0.0 <= value <= 1.0 for value in values)


def test_sharp_bright_scene_is_accepted(tmp_path: Path) -> None:
    scores = QualityAnalyzer().score(SPAN, _frames(tmp_path, _checkerboard()))

    assert _in_unit_range(scores.sharpness, scores.blur, scores.brightness, scores.darkness)
    assert scores.blur < 0.5
    assert scores.blocked is False
    assert scores.reasons == []


def test_blurred_scene_scores_blurrier_than_sharp(tmp_path: Path) -> None:
    sharp_dir, soft_dir = tmp_path / "sharp", tmp_path / "soft"
    sharp_dir.mkdir()
    soft_dir.mkdir()
    analyzer = QualityAnalyzer()

    sharp = analyzer.score(SPAN, _frames(sharp_dir, _checkerboard()))
    soft = analyzer.score(
        SPAN, _frames(soft_dir, _checkerboard().filter(ImageFilter.GaussianBlur(4)))
    )

    assert _in_unit_range(soft.blur, soft.sharpness)
    assert soft.blur > sharp.blur


def test_flat_scene_is_blocked_as_severe_blur(tmp_path: Path) -> None:
    scores = QualityAnalyzer().score(SPAN, _frames(tmp_path, Image.new("RGB", (64, 64), "gray")))

    assert scores.blur == pytest.approx(1.0)
    assert scores.blocked is True
    assert "blur" in scores.reasons


def test_black_scene_is_blocked_as_dark(tmp_path: Path) -> None:
    scores = QualityAnalyzer().score(SPAN, _frames(tmp_path, Image.new("RGB", (64, 64), "black")))

    assert _in_unit_range(scores.brightness, scores.darkness)
    assert scores.darkness > 0.9
    assert scores.blocked is True
    assert "dark" in scores.reasons


def test_unreadable_keyframe_blocks_scene_as_corrupt(tmp_path: Path) -> None:
    frames = _frames(tmp_path, _checkerboard())
    frames[1].write_bytes(b"not an image")

    scores = QualityAnalyzer().score(SPAN, [*frames, tmp_path / "missing.webp"])

    assert scores.blocked is True
    assert "corrupt" in scores.reasons
    assert _in_unit_range(scores.sharpness, scores.blur, scores.brightness, scores.darkness)


def test_no_keyframes_is_corrupt() -> None:
    scores = QualityAnalyzer().score(SPAN, [])

    assert scores.blocked is True
    assert scores.reasons == ["corrupt"]


def test_scores_serialize_to_json_dict(tmp_path: Path) -> None:
    data = QualityAnalyzer().score(SPAN, _frames(tmp_path, _checkerboard())).to_json()

    assert set(data) >= {"sharpness", "blur", "brightness", "darkness", "blocked", "reasons"}


def test_keyframe_luma_of_a_white_picture_is_full_and_all_clipped(tmp_path: Path) -> None:
    paths = _frames(tmp_path, Image.new("RGB", (64, 64), (255, 255, 255)))
    mean, clipped = keyframe_luma(paths) or (0.0, 0.0)
    assert mean == pytest.approx(255, abs=1.5)
    assert clipped == pytest.approx(1.0)


def test_keyframe_luma_of_a_mid_grey_picture_has_nothing_clipped(tmp_path: Path) -> None:
    paths = _frames(tmp_path, Image.new("RGB", (64, 64), (128, 128, 128)))
    mean, clipped = keyframe_luma(paths) or (0.0, 1.0)
    assert mean == pytest.approx(128, abs=2)
    assert clipped == 0.0


def test_keyframe_luma_averages_the_frames_and_skips_unreadable_ones(tmp_path: Path) -> None:
    white = _save(Image.new("RGB", (32, 32), (255, 255, 255)), tmp_path / "w.webp")
    black = _save(Image.new("RGB", (32, 32), (0, 0, 0)), tmp_path / "b.webp")
    broken = tmp_path / "broken.webp"
    broken.write_bytes(b"not an image")
    mean, clipped = keyframe_luma([white, black, broken, tmp_path / "missing.webp"]) or (0.0, 0.0)
    assert mean == pytest.approx(127.5, abs=2)
    assert clipped == pytest.approx(0.5)


def test_keyframe_luma_is_none_without_a_readable_frame(tmp_path: Path) -> None:
    assert keyframe_luma([]) is None
    assert keyframe_luma([tmp_path / "missing.webp"]) is None
