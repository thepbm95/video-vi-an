"""Real FFmpeg draws the intro motions (rack_focus, letterbox, shutter): the clip keeps its slot
(same number of frames as the plain render of the same draft), the next clip starts on time, and
each effect looks as planned frame by frame: rack_focus starts soft and ends as sharp as the plain
clip, letterbox opens from bars 28 % of the height each (never a black half), shutter flashes
white, holds one frame behind a white border and plays on from the frame after the held one (so
the source is not read any further)."""

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.integration.rendering.test_new_effects_render import all_frames, gap
from tests.integration.rendering.test_time_motions_render import (
    BOUNDS,
    FPS,
    RATE,
    draft_with,
    level,
    samples,
)
from tests.integration.rendering.test_transitions_render import render

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    RenderAssets,
    letterbox_frames,
    letterbox_hold_frames,
    rack_windows,
    shutter_plan,
)
from vian_studio.rendering.subtitles import find_font


def source_with_sound(path: Path) -> Path:
    """21 s of a moving test pattern at the preview size and 30 fps (a sharp picture: the blur
    must show) with a loud sine."""
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=s=540x960:r={FPS}:d=21",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=21",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30",
            "-c:a", "aac", "-b:a", "96k", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )  # fmt: skip
    return path


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


@pytest.fixture
def pair(tmp_path: Path, settings: Settings) -> Any:
    """Renders a draft and its plain twin (same clips, no motion) from one source with sound."""
    source = source_with_sound(tmp_path / "pattern.mp4")
    assets = RenderAssets(
        clips={scene_id: ClipAsset(source, True) for scene_id in BOUNDS}, font=find_font(settings)
    )

    def draw(motion: str, video_format: str) -> tuple[Path, Path, TimelineDraft]:
        fx = draft_with(motion, video_format)
        plain = draft_with("none", video_format)
        fx_out, plain_out = tmp_path / f"{motion}.mp4", tmp_path / f"plain_{video_format}.mp4"
        render(settings, fx, assets, tmp_path / f"work_{motion}", fx_out)
        if not plain_out.exists():
            render(settings, plain, assets, tmp_path / f"work_plain_{video_format}", plain_out)
        return fx_out, plain_out, fx

    return draw


def sharpness(frame: np.ndarray) -> float:
    """The mean absolute second difference (a Laplacian): low for a blurred picture. (The first
    difference is no measure: a blur keeps the total change across an edge.)"""
    grey = frame[frame.shape[0] // 2 :].astype(int)  # the lower half: no hook text there
    return float(np.abs(np.diff(grey, 2, axis=1)).mean() + np.abs(np.diff(grey, 2, axis=0)).mean())


def slot_of(draft: TimelineDraft) -> tuple[int, int]:
    clip = draft.timeline.tracks.video[1]
    return clip.timeline_in_ms * FPS // 1000, clip.duration_ms * FPS // 1000


def bottom_bar_rows(frame: np.ndarray) -> int:
    """The black rows from the bottom edge up (the bar; nothing is drawn in it)."""
    dark = frame.mean(axis=1) < 6
    return int(np.argmin(dark[::-1])) if not dark.all() else len(dark)


def test_rack_focus_starts_very_soft_and_is_as_sharp_as_the_plain_clip_after_0_73_s(
    pair: Any,
) -> None:
    fx, plain, draft = pair("rack_focus", "story")
    a, b = all_frames(fx), all_frames(plain)
    start, slot = slot_of(draft)
    assert len(a) == len(b)  # the slot, and so the whole video, keeps its number of frames
    focus = rack_windows(FPS)[-1][1] + 1  # the first frame with no blur
    soft = [sharpness(a[start + k]) / sharpness(b[start + k]) for k in range(0, focus, 3)]
    assert soft[0] < 0.35  # frame 0 is very soft (the plain clip's pattern is all edges)
    assert soft == sorted(soft)  # and it only gets sharper: the focus is pulled, not flickering
    # no blur from there on: the same picture as the plain clip once the 6 % zoom is gone
    settled = start + round(0.93 * FPS) + 2
    for n in (settled, settled + 10, start + slot - 1):
        assert gap(a[n], b[n]) < 3.5, n
    assert gap(a[start + slot + 3], b[start + slot + 3]) < 3.5  # the next clip starts on time
    assert gap(a[start - 2], b[start - 2]) < 3.5  # nothing changes before the clip


def test_letterbox_opens_from_thin_bars_and_the_picture_is_untouched_afterwards(pair: Any) -> None:
    fx, plain, draft = pair("letterbox", "story")
    a, b = all_frames(fx), all_frames(plain)
    start, slot = slot_of(draft)
    assert len(a) == len(b)
    rows = a.shape[1]
    first = a[start]
    top = first[: int(rows * 0.15)]
    middle = first[int(rows * 0.4) : int(rows * 0.6)]
    bottom = first[int(rows * 0.85) :]
    assert top.mean() < 6 and bottom.mean() < 6  # black bars
    assert middle.mean() > 25  # the picture shows: the first frame is not black
    # K4 V3: a bar was never 30 % of the frame or more at the first frame; each is 28 % of the
    # height at frame 0, holds for the 0.1 s hold and has shrunk half-way through the slide
    hold = letterbox_hold_frames(FPS)
    assert abs(bottom_bar_rows(first) - 0.28 * rows) <= 0.03 * rows
    assert bottom_bar_rows(first) < 0.3 * rows
    assert bottom_bar_rows(a[start + hold - 1]) >= bottom_bar_rows(first) - 1
    half = letterbox_frames(FPS) // 2
    assert bottom_bar_rows(a[start + hold + half]) < bottom_bar_rows(first) - 0.05 * rows
    for n in (start + hold + letterbox_frames(FPS) + 1, start + 40, start + slot - 1):
        assert gap(a[n], b[n]) < 3.5, n  # bars gone: the plain picture
    assert gap(a[start + slot + 3], b[start + slot + 3]) < 3.5
    assert gap(a[start - 2], b[start - 2]) < 3.5


def test_shutter_flashes_holds_a_framed_frame_and_plays_on_from_the_next_one(pair: Any) -> None:
    fx, plain, draft = pair("shutter", "story")
    a, b = all_frames(fx), all_frames(plain)
    start, slot = slot_of(draft)
    live, hold, _ = shutter_plan(draft.timeline.tracks.video[1].duration_ms, FPS) or (0, 0, 0)
    assert len(a) == len(b)
    for n in (start, start + live - 1):  # the live part is the plain clip
        assert gap(a[n], b[n]) < 3.5, n
    flash = [a[start + live + k].mean() for k in range(5)]
    assert flash[0] > 245 and flash[1] > 245  # white
    assert flash[2] < flash[1] and flash[3] < flash[2] and flash[4] < flash[3]  # then it fades
    held = start + live + 10  # the held frame: frame live of the plain clip, with a border
    centre = (slice(30, -30), slice(15, -15))
    assert gap(a[held][centre], b[start + live][centre]) < 8  # the push has ended: zoom 100 %
    assert a[held][:2].mean() > 240 and a[held][-2:].mean() > 240  # the white border
    assert a[held][:, :2].mean() > 240 and a[held][:, -2:].mean() > 240
    assert gap(a[held][centre], a[start + live + hold - 1][centre]) < 3  # still frozen at the end
    # the clip plays on from the frame after the held one, no more of the source is read
    for k in (0, 3, slot - live - hold - 1):
        right = gap(a[start + live + hold + k], b[start + live + 1 + k])
        wrong = gap(a[start + live + hold + k], b[start + live + hold + k])
        assert right < 3.5 and right < wrong, k
    assert gap(a[start + slot + 3], b[start + slot + 3]) < 3.5  # the next clip starts on time


def test_shutter_is_silent_and_the_others_keep_their_sound(pair: Any) -> None:
    fx, plain, draft = pair("shutter", "story")
    audio, twin = samples(fx), samples(plain)
    assert abs(len(audio) - len(twin)) <= RATE // 20
    second = draft.timeline.tracks.video[1]
    mid = (second.timeline_in_ms + 100, second.timeline_in_ms + second.duration_ms - 100)
    assert level(audio, *mid) < 30 and level(twin, *mid) > 500
    first = draft.timeline.tracks.video[0]
    assert level(audio, first.timeline_in_ms + 100, first.duration_ms - 100) > 500


@pytest.mark.parametrize("motion", ["rack_focus", "letterbox"])
def test_the_blur_and_the_bars_keep_the_clips_sound(pair: Any, motion: str) -> None:
    fx, plain, draft = pair(motion, "story")
    audio, twin = samples(fx), samples(plain)
    assert abs(len(audio) - len(twin)) <= RATE // 20
    second = draft.timeline.tracks.video[1]
    mid = (second.timeline_in_ms + 100, second.timeline_in_ms + second.duration_ms - 100)
    assert level(audio, *mid) > 500
