"""A soft transition (dissolve, fade_black, slide, zoom) never holds a frozen frame.

The clip before a soft transition is made longer by its overlap with the next one, so the joined
video keeps the planned length. When its scene has less footage left after `source_out_ms` than
the planned overlap, the overlap shrinks to the footage that is left (so nothing is held); when
that is under 100 ms the boundary becomes a hard cut. Unknown footage (`readable_until_ms` None)
keeps the held frame, exactly as before. The planned timing never moves in any case."""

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
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    MusicInput,
    RenderAssets,
    VoiceoverAsset,
    place_panel_labels,
)
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    ApproxMeasure,
    TextLayouter,
    panel_label_top,
)

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)  # every scene runs 10-16 s of its source
IDS = list(BOUNDS)
LAYOUTER = TextLayouter(ApproxMeasure())
DISSOLVE_MS = 300
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 8000,
}
# clip i -> transition_out of the "every soft kind" fixture (clip 6 is the last one)
SOFT = {0: "dissolve", 1: "slide", 2: "zoom", 3: "fade_black", 4: "dissolve", 5: "cut"}

# sha256 of the graphs the code BEFORE this change built (pinned before it was written):
# every soft boundary with at least its full overlap of footage left, and every soft boundary
# with unknown footage. Neither may ever move.
FULL_FOOTAGE_SHA256 = "8c4a06cf558e8406200a3f828d8c61101f8e5c7d5f6af7e9a78d8c400f035130"
UNKNOWN_FOOTAGE_SHA256 = "135640a6f8e6f9d2dabaa64e3b3dbe570201e1c3f23ef604ce68881641017d63"
SPLIT_FULL_FOOTAGE_SHA256 = "29c5f6c2e567863b74c15f95efb338f226f0a44b68974a84da48096b183b94ce"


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


def video(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(
    transitions: dict[int, str], *, voice: bool = False, split_at: int | None = None
) -> TimelineDraft:
    """The 7-clip food_craving draft with `transitions`; `split_at`: that clip is a labelled
    split2 whose panel is scene 11. The transitions are set after validation (as a stored draft
    of a format that allows them would carry them)."""

    def edit(raw: dict[str, Any]) -> None:
        if split_at is not None:
            clip = video(raw, split_at)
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
    for index, transition in transitions.items():
        clips[index] = clips[index].model_copy(update={"transition_out": transition})
    return draft


def assets_for(
    until: dict[str, int | None] | None = None,
    *,
    default: int | None = 16_000,
    media: bool = False,
) -> RenderAssets:
    """Each scene readable up to `until[scene]` (else `default`) ms of its source."""
    limits = until or {}
    return RenderAssets(
        clips={s: ClipAsset(SOURCE, True, limits.get(s, default)) for s in BOUNDS},
        voiceover=VoiceoverAsset(Path("vo.mp3"), 4000) if media else None,
        music=MusicInput(Path("music.mp3"), 60_000) if media else None,
        font=FONT,
    )


def left_after(draft: TimelineDraft, index: int, left_ms: int) -> dict[str, int | None]:
    """Clip `index`'s scene has exactly `left_ms` of footage after its source_out."""
    clip = draft.timeline.tracks.video[index]
    return {clip.scene_id: clip.source_out_ms + left_ms}


def build(builder: FilterGraphBuilder, draft: TimelineDraft, assets: RenderAssets) -> FfmpegPlan:
    return builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def digest(plan: FfmpegPlan) -> str:
    return hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()


def input_lengths(plan: FfmpegPlan) -> list[str]:
    """The `-t` of every source input, in order (the last `-t` is the output's)."""
    return [plan.argv[i + 1] for i, part in enumerate(plan.argv) if part == "-t"][:-1]


def video_chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


def start_of(draft: TimelineDraft, index: int) -> str:
    """Clip `index`'s planned start in seconds, as the graph writes it."""
    return f"{draft.timeline.tracks.video[index].timeline_in_ms / 1000:.3f}"


def assert_planned_timing(plan: FfmpegPlan, draft: TimelineDraft) -> None:
    """Total length, every clip start, text windows and storyboard points are the plan's."""
    clips = draft.timeline.tracks.video
    assert plan.expected_duration_ms == draft.timeline.duration_ms == 28_000
    assert plan.argv[plan.argv.index("-t", plan.argv.index("-filter_complex")) + 1] == "28.000"
    assert plan.time_points == tuple(c.timeline_in_ms + c.duration_ms // 2 for c in clips)
    for overlay in draft.timeline.tracks.text:
        window = f"between(t,{overlay.start_ms / 1000:.3f},{overlay.end_ms / 1000:.3f})"
        assert window in plan.filter_graph
    # every xfade starts exactly at the planned start of the clip it brings in
    starts = {f"{c.timeline_in_ms / 1000:.3f}" for c in clips[1:]}
    offsets = re.findall(
        r"xfade=transition=\w+:duration=[0-9.]+:offset=([0-9.]+)", plan.filter_graph
    )
    assert len(offsets) == plan.filter_graph.count("xfade=") and set(offsets) <= starts


# ---------------------------------------------------------------- unchanged: pinned before
def test_full_footage_left_builds_exactly_todays_graph(builder: FilterGraphBuilder) -> None:
    draft = draft_with(SOFT, voice=True)
    plan = build(builder, draft, assets_for(media=True))
    assert digest(plan) == FULL_FOOTAGE_SHA256
    assert plan.filter_graph.count("xfade=") == 5
    # exactly the full overlap left (the edge) is still the full overlap
    clips = draft.timeline.tracks.video
    edge: dict[str, int | None] = {c.scene_id: c.source_out_ms + DISSOLVE_MS for c in clips[:5]}
    assert build(builder, draft, assets_for(edge, media=True)).filter_graph == plan.filter_graph
    assert_planned_timing(plan, draft)


def test_unknown_footage_still_holds_the_last_frame_as_today(builder: FilterGraphBuilder) -> None:
    draft = draft_with(SOFT, voice=True)
    plan = build(builder, draft, assets_for(default=None, media=True))
    assert digest(plan) == UNKNOWN_FOOTAGE_SHA256
    assert plan.filter_graph.count("tpad=stop_mode=clone:stop_duration=1.300,") == 5
    assert_planned_timing(plan, draft)


def test_a_split_clip_with_full_footage_builds_exactly_todays_graph(
    builder: FilterGraphBuilder,
) -> None:
    draft = draft_with({2: "dissolve", 4: "slide"}, split_at=2)
    plan = build(builder, draft, assets_for())
    assert digest(plan) == SPLIT_FULL_FOOTAGE_SHA256
    assert_planned_timing(plan, draft)


def test_unknown_footage_of_one_scene_holds_only_that_clip(builder: FilterGraphBuilder) -> None:
    draft = draft_with({2: "dissolve", 4: "dissolve"})
    plan = build(builder, draft, assets_for({IDS[2]: None}))
    assert input_lengths(plan)[2] == "5.000"
    assert "tpad=stop_mode=clone:stop_duration=1.300," in video_chain(plan, "v2")
    assert "trim=duration=5.300,setpts" in video_chain(plan, "v2")
    assert plan.filter_graph.count("xfade=transition=fade:duration=0.300") == 2
    assert_planned_timing(plan, draft)


# ---------------------------------------------------------------- shorter overlap, no hold
def test_partial_footage_shortens_the_overlap_to_what_is_left(
    builder: FilterGraphBuilder,
) -> None:
    draft = draft_with({2: "dissolve", 4: "dissolve"})
    clips = draft.timeline.tracks.video
    assert clips[2].duration_ms == 5_000 and clips[2].source_out_ms == 15_000
    plan = build(builder, draft, assets_for(left_after(draft, 2, 120)))

    graph = plan.filter_graph
    assert f"xfade=transition=fade:duration=0.120:offset={start_of(draft, 3)}" in graph
    assert "acrossfade=d=0.120" in graph
    # the other boundary keeps its full overlap and its planned offset
    assert f"xfade=transition=fade:duration=0.300:offset={start_of(draft, 5)}" in graph
    assert graph.count("acrossfade=d=0.300") == 1
    # the outgoing clip reads exactly what is left and holds nothing beyond the safety pad
    assert input_lengths(plan)[2] == "5.120"
    assert "trim=duration=5.120,setpts" in video_chain(plan, "v2")
    assert "apad=whole_dur=5.120,atrim=duration=5.120" in graph
    assert graph.count("tpad=stop_mode=clone:stop_duration=1,") == 7
    assert "stop_duration=1." not in graph
    assert_planned_timing(plan, draft)


def test_the_shorter_overlap_crossfades_the_picture_only_when_muted(
    muting: FilterGraphBuilder,
) -> None:
    draft = draft_with({2: "zoom"})
    plan = build(muting, draft, assets_for(left_after(draft, 2, 150)))
    assert "xfade=transition=zoomin:duration=0.150:offset=11.000" in plan.filter_graph
    assert "acrossfade" not in plan.filter_graph
    assert "stop_duration=1." not in plan.filter_graph
    assert_planned_timing(plan, draft)


def test_exactly_100_ms_left_is_still_a_soft_transition(builder: FilterGraphBuilder) -> None:
    draft = draft_with({2: "slide"})
    plan = build(builder, draft, assets_for(left_after(draft, 2, 100)))
    assert "xfade=transition=slideleft:duration=0.100:offset=11.000" in plan.filter_graph
    assert "acrossfade=d=0.100" in plan.filter_graph
    assert input_lengths(plan)[2] == "5.100"
    assert_planned_timing(plan, draft)


# ---------------------------------------------------------------- too little: a hard cut
@pytest.mark.parametrize("left_ms", [0, 40, 99])
def test_under_100_ms_left_the_only_soft_boundary_is_a_hard_cut(
    builder: FilterGraphBuilder, left_ms: int
) -> None:
    draft = draft_with({2: "dissolve"}, voice=True)
    assets = assets_for(left_after(draft, 2, left_ms), media=True)
    plan = build(builder, draft, assets)
    cut = build(builder, draft_with({}, voice=True), assets)
    # the same graph as a plain cut there: one n-way concat, nothing read past source_out
    assert plan.filter_graph == cut.filter_graph
    assert "concat=n=7:v=1:a=1" in plan.filter_graph
    assert "xfade" not in plan.filter_graph and "acrossfade" not in plan.filter_graph
    assert input_lengths(plan)[2] == "5.000"
    assert "stop_duration=1." not in plan.filter_graph
    assert_planned_timing(plan, draft)


def test_a_hard_cut_between_soft_transitions_keeps_picture_and_sound_in_order(
    builder: FilterGraphBuilder,
) -> None:
    draft = draft_with({1: "dissolve", 2: "dissolve", 4: "fade_black"})
    plan = build(builder, draft, assets_for(left_after(draft, 2, 40)))
    graph = plan.filter_graph
    # boundary 2 -> 3 is a concat of the joined picture and sound so far with clip 3
    assert "[j2v][j2a][v3][a3]concat=n=2:v=1:a=1[c3v][j3a]" in graph
    assert "[c3v]fps=30[j3v]" in graph
    # the boundaries around it keep their full overlap at their planned offsets
    assert f"[j1v][v2]xfade=transition=fade:duration=0.300:offset={start_of(draft, 2)}" in graph
    assert f"xfade=transition=fadeblack:duration=0.300:offset={start_of(draft, 5)}" in graph
    assert graph.count("xfade=") == 2 and graph.count("acrossfade=d=0.300") == 2
    assert input_lengths(plan)[2] == "5.000"
    assert "trim=duration=5.000,setpts" in video_chain(plan, "v2")
    assert "apad=whole_dur=5.000,atrim=duration=5.000" in graph
    assert "stop_duration=1." not in graph
    assert_planned_timing(plan, draft)


# ---------------------------------------------------------------- split layouts
def test_a_split_clip_reads_its_own_scene_and_its_panel_still_holds(
    builder: FilterGraphBuilder,
) -> None:
    draft = draft_with({2: "dissolve"}, split_at=2)
    plan = build(builder, draft, assets_for(left_after(draft, 2, 120)))
    own, panel = video_chain(plan, "v2p0"), video_chain(plan, "v2p1")
    assert "tpad=stop_mode=clone:stop_duration=1," in own and "trim=duration=5.120," in own
    # the panel is never read past its own source_out: it holds for the (shorter) overlap
    assert "tpad=stop_mode=clone:stop_duration=1.120," in panel and "trim=duration=5.120," in panel
    assert "xfade=transition=fade:duration=0.120:offset=11.000" in plan.filter_graph
    assert_planned_timing(plan, draft)

    cut = build(builder, draft, assets_for(left_after(draft, 2, 0)))
    for label in ("v2p0", "v2p1"):
        chain = video_chain(cut, label)
        assert "tpad=stop_mode=clone:stop_duration=1," in chain and "trim=duration=5.000," in chain
    assert "concat=n=7:v=1:a=1" in cut.filter_graph
    assert_planned_timing(cut, draft)


# ---------------------------------------------------------------- labels follow the picture
def label_blocked_only_by_the_next_clip(raw: dict[str, Any]) -> None:
    """Clip 2 is a labelled split2 dissolving into clip 3; a top body text starts with clip 3,
    right where clip 2's own label would go."""
    clip = video(raw, 2)
    clip["transition_out"] = "dissolve"
    start = BOUNDS[IDS[10]].start_ms
    length = clip["source_out_ms"] - clip["source_in_ms"]
    clip.update(
        layout="split2",
        label="Cận cảnh",
        panels=[{"scene_id": IDS[10], "source_in_ms": start, "source_out_ms": start + length}],
    )
    nxt = video(raw, 3)
    raw["timeline"]["tracks"]["text"].insert(
        1,
        {
            "text": "Thơm lừng",
            "start_ms": nxt["timeline_in_ms"],
            "end_ms": nxt["timeline_in_ms"] + 2_000,
            "style": "body",
            "position": "top",
        },
    )


def test_the_label_window_uses_the_overlap_the_picture_really_has(
    builder: FilterGraphBuilder,
) -> None:
    draft = make_effect_draft(BOUNDS, label_blocked_only_by_the_next_clip)
    timeline = draft.timeline
    top = panel_label_top(0, 2)

    planned = place_panel_labels(timeline, LAYOUTER, DISSOLVE_MS)
    assert planned[0].layout is not None and planned[0].layout.top != top  # moved down
    cut = place_panel_labels(timeline, LAYOUTER, DISSOLVE_MS, overlaps=[0] * 7)
    assert cut[0].layout is not None and cut[0].layout.top == top

    # the renderer places it with the overlap it renders: a hard cut leaves the top free
    hard = build(builder, draft, assets_for(left_after(draft, 2, 0)))
    assert f":y={round(top + BOX_PADDING)}" in video_chain(hard, "v2")
    full = build(builder, draft, assets_for())
    assert planned[0].layout is not None
    assert f":y={round(planned[0].layout.top + BOX_PADDING)}" in video_chain(full, "v2")
