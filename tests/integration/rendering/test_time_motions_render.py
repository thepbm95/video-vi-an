"""Real FFmpeg draws the time motions (speed_ramp, boomerang): the clip keeps its slot (same number
of frames, same sound length as the plain render), the frames are the plain clip's frames in the
planned order (2x, 0.5x, 1x; forward, backward, forward), the re-timed clip's own sound is silence
and the other clips keep theirs."""

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_new_effects_render import all_frames, gap
from tests.integration.rendering.test_transitions_render import render

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    RenderAssets,
    boomerang_plan,
    ramp_plan,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
RATE = 48_000
BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def source_with_sound(path: Path) -> Path:
    """21 s of a moving test pattern at 30 fps (every frame different) with a loud sine."""
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=s=160x120:r={FPS}:d=21",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=21",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30",
            "-c:a", "aac", "-b:a", "96k", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )  # fmt: skip
    return path


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(motion: str, video_format: str) -> TimelineDraft:
    return make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(motion=motion), video_format=video_format
    )


def samples(video: Path) -> np.ndarray:
    """The audio of `video` as int16 stereo at 48 kHz: [sample, channel]."""
    done = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-i", str(video),
            "-map", "0:a:0", "-f", "s16le", "-ac", "2", "-ar", str(RATE), "-",
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )  # fmt: skip
    return np.frombuffer(done.stdout, dtype=np.int16).reshape(-1, 2)


def level(audio: np.ndarray, start_ms: int, end_ms: int) -> float:
    part = audio[start_ms * RATE // 1000 : end_ms * RATE // 1000].astype(float)
    return float(np.sqrt((part**2).mean()))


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


def test_speed_ramp_plays_2x_then_half_speed_then_1x_in_the_same_slot(pair: Any) -> None:
    fx, plain, draft = pair("speed_ramp", "story")
    second = draft.timeline.tracks.video[1]
    slow = ramp_plan(second.duration_ms, FPS) or 0
    assert slow > 0
    a, b = all_frames(fx), all_frames(plain)
    assert len(a) == len(b)  # the slot, and so the whole video, keeps its number of frames
    start = second.timeline_in_ms * FPS // 1000
    slot = second.duration_ms * FPS // 1000
    assert gap(a[start], b[start]) < 3.5
    # the fast part: output frame j is the plain clip's frame 2j (not frame j)
    for j in (3, 6, slow - 1):
        right = gap(a[start + j], b[start + 2 * j])
        assert right < 3.5 and right < gap(a[start + j], b[start + j]), (j, right)
    # the slow part: output frame m shows what the plain clip shows at 2s + m/2
    for m in (4, slow, 2 * slow - 4):
        near = min(gap(a[start + slow + m], b[start + 2 * slow + m // 2 + d]) for d in (0, 1))
        assert near < 5, (m, near)
        assert near < gap(a[start + slow + m], b[start + slow + m]), m
    # the rest: as it is, up to the next clip
    for k in (0, 5, slot - 3 * slow - 1):
        assert gap(a[start + 3 * slow + k], b[start + 3 * slow + k]) < 3.5, k
    assert gap(a[start + slot + 3], b[start + slot + 3]) < 3.5  # the next clip starts on time


def test_boomerang_plays_forward_backward_forward_in_the_same_slot(pair: Any) -> None:
    fx, plain, draft = pair("boomerang", "kitchen")
    second = draft.timeline.tracks.video[1]
    before, swing = boomerang_plan(second.duration_ms, FPS) or (0, 0)
    assert swing > 0
    a, b = all_frames(fx), all_frames(plain)
    assert len(a) == len(b)
    start = second.timeline_in_ms * FPS // 1000
    slot = second.duration_ms * FPS // 1000
    top = start + before  # the first frame of the swing
    for n in (0, start + 2, start + before - 1):
        assert gap(a[n], b[n]) < 3.5, n
    for k in (0, swing // 2, swing - 1):  # forward
        assert gap(a[top + k], b[top + k]) < 3.5, k
    for m in (1, (swing - 2) // 2, swing - 2):  # backward: the turn frames are not repeated
        right = gap(a[top + swing - 1 + m], b[top + swing - 1 - m])
        assert right < 3.5 and right < gap(a[top + swing - 1 + m], b[top + m]), m
    second_forward = top + swing - 1 + (swing - 1)  # after the backward part (swing - 2 frames)
    for k in (0, swing // 2, swing - 1):  # forward again, from the swing's first frame
        right = gap(a[second_forward + k], b[top + k])
        assert right < 3.5, k
    after = top + 3 * swing - 2  # the rest of the clip follows the swing's last frame
    assert gap(a[after], b[top + swing]) < 3.5
    assert gap(a[start + slot + 3], b[start + slot + 3]) < 3.5  # the next clip starts on time


@pytest.mark.parametrize(
    ("motion", "video_format"), [("speed_ramp", "story"), ("boomerang", "kitchen")]
)
def test_the_retimed_clip_is_silent_the_others_keep_their_sound_and_the_length_is_the_same(
    pair: Any, motion: str, video_format: str
) -> None:
    fx, plain, draft = pair(motion, video_format)
    audio, twin = samples(fx), samples(plain)
    assert abs(len(audio) - len(twin)) <= RATE // 20  # within 50 ms
    second = draft.timeline.tracks.video[1]
    first = draft.timeline.tracks.video[0]
    mid = (second.timeline_in_ms + 100, second.timeline_in_ms + second.duration_ms - 100)
    assert level(audio, *mid) < 30  # silence (digital, bar the encoder's dither)
    assert level(twin, *mid) > 500  # the plain clip has its sine
    assert level(audio, first.timeline_in_ms + 100, first.duration_ms - 100) > 500
    third = draft.timeline.tracks.video[2]
    assert level(audio, third.timeline_in_ms + 100, third.timeline_in_ms + 600) > 500
