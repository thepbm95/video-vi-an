"""A `dissolve` is drawn long (about 1 s, `render_long_dissolve_ms`), every other xfade stays at
`render_dissolve_ms` (300). The long one is at most a third of the shorter clip; a clip too short
for even 300 ms of that gets the ordinary overlap. Every clip still starts at its planned time."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.prompts import EFFECT_RULES
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.planning.text_timing import DEFAULT_LONG_DISSOLVE_MS, scene_joins
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
    clip_overlaps,
    effective_overlaps,
    transition_joins,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

DISSOLVE = 300
LONG = 1000
FPS = 30
BOUNDS = make_bounds(20)
IDS = list(BOUNDS)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")


@dataclass(frozen=True)
class Clip:
    scene_id: str
    duration_ms: int
    transition_out: str = "cut"
    source_in_ms: int = 0


@dataclass(frozen=True)
class Asset:
    readable_until_ms: int | None = None


def pair(first: str, a_ms: int, b_ms: int) -> list[Clip]:
    return [Clip("a", a_ms, first), Clip("b", b_ms)]


def overlap(first: str, a_ms: int, b_ms: int, long: int = LONG) -> int:
    return clip_overlaps(pair(first, a_ms, b_ms), DISSOLVE, None, long)[0]


# ------------------------------------------------------------------ (a) the setting
def test_the_setting_defaults_to_one_second_and_leaves_the_ordinary_overlap_alone() -> None:
    settings = Settings(_env_file=None)
    assert settings.render_long_dissolve_ms == 1000 == DEFAULT_LONG_DISSOLVE_MS
    assert settings.render_dissolve_ms == 300


def test_a_dissolve_between_long_clips_overlaps_one_second() -> None:
    assert overlap("dissolve", 4000, 4000) == 1000
    assert clip_overlaps(pair("dissolve", 4000, 4000), DISSOLVE) == [1000, 0]  # the default
    joins = transition_joins(
        pair("dissolve", 4000, 4000), DISSOLVE, {"a": Asset(), "b": Asset()}, FPS
    )
    assert (joins[0].overlap_ms, joins[0].xfade, joins[0].custom) == (1000, "fade", None)


def test_the_setting_is_the_cap_and_300_gives_the_old_dissolve() -> None:
    assert overlap("dissolve", 6000, 6000, long=1500) == 1500
    assert overlap("dissolve", 6000, 6000, long=300) == 300  # what the dissolve was
    assert overlap("dissolve", 6000, 6000, long=0) == 0  # off: a hard cut


# ------------------------------------------------------------------ (b) at most a third, floor 300
@pytest.mark.parametrize(
    ("a_ms", "b_ms", "expected"),
    [
        (3000, 3000, 1000),  # a third of 3000 is exactly 1000
        (2400, 5000, 800),  # a third of the shorter (the outgoing one)
        (5000, 1500, 500),  # a third of the shorter (the incoming one)
        (2100, 2100, 700),
        (900, 4000, 300),  # a third is exactly the floor
    ],
)
def test_a_dissolve_is_at_most_a_third_of_the_shorter_clip(
    a_ms: int, b_ms: int, expected: int
) -> None:
    assert overlap("dissolve", a_ms, b_ms) == expected
    assert expected <= min(a_ms, b_ms) // 3 or expected == DISSOLVE


@pytest.mark.parametrize(
    ("a_ms", "b_ms", "expected"),
    [
        (800, 4000, 300),  # a third is 266: under 300, as before (300 is under half of 800)
        (700, 700, 300),
        (500, 500, 250),  # as before: at most half of either clip
        (3000, 599, 299),
    ],
)
def test_a_clip_too_short_for_300_ms_of_a_third_gets_the_old_overlap(
    a_ms: int, b_ms: int, expected: int
) -> None:
    assert overlap("dissolve", a_ms, b_ms) == expected
    assert overlap("dissolve", a_ms, b_ms, long=DISSOLVE) == expected  # exactly the old rule


# ------------------------------------------------------------------ (c) other kinds stay at 300
@pytest.mark.parametrize(
    "kind",
    ["fade_black", "slide", "slide_right", "wipe_left", "circle_open", "zoom", "blur", "pixelize"],
)
def test_every_other_xfade_keeps_the_ordinary_overlap(kind: str) -> None:
    assert overlap(kind, 6000, 6000) == 300
    assert overlap(kind, 6000, 6000, long=3000) == 300


@pytest.mark.parametrize("kind", ["cut", "match_cut"])
def test_a_cut_has_no_overlap(kind: str) -> None:
    assert overlap(kind, 6000, 6000) == 0


def test_the_footage_a_long_dissolve_needs_is_still_checked() -> None:
    clips = pair("dissolve", 4000, 4000)
    # 600 ms of footage after source_out: the dissolve shrinks to it, nothing is held
    assets = {"a": Asset(4600), "b": Asset()}
    assert effective_overlaps(clips, DISSOLVE, assets, FPS, LONG) == [600, 0]
    # under 100 ms: a hard cut
    assert effective_overlaps(clips, DISSOLVE, {"a": Asset(4050), "b": Asset()}, FPS, LONG) == [
        0,
        0,
    ]


# ------------------------------------------------------------------ (d) every clip starts on time
def draft_with(transitions: dict[int, str]) -> TimelineDraft:
    draft = make_effect_draft(BOUNDS, lambda raw: None).model_copy(deep=True)
    clips = draft.timeline.tracks.video
    for index, transition in transitions.items():
        clips[index] = clips[index].model_copy(update={"transition_out": transition})
    return draft


def build(long: int, draft: TimelineDraft, assets: dict[str, int | None] | None = None) -> Any:
    settings = Settings(_env_file=None, render_fps=FPS, render_long_dissolve_ms=long)
    builder = FilterGraphBuilder(settings, TextLayouter(ApproxMeasure()))
    limits = assets or {}
    render = RenderAssets(
        clips={s: ClipAsset(SOURCE, True, limits.get(s, 16_000)) for s in BOUNDS},
        voiceover=None,
        music=None,
        font=FONT,
    )
    return builder.build(draft, render, ffmpeg="ffmpeg", output=Path("out.mp4"))


def lengths(plan: Any) -> list[str]:
    """The `-t` of every source input, in order (the last `-t` is the output's)."""
    return [plan.argv[i + 1] for i, part in enumerate(plan.argv) if part == "-t"][:-1]


def offsets(plan: Any) -> list[tuple[str, str]]:
    found = re.findall(
        r"xfade=transition=(\w+):duration=([0-9.]+):offset=[0-9.]+", plan.filter_graph
    )
    return [(kind, seconds) for kind, seconds in found]


def test_the_long_dissolve_is_drawn_and_no_clip_moves() -> None:
    draft = draft_with({2: "dissolve", 4: "slide"})
    clips = draft.timeline.tracks.video
    assert clips[2].duration_ms == 5000 and clips[3].duration_ms >= 3000
    old = build(300, draft)
    new = build(LONG, draft)

    assert offsets(old) == [("fade", "0.300"), ("slideleft", "0.300")]
    assert offsets(new) == [("fade", "1.000"), ("slideleft", "0.300")]  # only the dissolve is long
    # the clips start where they were planned: same length, same time points, same xfade offsets
    assert new.expected_duration_ms == old.expected_duration_ms == draft.timeline.duration_ms
    assert new.time_points == old.time_points
    assert re.findall(r"offset=([0-9.]+)", new.filter_graph) == re.findall(
        r"offset=([0-9.]+)", old.filter_graph
    )
    for overlay in draft.timeline.tracks.text:
        window = f"between(t,{overlay.start_ms / 1000:.3f},{overlay.end_ms / 1000:.3f})"
        assert window in new.filter_graph
    # the outgoing clip is read 700 ms longer (1000 - 300) and the sound crossfades over 1 s
    assert lengths(new)[2] == "6.000" and lengths(old)[2] == "5.300"
    assert "acrossfade=d=1.000" in new.filter_graph


def test_the_long_dissolve_still_shortens_to_the_footage_left() -> None:
    draft = draft_with({2: "dissolve"})
    clip = draft.timeline.tracks.video[2]
    plan = build(LONG, draft, {clip.scene_id: clip.source_out_ms + 400})
    assert offsets(plan) == [("fade", "0.400")]
    assert plan.expected_duration_ms == draft.timeline.duration_ms


def test_the_text_timing_reads_the_long_overlap() -> None:
    clips = draft_with({2: "dissolve"}).timeline.tracks.video
    long = scene_joins(clips, DISSOLVE, FPS, LONG)
    short = scene_joins(clips, DISSOLVE, FPS, DISSOLVE)
    assert [j.overlap for j in long if j.index == 2] == [1000]
    assert [j.overlap for j in short if j.index == 2] == [300]
    assert [j.at for j in long] == [j.at for j in short]  # the scene change is where it was


# ------------------------------------------------------------------ (e) the instruction to the AI
def test_the_prompt_tells_the_ai_when_a_long_dissolve_fits() -> None:
    text = EFFECT_RULES
    assert "dissolve" in text and "1 giây" in text
    assert "cùng tông" in text
    assert "lệch tông" in text and "cut" in text
    assert "lời gốc" in text and "chữ quan trọng" in text
    assert "2–3 lần" in text
