"""A clip never shows a frame of the shot next to its scene.

Scene bounds come from a 24 fps proxy, the sources are 30 fps (some ~36): a recorded boundary can
be a fraction of a frame from the real cut, so the first and last `SCENE_EDGE_GUARD_MS` of every
scene are unreadable (`scene_read_bounds`). The renderer reads only inside
`[readable_from_ms, readable_until_ms]` and holds the first/last readable frame for what is
missing; the clip's place and length on the timeline never change. Unknown bounds (None) behave
exactly as before."""

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    SCENE_EDGE_GUARD_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    scene_read_bounds,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)  # every scene runs 10-16 s of its source
IDS = list(BOUNDS)
LAYOUTER = TextLayouter(ApproxMeasure())
GUARD = SCENE_EDGE_GUARD_MS

# sha256 of graphs the code BEFORE this change built (captured from that code first): they may
# never move. Unknown bounds, and clips well inside their scene, build exactly today's graph.
CUT_SHA256 = "755467f6ba41b2e8ecae05f28d09fa007dabba9ae475c4de744ba520ebff7428"
CUT_MUTED_SHA256 = "435c15d099b5f3cef75f21ae9485b96539fe32dd1d00790852df223a303374a6"
SPLIT_UNKNOWN_SHA256 = "578ecbcecd56ecd00685a5cefeefe67626646496d00a8132be32d94434c02fe4"
SOFT_FULL_SHA256 = "e0459f920332c092afbe9a239064faecc96ef06de9d99d97fb1e11fcf3a5f3fd"
SOFT_UNKNOWN_SHA256 = "ce74941966f14420d002d46c82cc31ffd720c20e4e832f4d823803fa896b2fe3"
SOFT = {0: "dissolve", 1: "slide", 2: "zoom", 3: "fade_black", 4: "dissolve", 5: "cut"}
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 8000,
}


@pytest.fixture
def builder() -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_long_dissolve_ms=300), LAYOUTER
    )


@pytest.fixture
def muting() -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(
            _env_file=None, render_fps=30, render_source_audio="mute", render_long_dissolve_ms=300
        ),
        LAYOUTER,
    )


def draft_with(
    transitions: dict[int, str] | None = None,
    *,
    moved: dict[int, tuple[int, int]] | None = None,
    voice: bool = False,
    split_at: int | None = None,
) -> TimelineDraft:
    """The 7-clip food_craving draft (every clip starts at its scene's start, 10 000 ms).
    `moved`: clip -> (source_in, source_out), same length, so the timeline does not move.
    `split_at`: that clip is a split2 whose panel is scene 11, over the same span of it."""

    def edit(raw: dict[str, Any]) -> None:
        if split_at is not None:
            clip = raw["timeline"]["tracks"]["video"][split_at]
            start = BOUNDS[IDS[10]].start_ms
            length = clip["source_out_ms"] - clip["source_in_ms"]
            clip.update(
                layout="split2",
                label="Cận cảnh",
                panels=[
                    {
                        "scene_id": IDS[10],
                        "source_in_ms": start,
                        "source_out_ms": start + length,
                        "label": "Mâm cơm",
                    }
                ],
            )

    kwargs: dict[str, Any] = {"voiceover": VOICE} if voice else {}
    draft = make_effect_draft(BOUNDS, edit, **kwargs).model_copy(deep=True)
    clips = draft.timeline.tracks.video
    for index, transition in (transitions or {}).items():
        clips[index] = clips[index].model_copy(update={"transition_out": transition})
    for index, (source_in, source_out) in (moved or {}).items():
        assert source_out - source_in == clips[index].duration_ms
        clips[index] = clips[index].model_copy(
            update={"source_in_ms": source_in, "source_out_ms": source_out}
        )
    return draft


def assets_for(
    bounds: dict[str, tuple[int | None, int | None]] | None = None,
    *,
    default: tuple[int | None, int | None] = (None, None),
) -> RenderAssets:
    """Each scene readable inside (from, until) ms of its source (else `default`)."""
    given = bounds or {}
    clips: dict[str, ClipAsset] = {}
    for scene_id in BOUNDS:
        from_ms, until_ms = given.get(scene_id, default)
        clips[scene_id] = ClipAsset(
            SOURCE, True, readable_until_ms=until_ms, readable_from_ms=from_ms
        )
    return RenderAssets(clips=clips, font=FONT)


def guarded(draft: TimelineDraft, *, start: int = 10_000, end: int = 16_000) -> RenderAssets:
    """Every scene is `start`-`end` ms of its source, guarded as the render service does."""
    from_, until = scene_read_bounds(start, end, 21_000)
    return assets_for(default=(from_, until))


def build(builder: FilterGraphBuilder, draft: TimelineDraft, assets: RenderAssets) -> FfmpegPlan:
    return builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def digest(plan: FfmpegPlan) -> str:
    return hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()


def seek_and_read(plan: FfmpegPlan) -> list[tuple[str, str]]:
    """The `-ss`/`-t` of every source input, in order (the output's own `-t` is left out)."""
    argv = plan.argv
    pairs = [
        (argv[i + 1], argv[i + 3])
        for i, part in enumerate(argv)
        if part == "-ss" and argv[i + 2] == "-t"
    ]
    return pairs


def video_chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


def audio_chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


def secs(ms: int) -> str:
    return f"{ms / 1000:.3f}"


def assert_planned_timing(plan: FfmpegPlan, draft: TimelineDraft) -> None:
    """Total length, every clip's slot and the storyboard points are the plan's."""
    clips = draft.timeline.tracks.video
    assert plan.expected_duration_ms == draft.timeline.duration_ms == 28_000
    assert plan.argv[plan.argv.index("-t", plan.argv.index("-filter_complex")) + 1] == "28.000"
    assert plan.time_points == tuple(c.timeline_in_ms + c.duration_ms // 2 for c in clips)
    # the only length a picture chain ends with is the clip's planned one (+ its overlap)
    for index, clip in enumerate(clips):
        match = re.search(r"trim=duration=([0-9.]+),", video_chain(plan, f"v{index}"))
        if match is None:  # a split clip: its stack is built from p0..pN
            match = re.search(r"trim=duration=([0-9.]+),", video_chain(plan, f"v{index}p0"))
        assert match is not None
        assert float(match.group(1)) * 1000 >= clip.duration_ms
    starts = {f"{c.timeline_in_ms / 1000:.3f}" for c in clips[1:]}
    offsets = re.findall(
        r"xfade=transition=\w+:duration=[0-9.]+:offset=([0-9.]+)", plan.filter_graph
    )
    assert len(offsets) == plan.filter_graph.count("xfade=") and set(offsets) <= starts


# ------------------------------------------------------------- unchanged: pinned before
def test_unknown_bounds_build_exactly_todays_graphs(
    builder: FilterGraphBuilder, muting: FilterGraphBuilder
) -> None:
    assert digest(build(builder, draft_with(), assets_for())) == CUT_SHA256
    assert digest(build(muting, draft_with(), assets_for())) == CUT_MUTED_SHA256
    split = draft_with({2: "dissolve"}, split_at=2)
    assert digest(build(builder, split, assets_for())) == SPLIT_UNKNOWN_SHA256
    soft = draft_with(SOFT, voice=True)
    assert digest(build(builder, soft, assets_for())) == SOFT_UNKNOWN_SHA256


def test_clips_well_inside_their_scene_build_exactly_todays_graphs(
    builder: FilterGraphBuilder, muting: FilterGraphBuilder
) -> None:
    """The scene is readable from 5 s to 16 s; no clip comes near either edge (they start at
    10 s and end by 15 s), so the guard changes nothing, down to the byte."""
    inside = assets_for(default=(5_000, 16_000))
    assert digest(build(builder, draft_with(), inside)) == CUT_SHA256
    assert digest(build(muting, draft_with(), inside)) == CUT_MUTED_SHA256
    soft = draft_with(SOFT, voice=True)
    assert digest(build(builder, soft, inside)) == SOFT_FULL_SHA256
    # only a lower bound, or only an upper one, behaves the same
    assert digest(build(builder, draft_with(), assets_for(default=(5_000, None)))) == CUT_SHA256
    assert digest(build(builder, draft_with(), assets_for(default=(None, 16_000)))) == CUT_SHA256


# ------------------------------------------------------------- the bounds
def test_the_guard_is_two_frames_at_30_fps() -> None:
    assert GUARD == 67


def test_a_scene_in_the_middle_of_the_file_loses_its_first_and_last_67_ms() -> None:
    assert scene_read_bounds(10_000, 16_000, 21_000) == (10_067, 15_933)


def test_a_scene_starting_at_0_has_no_start_guard() -> None:
    assert scene_read_bounds(0, 6_000, 21_000) == (0, 5_933)


def test_a_scene_ending_at_the_end_of_the_file_has_no_end_guard() -> None:
    assert scene_read_bounds(10_000, 21_000, 21_000) == (10_067, 21_000)
    # within the guard of the end (a proxy rounds the last boundary): still the end of the file
    assert scene_read_bounds(10_000, 20_958, 21_000) == (10_067, 20_958)
    assert scene_read_bounds(10_000, 20_934, 21_000) == (10_067, 20_934)
    # a clearly earlier end is a cut with a neighbour: guarded
    assert scene_read_bounds(10_000, 20_900, 21_000) == (10_067, 20_833)


def test_a_scene_end_past_the_file_reads_to_the_file_end() -> None:
    assert scene_read_bounds(10_000, 30_000, 20_950) == (10_067, 20_950)


def test_a_scene_covering_the_whole_file_has_no_guard_at_all() -> None:
    assert scene_read_bounds(0, 21_000, 21_000) == (0, 21_000)


def test_a_scene_too_short_for_two_guards_is_left_unguarded() -> None:
    assert scene_read_bounds(10_000, 10_150, 21_000) == (10_000, 10_150)
    assert scene_read_bounds(10_000, 10_100, 21_000) == (10_000, 10_100)


# ------------------------------------------------------------- the renderer
def test_a_clip_ending_at_its_scene_end_reads_67_ms_less_and_holds_its_last_frame(
    builder: FilterGraphBuilder,
) -> None:
    """(a) clip 0 is the last 2 s of its scene."""
    draft = draft_with(moved={0: (14_000, 16_000)})
    plan = build(builder, draft, guarded(draft))
    assert seek_and_read(plan)[0] == ("14.000", "1.933")
    chain = video_chain(plan, "v0")
    assert "tpad=stop_mode=clone:stop_duration=1.067," in chain  # 1 s safety + the 67 ms
    assert "start_mode" not in chain
    assert "trim=duration=2.000,setpts" in chain  # the clip is as long as planned
    assert_planned_timing(plan, draft)


def test_a_clip_starting_at_its_scene_start_seeks_67_ms_later_and_holds_its_first_frame(
    builder: FilterGraphBuilder,
) -> None:
    """(b) every clip of the draft starts exactly at its scene's start."""
    draft = draft_with()
    plan = build(builder, draft, guarded(draft))
    assert seek_and_read(plan)[0] == ("10.067", "1.933")
    chain = video_chain(plan, "v0")
    assert "tpad=start_mode=clone:start_duration=0.067:stop_mode=clone:stop_duration=1," in chain
    assert "trim=duration=2.000,setpts" in chain
    for index, clip in enumerate(draft.timeline.tracks.video):  # all of them
        assert seek_and_read(plan)[index][0] == "10.067", clip
    assert_planned_timing(plan, draft)


def test_a_clip_covering_a_whole_scene_does_both(builder: FilterGraphBuilder) -> None:
    """(c) the clip is the whole scene (10 000-12 000 ms of a source)."""
    draft = draft_with()
    assets = assets_for(default=scene_read_bounds(10_000, 12_000, 21_000))
    plan = build(builder, draft, assets)
    assert seek_and_read(plan)[0] == ("10.067", "1.866")
    chain = video_chain(plan, "v0")
    held = "start_mode=clone:start_duration=0.067:stop_mode=clone:stop_duration=1.067,"
    assert f"tpad={held}" in chain
    assert "trim=duration=2.000,setpts" in chain
    assert_planned_timing(plan, draft)


def test_a_clip_inside_the_guarded_window_is_not_touched_even_beside_a_guarded_one(
    builder: FilterGraphBuilder,
) -> None:
    """(d) clip 0 starts 1 s after its scene start, clip 1 starts at it."""
    draft = draft_with(moved={0: (11_000, 13_000)})
    plan = build(builder, draft, guarded(draft))
    assert seek_and_read(plan)[0] == ("11.000", "2.000")
    assert video_chain(plan, "v0") == (
        "[0:v:0]fps=30,tpad=stop_mode=clone:stop_duration=1,"
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
        "format=yuv420p,trim=duration=2.000,setpts=PTS-STARTPTS[v0]"
    )
    assert seek_and_read(plan)[1] == ("10.067", "3.933")


def test_a_soft_transition_out_of_a_clip_at_its_scene_end_is_a_hard_cut(
    builder: FilterGraphBuilder,
) -> None:
    """(f) the footage left after source_out is inside the guard: nothing to dissolve with, so
    the boundary cuts and the clip never reads past `scene end - guard`."""
    draft = draft_with({0: "dissolve"}, moved={0: (14_000, 16_000)})
    plan = build(builder, draft, guarded(draft))
    assert "xfade" not in plan.filter_graph and "acrossfade" not in plan.filter_graph
    ss, t = seek_and_read(plan)[0]
    assert float(ss) + float(t) <= (16_000 - GUARD) / 1000 + 1e-9
    assert (ss, t) == ("14.000", "1.933")
    assert "stop_duration=1.067," in video_chain(plan, "v0")
    assert_planned_timing(plan, draft)


def test_a_soft_transition_never_reads_into_the_guard(builder: FilterGraphBuilder) -> None:
    """Clip 0 ends 200 ms before its scene end: 133 ms are readable (a shorter dissolve)."""
    draft = draft_with({0: "dissolve"}, moved={0: (13_800, 15_800)})
    plan = build(builder, draft, guarded(draft))
    assert seek_and_read(plan)[0] == ("13.800", "2.133")
    assert "xfade=transition=fade:duration=0.133:offset=2.000" in plan.filter_graph
    assert "stop_duration=1," in video_chain(plan, "v0")  # nothing held
    # 99 ms readable: under the minimum, a hard cut
    short = draft_with({0: "dissolve"}, moved={0: (13_834, 15_834)})
    cut = build(builder, short, guarded(short))
    assert "xfade" not in cut.filter_graph
    assert seek_and_read(cut)[0] == ("13.834", "2.000")


def test_a_full_overlap_inside_the_window_still_dissolves_for_300_ms(
    builder: FilterGraphBuilder,
) -> None:
    draft = draft_with({0: "dissolve"})
    plan = build(builder, draft, guarded(draft))
    assert "xfade=transition=fade:duration=0.300:offset=2.000" in plan.filter_graph
    assert seek_and_read(plan)[0] == ("10.067", "2.233")  # 1.933 + 0.300
    assert "start_duration=0.067" in video_chain(plan, "v0")
    assert_planned_timing(plan, draft)


def test_every_case_keeps_the_planned_timing(builder: FilterGraphBuilder) -> None:
    """(g) length, slots and storyboard points do not move whatever is guarded."""
    for transitions in ({}, SOFT):
        draft = draft_with(
            transitions, moved={0: (14_000, 16_000), 3: (10_000, 15_000), 6: (13_000, 16_000)}
        )
        for assets in (guarded(draft), assets_for(), assets_for(default=(10_067, 15_933))):
            plan = build(builder, draft, assets)
            assert_planned_timing(plan, draft)
            for index, clip in enumerate(draft.timeline.tracks.video):
                assert clip.timeline_in_ms == sum(
                    c.duration_ms for c in draft.timeline.tracks.video[:index]
                )


def test_a_scene_starting_at_0_is_read_from_its_first_frame(builder: FilterGraphBuilder) -> None:
    """(h) a clip at the very start of the file has no start guard and holds nothing."""
    draft = draft_with(moved={0: (0, 2_000)})
    from_, until = scene_read_bounds(0, 6_000, 21_000)
    plan = build(builder, draft, assets_for({IDS[0]: (from_, until)}))
    assert seek_and_read(plan)[0] == ("0.000", "2.000")
    assert "start_mode" not in video_chain(plan, "v0")
    assert "adelay" not in audio_chain(plan, "a0")


def test_a_scene_ending_at_the_end_of_the_file_holds_nothing_at_its_end(
    builder: FilterGraphBuilder,
) -> None:
    """(h) the clip runs to the file's end: no neighbour, no guard, no hold."""
    draft = draft_with(moved={0: (19_000, 21_000)})
    bounds = scene_read_bounds(10_000, 21_000, 21_000)
    plan = build(builder, draft, assets_for({IDS[0]: bounds}))
    assert seek_and_read(plan)[0] == ("19.000", "2.000")
    chain = video_chain(plan, "v0")
    assert "stop_duration=1," in chain and "start_mode" not in chain


def test_an_unusable_window_keeps_todays_read(builder: FilterGraphBuilder) -> None:
    """Bounds that leave nothing of the clip (bad data) do not turn into a zero-length read."""
    draft = draft_with()
    plan = build(builder, draft, assets_for(default=(15_000, 15_050)))
    ss, t = seek_and_read(plan)[0]
    assert (ss, t) == ("10.000", "2.000")
    assert_planned_timing(plan, draft)


# ------------------------------------------------------------- sound stays with the picture
def test_kept_source_audio_is_delayed_by_the_held_first_frame(
    builder: FilterGraphBuilder,
) -> None:
    """The picture starts 67 ms later in the source and holds its first frame meanwhile; the
    sound that belongs to the frames after it must not start 67 ms early."""
    draft = draft_with()
    plan = build(builder, draft, guarded(draft))
    chain = audio_chain(plan, "a0")
    assert "adelay=67:all=1," in chain
    assert chain.index("aformat") < chain.index("adelay") < chain.index("apad")
    assert "apad=whole_dur=2.000,atrim=duration=2.000" in chain  # same length as the picture
    # nothing is delayed where nothing is held at the start
    inside = draft_with(moved={0: (11_000, 13_000)})
    clean = build(builder, inside, guarded(inside))
    assert "adelay" not in audio_chain(clean, "a0")


def test_the_delay_is_the_same_span_the_picture_holds(builder: FilterGraphBuilder) -> None:
    draft = draft_with()
    assets = assets_for(default=(10_040, 16_000))  # a 40 ms start guard
    plan = build(builder, draft, assets)
    assert "start_duration=0.040" in video_chain(plan, "v0")
    assert "adelay=40:all=1," in audio_chain(plan, "a0")
    assert seek_and_read(plan)[0] == ("10.040", "1.960")


def test_a_scene_without_audio_needs_no_delay(builder: FilterGraphBuilder) -> None:
    draft = draft_with()
    mute_assets = RenderAssets(
        clips={
            s: ClipAsset(SOURCE, False, readable_until_ms=15_933, readable_from_ms=10_067)
            for s in BOUNDS
        },
        font=FONT,
    )
    plan = build(builder, draft, mute_assets)
    assert "anullsrc" in audio_chain(plan, "a0") and "adelay" not in plan.filter_graph


# ------------------------------------------------------------- panels
def test_a_panel_obeys_the_same_bounds_and_holds_its_edges(builder: FilterGraphBuilder) -> None:
    """The split clip's own scene (clip 2) and its panel (scene 11) start at their scenes'
    start: both seek 67 ms later and hold the first frame; lengths stay."""
    draft = draft_with(split_at=2)
    plan = build(builder, draft, guarded(draft))
    seeks = seek_and_read(plan)
    assert seeks[2] == ("10.067", "4.933")
    panel = seeks[7]  # inputs: 7 clips, then the panel
    assert panel == ("10.067", "4.933")
    for label in ("v2p0", "v2p1"):
        chain = video_chain(plan, label)
        assert "tpad=start_mode=clone:start_duration=0.067:stop_mode=clone:" in chain
        assert "trim=duration=5.000," in chain
    assert_planned_timing(plan, draft)


def test_a_panel_at_its_scene_end_holds_its_last_frame(builder: FilterGraphBuilder) -> None:
    draft = draft_with(split_at=2)
    # the panel covers the last 5 s of scene 11 (10 000-16 000): 11 000-16 000
    clip = draft.timeline.tracks.video[2]
    panel = clip.panels[0].model_copy(update={"source_in_ms": 11_000, "source_out_ms": 16_000})
    draft.timeline.tracks.video[2] = clip.model_copy(update={"panels": [panel]})
    plan = build(builder, draft, guarded(draft))
    assert seek_and_read(plan)[7] == ("11.000", "4.933")
    chain = video_chain(plan, "v2p1")
    assert "stop_duration=1.067," in chain and "start_mode" not in chain
    assert "trim=duration=5.000," in chain


def test_a_panel_with_unknown_bounds_is_built_as_before(builder: FilterGraphBuilder) -> None:
    draft = draft_with({2: "dissolve"}, split_at=2)
    assert digest(build(builder, draft, assets_for())) == SPLIT_UNKNOWN_SHA256
