"""The sharpest frame of a scene (sources/scene_frames.py): sharp edges and little movement win."""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFilter
from tests.helpers.media_factory import _run, ffmpeg_binary  # noqa: F401

from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.sources.scene_frames import (
    best_frame,
    cached_best,
    motion_between,
    pick_sharpest,
    sharpness,
)


def striped(blur: float = 0.0, shift: int = 0) -> Image.Image:
    picture = Image.new("RGB", (360, 640), (30, 30, 30))
    draw = ImageDraw.Draw(picture)
    for x in range(shift, 360, 24):
        draw.rectangle((x, 0, x + 11, 640), fill=(230, 200, 120))
    return picture.filter(ImageFilter.GaussianBlur(blur)) if blur else picture


def test_a_crisp_picture_is_sharper_than_a_blurred_one() -> None:
    assert sharpness(striped()) > 5 * sharpness(striped(blur=4))


def test_movement_between_two_frames_is_the_mean_difference() -> None:
    assert motion_between(striped(), striped()) == 0.0
    assert motion_between(striped(), striped(shift=12)) > 10


def test_the_sharp_still_frame_beats_a_blurred_one_and_a_sharp_one_in_motion() -> None:
    blurred = striped(blur=4)
    still = striped()
    frames = [blurred, blurred, still, still, still, blurred]
    assert pick_sharpest(frames) in (2, 3, 4)
    moving = [striped(shift=3 * k) for k in range(6)]  # equally sharp, but it keeps moving
    steady = [striped(), striped(), striped()]
    assert pick_sharpest(moving + steady) >= 6  # the steady frames win
    with pytest.raises(ValueError):
        pick_sharpest([])


def test_a_scene_gives_its_sharpest_moment_at_full_size_once(tmp_path: Path) -> None:
    """1 s of blur then 1 s of crisp stripes: the kept frame comes from the crisp second."""
    from tests.helpers.media_factory import FPS, HEIGHT, WIDTH

    video = tmp_path / "clip.mp4"
    size = f"{WIDTH}x{HEIGHT}"
    _run(
        [
            "-f", "lavfi", "-i", f"testsrc2=s={size}:r={FPS}:d=1,gblur=sigma=12",
            "-f", "lavfi", "-i", f"testsrc2=s={size}:r={FPS}:d=1",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
        ]
    )  # fmt: skip
    tools = FfmpegTools(ffmpeg=ffmpeg_binary(), ffprobe="ffprobe")
    cache = tmp_path / "cache"
    kept = best_frame(tools, video, "scene-1", 0, 2000, cache)
    assert kept.parent == cache and kept.name.startswith("scene-1-best-")
    at_ms = int(kept.stem.rsplit("-", 1)[1])
    assert at_ms >= 1000  # the crisp second, not the blurred one
    with Image.open(kept) as picture:
        assert picture.size == (WIDTH, HEIGHT)  # the clip's own size
    assert cached_best(cache, "scene-1") == kept
    assert best_frame(tools, video, "scene-1", 0, 2000, cache) == kept  # read, not cut again
    assert [p.name for p in cache.iterdir()] == [kept.name]  # no temp folder left
    assert cached_best(cache, "scene-2") is None
