"""Real FFmpeg draws a custom transition (`CUSTOM_TRANSITIONS`) between two clips: a test kind
(a plain cross-fade built from `blend`) is registered for the test, at two boundaries of one
video next to an ordinary dissolve. The render has exactly as many frames as planned, and outside
the transition windows it is frame for frame the video with 500 ms dissolves there: every clip
starts at its planned time."""

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.integration.rendering.test_transitions_render import (
    gray_frames,
    mean_difference,
    moving_source,
    render,
)

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    CUSTOM_TRANSITIONS,
    FILTER_GRAPH_FILE,
    FILTER_GRAPH_FILE_MIN_CHARS,
    ClipAsset,
    CustomTransition,
    RenderAssets,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
FRAME_MS = 1000 / FPS
KIND = "test_blend"
FRAME_BYTES = 54 * 96


def blend_builder(
    *,
    ta: str,
    tb: str,
    out: str,
    lead: int,
    overlap: int,
    settle: int,
    width: int,
    height: int,
    fps: int,
) -> str:
    last = lead + overlap + settle - 1
    return f"[{ta}][{tb}]blend=all_expr='A+(B-A)*min(1,N/{last})'[{out}]"


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setitem(
        CUSTOM_TRANSITIONS,
        KIND,
        CustomTransition(
            overlap_ms=500,
            lead_ms=300,
            settle_ms=300,
            min_overlap_ms=400,
            fallback_xfade="fade",
            builder=blend_builder,
        ),
    )
    settings = Settings(
        _env_file=None, data_root=tmp_path / "data", render_fps=FPS, render_long_dissolve_ms=300
    )  # type: ignore[call-arg]
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def with_transitions(draft: TimelineDraft, kinds: dict[int, str]) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    video = changed.timeline.tracks.video
    for index, kind in kinds.items():
        video[index] = video[index].model_copy(update={"transition_out": kind})
    return changed


def frame_count(video: Path) -> int:
    """Frames of `video` as decoded (each 54x96 grey)."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-i", str(video),
            "-vf", "scale=54:96", "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=120,
        check=True,
    )  # fmt: skip
    assert len(result.stdout) % FRAME_BYTES == 0
    return len(result.stdout) // FRAME_BYTES


def test_two_custom_transitions_keep_every_frame_and_every_planned_start(
    tmp_path: Path, settings: Settings
) -> None:
    one = moving_source(tmp_path / "a.mp4", 440)
    two = moving_source(tmp_path / "b.mp4", 660, negate=True)
    bounds = make_bounds(7, start_ms=1_000, length_ms=6_000)  # every scene: 1-7 s of its source
    draft = make_draft(bounds)
    custom = with_transitions(draft, {1: KIND, 3: KIND, 4: "dissolve"})
    video = custom.timeline.tracks.video
    assets = RenderAssets(
        clips={
            clip.scene_id: ClipAsset((one, two)[i % 2], True, bounds[clip.scene_id].end_ms)
            for i, clip in enumerate(video)
        },
        font=find_font(settings),
    )

    output = tmp_path / "custom.mp4"
    plan = render(settings, custom, assets, tmp_path / "work", output)
    assert plan.warnings == ()
    assert plan.filter_graph.count("concat=n=3:v=1:a=0") == 2
    assert plan.filter_graph.count("xfade=transition=fade:") == 1
    planned = custom.timeline.duration_ms
    assert plan.expected_duration_ms == planned == 28_000
    assert frame_count(output) == planned * FPS // 1000 == 840
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert info.video_duration_ms is not None and info.audio_duration_ms is not None
    assert abs(info.video_duration_ms - planned) <= FRAME_MS + 1
    assert abs(info.audio_duration_ms - planned) <= FRAME_MS + 1

    # The same video with 500 ms dissolves at those boundaries: as many frames, and the same
    # picture once each transition has settled (the next clip started at the same frame).
    dissolves = with_transitions(draft, {1: "dissolve", 3: "dissolve", 4: "dissolve"})
    reference = tmp_path / "dissolve.mp4"
    render(
        settings.model_copy(update={"render_dissolve_ms": 500, "render_long_dissolve_ms": 500}),
        dissolves,
        assets,
        tmp_path / "work_dissolve",
        reference,
    )
    assert frame_count(reference) == 840
    for index in (2, 4):  # the clips a custom transition leads into
        start = video[index].timeline_in_ms
        for at in (start + 900, start + 1_200, video[index + 1].timeline_in_ms - 400):
            (got,) = gray_frames(output, at, 1)
            (want,) = gray_frames(reference, at, 1)
            assert mean_difference(got, want) < 2, (index, at, mean_difference(got, want))
    # and inside the effect the custom picture is its own (a blend of A and B, not the dissolve)
    middle = video[2].timeline_in_ms - 200  # in the lead-in: the dissolve still shows A alone
    (got,) = gray_frames(output, middle, 1)
    (want,) = gray_frames(reference, middle, 1)
    assert mean_difference(got, want) > 2


def long_builder(
    *,
    ta: str,
    tb: str,
    out: str,
    lead: int,
    overlap: int,
    settle: int,
    width: int,
    height: int,
    fps: int,
) -> str:
    """The cross-fade behind as long a chain as the per-frame tables of the CGI kinds."""
    blend = blend_builder(
        ta=ta, tb=tb, out=f"{out}_b", lead=lead, overlap=overlap, settle=settle,
        width=width, height=height, fps=fps,
    )  # fmt: skip
    noise = ",".join(f"null@{out}n{i}" for i in range(FILTER_GRAPH_FILE_MIN_CHARS // 10))
    return f"{blend};[{out}_b]{noise}[{out}]"


def test_a_graph_too_long_for_the_command_line_renders_from_its_file(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        CUSTOM_TRANSITIONS, KIND, replace(CUSTOM_TRANSITIONS[KIND], builder=long_builder)
    )
    one = moving_source(tmp_path / "a.mp4", 440)
    bounds = make_bounds(7, start_ms=1_000, length_ms=6_000)
    draft = with_transitions(make_draft(bounds), {2: KIND})
    assets = RenderAssets(
        clips={s: ClipAsset(one, True, b.end_ms) for s, b in bounds.items()},
        font=find_font(settings),
    )
    output = tmp_path / "long.mp4"
    plan = render(settings, draft, assets, tmp_path / "work", output)
    assert len(plan.filter_graph) > FILTER_GRAPH_FILE_MIN_CHARS
    assert plan.argv[plan.argv.index("-/filter_complex") + 1] == FILTER_GRAPH_FILE
    assert frame_count(output) == 840
