"""The 4-frame strip the planner shows the AI in place of a scene's middle keyframe
(planning/scene_strip.py, cut-and-join T3a): 4 evenly spaced moments of the scene, joined in a 2x2
grid that has the shape (and the size) of one keyframe, so the picture budget does not grow."""

import io
from pathlib import Path

import pytest
from PIL import Image
from tests.helpers.media_factory import _run, ffmpeg_binary  # noqa: F401

from vian_studio.ai.claude_cli import prepare_images
from vian_studio.media.ffmpeg import FfmpegTools, MediaCommandError
from vian_studio.planning import scene_strip
from vian_studio.planning.scene_strip import (
    STRIP_FRAMES,
    compose_strip,
    ensure_strip,
    strip_file_name,
    strip_times,
)

COLORS = [(220, 30, 30), (30, 200, 30), (30, 30, 220), (230, 220, 30)]


def solid(color: tuple[int, int, int], size: tuple[int, int] = (576, 1024)) -> Image.Image:
    return Image.new("RGB", size, color)


# ---- which moments ---------------------------------------------------------------------------


def test_four_moments_evenly_spread_and_strictly_inside_the_scene() -> None:
    times = strip_times(10_000, 14_000)
    assert len(times) == STRIP_FRAMES == 4
    assert times == [10_500, 11_500, 12_500, 13_500]  # the middle of each quarter
    gaps = {b - a for a, b in zip(times, times[1:], strict=False)}
    assert len(gaps) == 1


@pytest.mark.parametrize("span", [(0, 40), (500, 520), (0, 3), (7, 7)])
def test_a_tiny_scene_still_gives_four_increasing_times_not_before_its_start(
    span: tuple[int, int],
) -> None:
    start, end = span
    times = strip_times(start, end)
    assert len(times) == 4
    assert times == sorted(times)
    assert start <= times[0] and times[-1] <= max(end, start)


# ---- the picture -----------------------------------------------------------------------------


def test_the_grid_reads_in_time_order_left_to_right_then_top_to_bottom() -> None:
    strip = compose_strip([solid(color) for color in COLORS], long_side=768)
    width, height = strip.size
    centres = [
        (width // 4, height // 4),
        (3 * width // 4, height // 4),
        (width // 4, 3 * height // 4),
        (3 * width // 4, 3 * height // 4),
    ]
    for centre, color in zip(centres, COLORS, strict=True):
        assert strip.getpixel(centre) == color


def test_a_portrait_strip_has_the_shape_of_one_frame_and_never_exceeds_the_long_side() -> None:
    strip = compose_strip([solid(color) for color in COLORS], long_side=768)
    assert max(strip.size) <= 768
    assert abs(strip.width / strip.height - 576 / 1024) < 0.02  # the shape of a frame
    wide = compose_strip([solid(color, (1024, 576)) for color in COLORS], long_side=768)
    assert max(wide.size) <= 768
    assert abs(wide.width / wide.height - 1024 / 576) < 0.02


def test_every_cell_carries_a_small_time_mark_at_its_bottom_left() -> None:
    plain = solid((90, 90, 90))
    strip = compose_strip([plain] * 4, long_side=768)
    width, height = strip.size
    gap = scene_strip.GAP_PX
    for column, row in [(0, 0), (1, 0), (0, 1), (1, 1)]:
        cell_w, cell_h = (width - 3 * gap) // 2, (height - 3 * gap) // 2
        left = gap + column * (cell_w + gap)
        bottom = gap + row * (cell_h + gap) + cell_h - 1
        assert strip.getpixel((left + 2, bottom - 2)) == scene_strip.MARK_FILL


def test_only_four_frames_make_a_strip() -> None:
    with pytest.raises(ValueError):
        compose_strip([solid(COLORS[0])] * 3, long_side=768)


def test_the_strip_is_not_a_bigger_picture_than_one_keyframe(tmp_path: Path) -> None:
    """The budget: after the client's own resize (`prepare_images`, claude_image_max_px) a strip
    has the pixels of the middle keyframe it replaces (within 2 %), and at most twice its bytes
    for busy content (4 frames in the room of 1)."""
    import random

    rng = random.Random(3)

    def busy(size: tuple[int, int]) -> Image.Image:
        # noise on a coarse grid: compresses like a real photo does, not like a flat colour
        small = Image.new("RGB", (size[0] // 8, size[1] // 8))
        small.putdata(
            [
                (rng.randrange(256), rng.randrange(256), rng.randrange(256))
                for _ in range(small.width * small.height)
            ]
        )
        return small.resize(size, Image.Resampling.BICUBIC)

    frames = [busy((576, 1024)) for _ in range(4)]
    keyframe_file = tmp_path / "keyframe.webp"
    frames[1].save(keyframe_file, "WEBP", quality=85)
    strip_file = tmp_path / "strip.webp"
    compose_strip(frames, long_side=768).save(strip_file, "WEBP", quality=85)
    one, joined = prepare_images((keyframe_file, strip_file), tmp_path, 768)
    with Image.open(one) as a, Image.open(joined) as b:
        # the 4 px gaps make the grid ~1 % wider than the keyframe: the same budget
        assert b.width * b.height <= 1.02 * a.width * a.height
        assert max(b.size) <= 768
    assert joined.stat().st_size <= 2 * one.stat().st_size


# ---- cutting it from a clip ------------------------------------------------------------------


def _clip_of_four_colours(path: Path) -> Path:
    """A 576x1024 portrait clip: 1 s red, 1 s green, 1 s blue, 1 s yellow."""
    size = "576x1024"
    inputs: list[str] = []
    for hex_color in ("red", "0x1EC81E", "blue", "yellow"):
        inputs += ["-f", "lavfi", "-i", f"color=c={hex_color}:s={size}:r=24:d=1"]
    _run(
        [
            *inputs,
            "-filter_complex", "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-g", "12", str(path),
        ]
    )  # fmt: skip
    return path


def _tools() -> FfmpegTools:
    binary = ffmpeg_binary()
    return FfmpegTools(ffmpeg=binary, ffprobe=binary.replace("ffmpeg", "ffprobe"))


def test_a_strip_is_cut_from_the_proxy_once_and_kept(tmp_path: Path) -> None:
    proxy = _clip_of_four_colours(tmp_path / "analysis.mp4")
    scene_dir = tmp_path / "scenes" / "abc"
    strip = ensure_strip(_tools(), proxy, scene_dir, 0, 4000, long_side=768)
    assert strip is not None and strip.parent == scene_dir
    assert strip.name == strip_file_name(0, 4000)
    with Image.open(strip) as picture:
        rgb = picture.convert("RGB")
        w, h = rgb.size
        got = [
            tuple(rgb.crop((x, y, x + 1, y + 1)).tobytes())
            for x, y in [
                (w // 4, h // 4),
                (3 * w // 4, h // 4),
                (w // 4, 3 * h // 4),
                (3 * w // 4, 3 * h // 4),
            ]
        ]
    # YUV round trip: the colours are near, not equal; red / green / blue / yellow in order
    assert got[0][0] > 150 and got[0][1] < 90
    assert got[1][1] > 130 and got[1][0] < 90
    assert got[2][2] > 150 and got[2][0] < 90
    assert got[3][0] > 150 and got[3][1] > 150 and got[3][2] < 90
    mtime = strip.stat().st_mtime_ns
    # the second ask reads the kept file: even a vanished proxy does not matter
    proxy.unlink()
    again = ensure_strip(_tools(), proxy, scene_dir, 0, 4000, long_side=768)
    assert again == strip and strip.stat().st_mtime_ns == mtime


def test_another_span_of_the_same_scene_does_not_read_an_old_strip(tmp_path: Path) -> None:
    proxy = _clip_of_four_colours(tmp_path / "analysis.mp4")
    scene_dir = tmp_path / "scenes" / "abc"
    first = ensure_strip(_tools(), proxy, scene_dir, 0, 4000, long_side=768)
    second = ensure_strip(_tools(), proxy, scene_dir, 0, 2000, long_side=768)
    assert first is not None and second is not None and first != second


def test_no_proxy_means_no_strip_and_no_folder(tmp_path: Path) -> None:
    scene_dir = tmp_path / "scenes" / "abc"
    assert (
        ensure_strip(_tools(), tmp_path / "missing.mp4", scene_dir, 0, 4000, long_side=768) is None
    )
    assert not scene_dir.exists()


def test_a_frame_that_cannot_be_cut_means_no_strip_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = _clip_of_four_colours(tmp_path / "analysis.mp4")

    def broken(*_args: object, **_kwargs: object) -> bytes:
        raise MediaCommandError("ffmpeg", 1, "boom")

    monkeypatch.setattr(scene_strip, "extract_frame_png", broken)
    scene_dir = tmp_path / "scenes" / "abc"
    assert ensure_strip(_tools(), proxy, scene_dir, 0, 4000, long_side=768) is None
    assert not list(scene_dir.glob("*")) if scene_dir.exists() else True


def test_an_empty_frame_means_no_strip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = _clip_of_four_colours(tmp_path / "analysis.mp4")
    monkeypatch.setattr(scene_strip, "extract_frame_png", lambda *a, **k: b"")
    assert ensure_strip(_tools(), proxy, tmp_path / "s", 0, 4000, long_side=768) is None


def test_png_bytes_are_what_the_cut_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing but `extract_frame_png` touches ffmpeg: four PNGs in, one file out."""
    proxy = tmp_path / "analysis.mp4"
    proxy.write_bytes(b"x")
    calls: list[int] = []

    def fake(_tools: object, _video: Path, at_ms: int, **_kw: object) -> bytes:
        calls.append(at_ms)
        buffer = io.BytesIO()
        solid(COLORS[len(calls) - 1], (108, 192)).save(buffer, "PNG")
        return buffer.getvalue()

    monkeypatch.setattr(scene_strip, "extract_frame_png", fake)
    strip = ensure_strip(_tools(), proxy, tmp_path / "s", 1000, 5000, long_side=768)
    assert strip is not None and sorted(calls) == [1500, 2500, 3500, 4500]
