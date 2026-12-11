"""Real FFmpeg accepts every transition and text position the formats use, and keeps the plan's
length: overlapping transitions never shorten the video or push text off the end."""

import shutil
import subprocess
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import SceneBounds, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
FRAME_MS = 1000 / FPS


def render(
    settings: Settings, draft: TimelineDraft, assets: RenderAssets, work: Path, output: Path
) -> FfmpegPlan:
    plan = FilterGraphBuilder(settings).build(
        draft, assets, quality=RenderQuality.PREVIEW, ffmpeg=ffmpeg_binary(), output=output
    )
    work.mkdir(parents=True, exist_ok=True)
    for staged in plan.staged:
        if staged.text is not None:
            (work / staged.name).write_text(staged.text, encoding="utf-8", newline="\n")
        elif staged.data is not None:
            (work / staged.name).write_bytes(staged.data)
        elif staged.copy_from is not None:
            shutil.copyfile(staged.copy_from, work / staged.name)
    result = subprocess.run(plan.argv, cwd=work, capture_output=True, timeout=300)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    assert output.stat().st_size > 0
    return plan


def gray_frame(video: Path, at_ms: int) -> bytes:
    """One 54x96 grey frame of `video` at `at_ms` (raw bytes)."""
    result = subprocess.run(
        [
            ffmpeg_binary(),
            "-nostdin",
            "-loglevel",
            "error",
            "-ss",
            f"{at_ms / 1000:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            "scale=54:96",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )
    assert len(result.stdout) == 54 * 96
    return result.stdout


def lower_half_difference(a: bytes, b: bytes) -> float:
    half = len(a) // 2
    return sum(abs(x - y) for x, y in zip(a[half:], b[half:], strict=True)) / half


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def test_slide_zoom_fade_black_and_a_middle_text_render(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    bounds = make_bounds(7, start_ms=1_000, length_ms=6_000)
    draft = make_draft(bounds)
    changed = draft.model_copy(deep=True)
    video = changed.timeline.tracks.video
    for index, transition in enumerate(("slide", "zoom", "fade_black", "dissolve")):
        video[index] = video[index].model_copy(update={"transition_out": transition})
    changed.timeline.tracks.text[1] = changed.timeline.tracks.text[1].model_copy(
        update={"position": "middle"}
    )
    assets = RenderAssets(
        clips={
            scene_id: ClipAsset(media_sources[i % len(media_sources)], i % 3 == 0)
            for i, scene_id in enumerate(bounds)
        },
        font=find_font(settings),
    )
    output = tmp_path / "out.mp4"
    plan = render(settings, changed, assets, tmp_path / "work", output)
    assert plan.expected_duration_ms == 28_000  # the planned length, not 28 000 - 4 x 300
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - 28_000) <= FRAME_MS + 1


def test_a_fast_montage_of_soft_transitions_lasts_as_planned_and_shows_its_cta(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    """16 one-second clips joined by zoom/slide/dissolve (15 x 300 ms overlaps) used to render
    11.5 s, under the QC minimum, with the CTA clamped away. Some clips read their overlap
    further into the scene, the ones that end at their scene's end cut hard instead (no footage
    left to overlap with: no held frame)."""
    bounds = make_bounds(16, start_ms=1_000, length_ms=6_000)
    draft = make_draft(bounds, video_format="fast_montage")
    changed = draft.model_copy(deep=True)
    video = changed.timeline.tracks.video
    kinds = ("zoom", "slide", "dissolve")
    for index in range(len(video) - 1):
        video[index] = video[index].model_copy(update={"transition_out": kinds[index % 3]})
    clips: dict[str, ClipAsset] = {}
    for i, clip in enumerate(video):
        # every other clip ends exactly where its scene may be read to: a hard cut there
        until = clip.source_out_ms if i % 2 else bounds[clip.scene_id].end_ms
        clips[clip.scene_id] = ClipAsset(media_sources[i % len(media_sources)], i % 3 == 0, until)
    assets = RenderAssets(clips=clips, font=find_font(settings))
    planned = changed.timeline.duration_ms
    assert planned == 16_000
    cta = changed.timeline.tracks.text[-1]
    assert cta.end_ms == planned

    output = tmp_path / "with_text.mp4"
    plan = render(settings, changed, assets, tmp_path / "work", output)
    assert plan.expected_duration_ms == planned
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert info.video_duration_ms is not None
    assert abs(info.video_duration_ms - planned) <= FRAME_MS + 1
    assert abs(info.duration_ms - planned) <= FRAME_MS + 1
    assert settings.qc_min_duration_ms <= info.duration_ms

    # The CTA is on screen near the planned end: compare with the same render without text.
    bare = changed.model_copy(deep=True)
    bare.timeline.tracks.text = []
    no_text = tmp_path / "no_text.mp4"
    render(settings, bare, assets, tmp_path / "work_bare", no_text)
    near_end = planned - 300
    before_cta = cta.start_ms - 1_000  # no text anywhere at this time
    shown = lower_half_difference(gray_frame(output, near_end), gray_frame(no_text, near_end))
    baseline = lower_half_difference(
        gray_frame(output, before_cta), gray_frame(no_text, before_cta)
    )
    assert shown > baseline + 2, (shown, baseline)


# ---------------------------------------------------------------- no frozen frame
def moving_source(path: Path, hz: int, *, negate: bool = False) -> Path:
    """21 s of the moving `testsrc2` pattern (negated: a clearly different picture) at the
    render frame rate (one source frame per output frame, so a repeated frame can only come
    from the renderer) with a sine tone."""
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=s=160x120:r={FPS}:d=21" + (",negate" if negate else ""),
            "-f", "lavfi", "-i", f"sine=frequency={hz}:sample_rate=44100:duration=21",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", str(FPS),
            "-c:a", "aac", "-b:a", "64k", "-shortest", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip
    return path


def gray_frames(video: Path, start_ms: int, count: int) -> list[bytes]:
    """`count` consecutive 54x96 grey frames of `video` from `start_ms`."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error",
            "-ss", f"{start_ms / 1000:.3f}", "-i", str(video),
            "-frames:v", str(count), "-vf", "scale=54:96", "-pix_fmt", "gray",
            "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    size = 54 * 96
    assert len(result.stdout) == size * count
    return [result.stdout[i * size : (i + 1) * size] for i in range(count)]


def mean_difference(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


def test_a_clip_that_ends_at_its_scene_end_is_never_frozen_before_the_next_one(
    tmp_path: Path, settings: Settings
) -> None:
    """Clip 1 has 150 ms of its scene left after its source_out, clip 2 ends exactly at its
    scene's end, clip 4 has 2 s left; each dissolves into the next. The picture must never show
    a held frame of the outgoing clip: once its footage is used up, only the incoming clip is
    on screen, exactly as in the same video with hard cuts there."""
    one = moving_source(tmp_path / "a.mp4", 440)
    two = moving_source(tmp_path / "b.mp4", 660, negate=True)
    bounds = make_bounds(7, start_ms=1_000, length_ms=6_000)  # every scene: 1-7 s of its source
    bounds["scene-3"] = SceneBounds(1_000, 6_000, "source-3")  # clip 2 uses it to its end
    draft = make_draft(bounds)
    soft = draft.model_copy(deep=True)
    video = soft.timeline.tracks.video
    for index in (1, 2, 4):
        video[index] = video[index].model_copy(update={"transition_out": "dissolve"})
    left = {1: 150, 2: 0}  # ms of the scene after source_out; the others have at least 1 s
    clips = {
        clip.scene_id: ClipAsset((one, two)[i % 2], True, clip.source_out_ms + left.get(i, 1_000))
        for i, clip in enumerate(video)
    }
    # as the render service resolves it: readable until the scene's end
    assert clips["scene-3"].readable_until_ms == bounds["scene-3"].end_ms == video[2].source_out_ms
    assets = RenderAssets(clips=clips, font=find_font(settings))
    hard = soft.model_copy(deep=True)
    for index in (1, 2):
        hard.timeline.tracks.video[index] = video[index].model_copy(
            update={"transition_out": "cut"}
        )

    output = tmp_path / "soft.mp4"
    plan = render(settings, soft, assets, tmp_path / "work", output)
    reference = tmp_path / "hard.mp4"
    render(settings, hard, assets, tmp_path / "work_hard", reference)

    planned = soft.timeline.duration_ms
    assert plan.expected_duration_ms == planned == 28_000
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert info.video_duration_ms is not None and info.audio_duration_ms is not None
    assert abs(info.video_duration_ms - planned) <= FRAME_MS + 1
    assert abs(info.audio_duration_ms - planned) <= FRAME_MS + 1

    # After clip 1's 150 ms and right from clip 2's planned end, the incoming clip is alone on
    # screen: the same picture as with a hard cut (a held, faded-out frame would differ).
    start2, start3 = video[2].timeline_in_ms, video[3].timeline_in_ms
    for at in (start2 + 200, start2 + 250, start3 + 34, start3 + 100, start3 + 200):
        (got,) = gray_frames(output, at, 1)
        (want,) = gray_frames(reference, at, 1)
        assert mean_difference(got, want) < 2, (at, mean_difference(got, want))
    # and around clip 2's end every frame moves: no two consecutive frames are the same
    frames = gray_frames(output, start3 - 300, 18)
    for before, after in zip(frames, frames[1:], strict=False):
        assert mean_difference(before, after) > 1  # a held frame decodes identical: 0


NEW_TRANSITIONS = (
    "slide_right",
    "slide_up",
    "slide_down",
    "wipe_left",
    "wipe_right",
    "circle_open",
    "circle_close",
    "fade_white",
    "blur",
    "radial",
    "pixelize",
)


def test_twelve_clips_with_each_new_transition_render_as_planned(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    """Each of the eleven new transitions once, at the eleven boundaries of a twelve-clip story
    (the last clip is a cut). Real FFmpeg accepts every xfade name and keeps the planned length."""
    bounds = make_bounds(12, start_ms=1_000, length_ms=6_000)
    steps = [("hook", 1500), ("preparation", 1500), ("preparation", 1500)]
    steps += [("food", 1500)] * 7 + [("experience", 1500), ("interaction", 1500)]
    draft = make_draft(bounds, video_format="story", plan=steps)
    changed = draft.model_copy(deep=True)
    video = changed.timeline.tracks.video
    assert len(video) == 12
    for index, transition in enumerate(NEW_TRANSITIONS):
        video[index] = video[index].model_copy(update={"transition_out": transition})
    assets = RenderAssets(
        clips={
            scene_id: ClipAsset(media_sources[i % len(media_sources)], i % 3 == 0)
            for i, scene_id in enumerate(bounds)
        },
        font=find_font(settings),
    )
    planned = changed.timeline.duration_ms
    assert planned == 18_000
    output = tmp_path / "new_transitions.mp4"
    plan = render(settings, changed, assets, tmp_path / "work", output)
    # a value unknown to the xfade table would silently be a hard cut: count the overlaps
    assert plan.filter_graph.count("xfade=transition=") == len(NEW_TRANSITIONS)
    assert plan.expected_duration_ms == planned
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - planned) <= FRAME_MS + 1
