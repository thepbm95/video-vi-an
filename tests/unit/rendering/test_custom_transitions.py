"""Custom ("built") transitions: a filter chain of its own over the tail of clip A and the head
of clip B instead of an FFmpeg `xfade` (filtergraph.CUSTOM_TRANSITIONS).

A test kind is registered for the duration of a test (the production table may be empty); the
timeline value is set after validation, as a stored draft of a format allowing it would carry it.
What must hold: the render keeps exactly the length and the planned start of every clip that the
same boundary drawn as an xfade with the same overlap has; a boundary without room for the kind's
lead-in/overlap/settle falls back to its xfade (or a hard cut) with a warning, never a failed
render; graphs without a custom transition do not change (the pinned SHA256 tests elsewhere)."""

import re
from collections import Counter
from dataclasses import replace

import pytest
from tests.unit.rendering.test_filtergraph import build as build_plan
from tests.unit.rendering.test_filtergraph import draft_and_assets

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    CUSTOM_TRANSITIONS,
    FILTER_GRAPH_FILE,
    FILTER_GRAPH_FILE_MIN_CHARS,
    MIN_SOFT_OVERLAP_MS,
    XFADE_TRANSITIONS,
    CustomTransition,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    clip_overlaps,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

FPS = 30
KIND = "test_swap"  # not a timeline value: registered by the fixture only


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
    """A plain cross-fade over the whole effect (numbers and fixed names only)."""
    last = lead + overlap + settle - 1
    return f"[{ta}][{tb}]blend=all_expr='A+(B-A)*min(1,N/{last})'[{out}]"


SPEC = CustomTransition(
    overlap_ms=500,
    lead_ms=300,
    settle_ms=300,
    min_overlap_ms=400,
    fallback_xfade="fadewhite",
    builder=blend_builder,
)
LEAD, OVERLAP, SETTLE = 9, 15, 9  # SPEC in frames at 30 fps


@pytest.fixture
def custom(monkeypatch: pytest.MonkeyPatch) -> CustomTransition:
    monkeypatch.setitem(CUSTOM_TRANSITIONS, KIND, SPEC)
    return SPEC


def builder(**overrides: object) -> FilterGraphBuilder:
    settings = Settings(_env_file=None, render_fps=FPS, render_long_dissolve_ms=300)  # type: ignore[call-arg]
    return FilterGraphBuilder(settings.model_copy(update=overrides), TextLayouter(ApproxMeasure()))


def with_kind(draft: TimelineDraft, kind: str, *indexes: int) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    for index in indexes:
        clips[index] = clips[index].model_copy(update={"transition_out": kind})
    return changed


def left_after(
    draft: TimelineDraft, assets: RenderAssets, index: int, left_ms: int
) -> RenderAssets:
    """Clip `index`'s scene has exactly `left_ms` of footage after its source_out."""
    clip = draft.timeline.tracks.video[index]
    clips = dict(assets.clips)
    clips[clip.scene_id] = replace(
        clips[clip.scene_id], readable_until_ms=clip.source_out_ms + left_ms
    )
    return replace(assets, clips=clips)


def readable(assets: RenderAssets, until_ms: int = 16_000) -> RenderAssets:
    """Every scene readable to its end (the fixture's scenes run 10-16 s of their source)."""
    return replace(
        assets,
        clips={s: replace(a, readable_until_ms=until_ms) for s, a in assets.clips.items()},
    )


def input_lengths(plan: FfmpegPlan) -> list[str]:
    return [plan.argv[i + 1] for i, part in enumerate(plan.argv) if part == "-t"][:-1]


def defined_labels(graph: str) -> list[str]:
    """Every output label of the graph (the labels a chain ends with), in order."""
    labels: list[str] = []
    for chain in graph.split(";"):
        tail = re.search(r"((?:\[[^\]]+\])+)$", chain)
        if tail:
            labels += re.findall(r"\[([^\]]+)\]", tail.group(1))
    return labels


def frames(ms: int) -> int:
    return ms * FPS // 1000


# ------------------------------------------------------------------ the tables
def test_every_custom_kind_is_complete_and_falls_back_to_an_xfade() -> None:
    """Holds for the kinds T2/T3 add: a fallback FFmpeg xfade name, a sane minimum overlap."""
    assert not set(CUSTOM_TRANSITIONS) & set(XFADE_TRANSITIONS)
    for name, spec in CUSTOM_TRANSITIONS.items():
        # an FFmpeg xfade the timeline has no name for may be a fallback (split_curtain: horzopen)
        assert spec.fallback_xfade in {*XFADE_TRANSITIONS.values(), "horzopen"}, name
        assert MIN_SOFT_OVERLAP_MS <= spec.min_overlap_ms <= spec.overlap_ms, name
        assert spec.lead_ms >= 0 and spec.settle_ms >= 0, name


def test_a_custom_kind_plans_its_own_overlap_instead_of_the_dissolve_length(
    custom: CustomTransition,
) -> None:
    draft, _ = draft_and_assets()
    clips = with_kind(draft, KIND, 2).timeline.tracks.video
    assert clip_overlaps(clips, 300) == [0, 0, 500, 0, 0, 0, 0]
    # still at most half of either clip
    nxt = clips[3]
    short = list(clips)
    short[3] = nxt.model_copy(update={"source_out_ms": nxt.source_in_ms + 800})
    assert short[3].duration_ms == 800
    assert clip_overlaps(short, 300)[2] == 400
    dissolve = with_kind(draft, "dissolve", 2).timeline.tracks.video
    assert clip_overlaps(dissolve, 300, None, 300) == [0, 0, 300, 0, 0, 0, 0]


# ------------------------------------------------------------------ same length, same times
def test_a_custom_transition_keeps_the_length_and_times_of_an_xfade_with_the_same_overlap(
    custom: CustomTransition,
) -> None:
    draft, plain = draft_and_assets()
    assets = readable(plain)
    plan = build_plan(builder(), with_kind(draft, KIND, 2), assets)
    xfade = build_plan(
        builder(render_dissolve_ms=500, render_long_dissolve_ms=500),
        with_kind(draft, "dissolve", 2),
        assets,
    )

    assert plan.expected_duration_ms == xfade.expected_duration_ms == 28_000
    assert input_lengths(plan) == input_lengths(xfade)  # clip 2 reads 500 ms more, as with xfade
    assert draft.timeline.tracks.video[2].duration_ms == 5000
    assert input_lengths(plan)[2] == "5.500"
    assert plan.time_points == xfade.time_points
    assert plan.argv[-14:] == xfade.argv[-14:]  # same output length (-t) and encoding
    assert plan.warnings == ()

    graph = plan.filter_graph
    assert "xfade" not in graph  # a custom kind never falls into the xfade "fade" default
    assert graph.count("concat=n=3:v=1:a=0") == 1
    assert "acrossfade=d=0.500" in graph  # the sound crossfades exactly as with the xfade
    # A before: every frame up to the lead-in; B after: from the end of the settle on
    start_b = frames(draft.timeline.tracks.video[3].timeline_in_ms)  # B's planned first frame
    assert start_b == 330
    assert f"trim=end_frame={start_b - LEAD}," in graph
    assert f"trim=start_frame={start_b - LEAD}:end_frame={start_b + OVERLAP}," in graph
    assert f"trim=start_frame={OVERLAP + SETTLE}," in graph
    # the effect lasts lead + overlap + settle frames, so the joined length is A + B - overlap
    m = LEAD + OVERLAP + SETTLE
    assert f"trim=end_frame={m},setpts=N/({FPS}*TB)" in graph
    # B enters LEAD frames into the effect (its first frame held before): at its planned start
    assert f"tpad=start={LEAD}:start_mode=clone" in graph


def test_the_audio_and_muted_paths_both_join_with_the_custom_picture(
    custom: CustomTransition,
) -> None:
    draft, assets = draft_and_assets()
    muted = build_plan(builder(render_source_audio="mute"), with_kind(draft, KIND, 2), assets)
    assert "acrossfade" not in muted.filter_graph
    assert muted.filter_graph.count("concat=n=3:v=1:a=0") == 1
    assert muted.expected_duration_ms == 28_000


def test_two_custom_transitions_in_one_video_never_share_a_label(custom: CustomTransition) -> None:
    draft, assets = draft_and_assets()
    plan = build_plan(builder(), with_kind(with_kind(draft, "dissolve", 3), KIND, 1, 4), assets)
    graph = plan.filter_graph
    assert graph.count("concat=n=3:v=1:a=0") == 2
    assert graph.count("xfade=transition=fade:") == 1
    labels = defined_labels(graph)
    assert labels, graph
    duplicated = [label for label, count in Counter(labels).items() if count > 1]
    assert duplicated == []
    assert plan.expected_duration_ms == 28_000


def test_an_unknown_footage_end_keeps_the_planned_custom_overlap(custom: CustomTransition) -> None:
    draft, assets = draft_and_assets()  # readable_until_ms None everywhere
    plan = build_plan(builder(), with_kind(draft, KIND, 2), assets)
    assert "concat=n=3" in plan.filter_graph and plan.warnings == ()
    # the planned part is read, the 500 ms overlap holds the last frame (as an xfade's does)
    assert input_lengths(plan)[2] == "5.000"
    assert "trim=duration=5.500," in plan.filter_graph


# ------------------------------------------------------------------ one overlap, whole frames
def drawn_frames(graph: str) -> int:
    """N: the frames of the overlap the picture takes (the second trim of the A part)."""
    first, last = re.search(r"trim=start_frame=(\d+):end_frame=(\d+),", graph).groups()  # type: ignore[union-attr]
    return int(last) - int(first) - int(re.search(r"tpad=start=(\d+):", graph).group(1))  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("fps", "planned_ms", "frames_n"),
    [(25, 500, 12), (25, 700, 17), (25, 480, 12), (30, 450, 13), (30, 500, 15), (24, 500, 12)],
)
def test_the_sound_crossfades_exactly_as_long_as_the_picture_overlaps(
    monkeypatch: pytest.MonkeyPatch, fps: int, planned_ms: int, frames_n: int
) -> None:
    """The picture overlaps N whole frames; the acrossfade, the extra source read and the next
    clip's start use that one overlap (never longer than planned), so the sound is as long as the
    picture to within the rounding of a millisecond and nothing after it moves."""
    spec = replace(SPEC, overlap_ms=planned_ms, min_overlap_ms=planned_ms * 6 // 10)
    monkeypatch.setitem(CUSTOM_TRANSITIONS, KIND, spec)
    draft, plain = draft_and_assets()
    plan = build_plan(builder(render_fps=fps), with_kind(draft, KIND, 2), readable(plain))
    graph = plan.filter_graph
    assert plan.warnings == ()
    assert drawn_frames(graph) == frames_n
    (crossfade,) = re.findall(r"acrossfade=d=([\d.]+)", graph)
    assert abs(float(crossfade) * fps - frames_n) < 0.05  # frames_n / fps seconds
    assert float(crossfade) <= planned_ms / 1000
    assert input_lengths(plan)[2] == f"{5 + float(crossfade):.3f}"  # clip 2 reads exactly that more
    assert plan.expected_duration_ms == 28_000  # every later clip starts where it was planned
    reference = build_plan(builder(render_fps=fps), with_kind(draft, "cut", 2), readable(plain))
    assert plan.time_points == reference.time_points


def test_an_overlap_that_is_whole_frames_is_left_as_it_is() -> None:
    """The default kinds at the default 30 fps: 500-700 ms are whole frames, nothing changes."""
    draft, plain = draft_and_assets()
    for kind in ("whip", "zoom_through", "flash_hit"):
        plan = build_plan(builder(), with_kind(draft, kind, 2), readable(plain))
        spec = CUSTOM_TRANSITIONS[kind]
        assert f"acrossfade=d={spec.overlap_ms / 1000:.3f}" in plan.filter_graph, kind


# ------------------------------------------------------------------ falling back
def test_too_little_footage_left_falls_back_to_the_kinds_xfade_with_a_warning(
    custom: CustomTransition,
) -> None:
    draft, assets = draft_and_assets()
    changed = with_kind(draft, KIND, 2)
    short = left_after(changed, assets, 2, 300)  # under the kind's 400 ms minimum
    plan = build_plan(builder(), changed, short)
    graph = plan.filter_graph
    assert "concat=n=3" not in graph
    assert "xfade=transition=fadewhite:duration=0.300:" in graph  # the ordinary soft overlap
    assert input_lengths(plan)[2] == "5.300"
    assert plan.expected_duration_ms == 28_000
    (warning,) = plan.warnings
    assert warning.startswith("transition_simplified: clip 2 ")
    assert KIND in warning and "fadewhite" in warning


def test_almost_no_footage_left_is_a_hard_cut_with_a_warning(custom: CustomTransition) -> None:
    draft, assets = draft_and_assets()
    changed = with_kind(draft, KIND, 2)
    plan = build_plan(builder(), changed, left_after(changed, assets, 2, MIN_SOFT_OVERLAP_MS - 50))
    graph = plan.filter_graph
    assert "xfade" not in graph and "concat=n=3" not in graph
    assert input_lengths(plan)[2] == "5.000"
    assert plan.expected_duration_ms == 28_000
    (warning,) = plan.warnings
    assert warning.startswith("transition_simplified: clip 2 ") and "hard cut" in warning


def test_a_clip_without_room_for_the_lead_in_after_a_settle_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clips 2 and 3 are 5 s (150 frames). Clip 2 -> 3 fits (72 lead, 15 + 72 into clip 3);
    clip 3 -> 4 would need clip 3's 87 frames of settle plus 72 of lead-in: more than its 150."""
    long = replace(SPEC, lead_ms=2400, settle_ms=2400)
    monkeypatch.setitem(CUSTOM_TRANSITIONS, KIND, long)
    draft, assets = draft_and_assets()
    plan = build_plan(builder(), with_kind(draft, KIND, 2, 3), assets)
    graph = plan.filter_graph
    assert graph.count("concat=n=3:v=1:a=0") == 1
    assert graph.count("xfade=transition=fadewhite:duration=0.300:") == 1
    (warning,) = plan.warnings
    assert warning.startswith("transition_simplified: clip 3 ")
    assert plan.expected_duration_ms == 28_000


def test_a_next_clip_without_room_for_the_settle_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clip 3 has 150 frames: 15 of overlap and 138 of settle leave none of it after."""
    monkeypatch.setitem(CUSTOM_TRANSITIONS, KIND, replace(SPEC, settle_ms=4600))
    draft, assets = draft_and_assets()
    plan = build_plan(builder(), with_kind(draft, KIND, 2), assets)
    assert "concat=n=3" not in plan.filter_graph
    assert "xfade=transition=fadewhite:" in plan.filter_graph
    assert len(plan.warnings) == 1


# ------------------------------------------------------------------ long graphs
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
    """A cross-fade behind a per-frame table as long as the CGI kinds build."""
    noise = ",".join(f"null@{out}n{i}" for i in range(FILTER_GRAPH_FILE_MIN_CHARS // 10))
    return blend_builder(
        ta=ta, tb=tb, out=f"{out}_b", lead=lead, overlap=overlap, settle=settle,
        width=width, height=height, fps=fps,
    ) + f";[{out}_b]{noise}[{out}]"  # fmt: skip


def test_a_long_graph_is_passed_in_a_file_and_a_short_one_on_the_command_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft, assets = draft_and_assets()
    short = build_plan(builder(), with_kind(draft, "dissolve", 2), assets)
    assert len(short.filter_graph) < FILTER_GRAPH_FILE_MIN_CHARS
    assert short.argv[short.argv.index("-filter_complex") + 1] == short.filter_graph
    assert FILTER_GRAPH_FILE not in {staged.name for staged in short.staged}

    monkeypatch.setitem(CUSTOM_TRANSITIONS, KIND, replace(SPEC, builder=long_builder))
    plan = build_plan(builder(), with_kind(draft, KIND, 2), assets)
    assert len(plan.filter_graph) > FILTER_GRAPH_FILE_MIN_CHARS
    assert "-filter_complex" not in plan.argv
    assert plan.argv[plan.argv.index("-/filter_complex") + 1] == FILTER_GRAPH_FILE
    assert plan.filter_graph not in plan.argv
    (graph_file,) = [staged for staged in plan.staged if staged.name == FILTER_GRAPH_FILE]
    assert graph_file.text == plan.filter_graph
    assert sum(len(part) + 1 for part in plan.argv) < 32_000  # the Windows command line limit
