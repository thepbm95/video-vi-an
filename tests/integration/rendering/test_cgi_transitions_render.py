"""Real FFmpeg draws each of the seven CGI transitions (rendering/cgi_transitions.py) between
two clips at the preview size (540x960): the video has exactly the planned number of frames
(A + B - overlap at every boundary), every clip starts at its planned time (the picture is the
one of the same video with a hard cut before the effect's lead-in and after its settle), and
inside the window the picture is the effect's own. One render at 1080x1920 times the spin, the
heaviest of them (super-sampling)."""

import shutil
import subprocess
import time
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.integration.rendering.test_custom_transition_render import frame_count, with_transitions
from tests.integration.rendering.test_transitions_render import (
    gray_frames,
    mean_difference,
    moving_source,
)

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.cgi_transitions import CGI_TRANSITIONS
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
REVIEW = RenderQuality.REVIEW
KINDS = tuple(CGI_TRANSITIONS)
BOUNDARY = 2  # the transition leaves clip 2 (clip 3 starts at 15 s)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, data_root=tmp_path / "data", render_fps=FPS
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def render(
    settings: Settings,
    draft: TimelineDraft,
    assets: RenderAssets,
    work: Path,
    output: Path,
    quality: RenderQuality = RenderQuality.PREVIEW,
) -> tuple[FfmpegPlan, float]:
    plan = FilterGraphBuilder(settings).build(
        draft, assets, quality=quality, ffmpeg=ffmpeg_binary(), output=output
    )
    work.mkdir(parents=True, exist_ok=True)
    for staged in plan.staged:
        if staged.text is not None:
            (work / staged.name).write_text(staged.text, encoding="utf-8", newline="\n")
        elif staged.copy_from is not None:
            shutil.copyfile(staged.copy_from, work / staged.name)
    started = time.perf_counter()
    result = subprocess.run(plan.argv, cwd=work, capture_output=True, timeout=900)
    took = time.perf_counter() - started
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    return plan, took


def scenario(settings: Settings, tmp_path: Path) -> tuple[TimelineDraft, RenderAssets]:
    one = moving_source(tmp_path / "a.mp4", 440)
    two = moving_source(tmp_path / "b.mp4", 660, negate=True)
    bounds = make_bounds(7, start_ms=1_000, length_ms=6_000)  # every scene: 1-7 s of its source
    draft = make_draft(bounds)
    assets = RenderAssets(
        clips={
            clip.scene_id: ClipAsset((one, two)[i % 2], True, bounds[clip.scene_id].end_ms)
            for i, clip in enumerate(draft.timeline.tracks.video)
        },
        font=find_font(settings),
    )
    return draft, assets


@pytest.fixture
def reference(tmp_path: Path, settings: Settings) -> Path:
    """The same video with a hard cut at the boundary."""
    draft, assets = scenario(settings, tmp_path)
    cut = with_transitions(draft, {BOUNDARY: "cut"})
    output = tmp_path / "cut.mp4"
    render(settings, cut, assets, tmp_path / "work_cut", output)
    return output


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_keeps_every_frame_and_every_planned_start(
    tmp_path: Path, settings: Settings, reference: Path, kind: str
) -> None:
    draft, assets = scenario(settings, tmp_path)
    changed = with_transitions(draft, {BOUNDARY: kind})
    output = tmp_path / f"{kind}.mp4"
    plan, _ = render(settings, changed, assets, tmp_path / "work", output)
    assert plan.warnings == ()
    assert plan.filter_graph.count("concat=n=3:v=1:a=0") == 1
    planned = changed.timeline.duration_ms
    assert plan.expected_duration_ms == planned == 28_000
    assert frame_count(output) == frame_count(reference) == planned * FPS // 1000 == 840

    start = changed.timeline.tracks.video[BOUNDARY + 1].timeline_in_ms
    spec = CGI_TRANSITIONS[kind]
    before = start - spec.lead_ms - 100
    after = start + spec.overlap_ms + spec.settle_ms + 100
    for at in (before - 400, before, after, after + 700):
        (got,) = gray_frames(output, at, 1)
        (want,) = gray_frames(reference, at, 1)
        assert mean_difference(got, want) < 2, (kind, at, mean_difference(got, want))
    differences = []
    for at in range(start - spec.lead_ms + 33, after - 100, 100):
        (got,) = gray_frames(output, at, 1)
        (want,) = gray_frames(reference, at, 1)
        differences.append(mean_difference(got, want))
    # inside the window the picture is the effect's own
    assert max(differences) > 3, (kind, differences)


def test_the_spin_at_1080x1920_renders_and_its_extra_time_is_reported(
    tmp_path: Path, settings: Settings
) -> None:
    draft, assets = scenario(settings, tmp_path)
    plain = with_transitions(draft, {BOUNDARY: "cut"})
    _, base = render(settings, plain, assets, tmp_path / "work_cut", tmp_path / "cut.mp4", REVIEW)
    spin = with_transitions(draft, {BOUNDARY: "spin"})
    output = tmp_path / "spin.mp4"
    plan, took = render(settings, spin, assets, tmp_path / "work", output, REVIEW)
    assert plan.warnings == ()
    assert frame_count(output) == 840
    print(
        f"1080x1920, 28 s: hard cut {base:.1f} s, one spin {took:.1f} s, extra {took - base:.1f} s"
    )


def test_a_whip_at_25_fps_has_the_picture_and_the_sound_equally_long(
    tmp_path: Path, settings: Settings
) -> None:
    """25 fps: the whip's 500 ms is 12.5 frames, so the overlap is whole frames (12 = 480 ms) for
    the picture, the sound's crossfade and the extra source read alike: the picture has exactly
    the planned frames and the audio stream is as long as the video's, within one frame."""
    fps = 25
    settings = settings.model_copy(update={"render_fps": fps})
    draft, assets = scenario(settings, tmp_path)
    changed = with_transitions(draft, {BOUNDARY: "whip"})
    output = tmp_path / "whip25.mp4"
    plan, _ = render(settings, changed, assets, tmp_path / "work", output)
    assert plan.warnings == ()
    assert plan.filter_graph.count("concat=n=3:v=1:a=0") == 1
    assert "acrossfade=d=0.480" in plan.filter_graph
    planned = changed.timeline.duration_ms
    assert planned == 28_000
    assert frame_count(output) == planned * fps // 1000 == 700
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert info.video_duration_ms is not None and info.audio_duration_ms is not None
    frame_ms = 1000 / fps
    assert abs(info.video_duration_ms - info.audio_duration_ms) <= frame_ms
    assert abs(info.video_duration_ms - planned) <= frame_ms + 1
