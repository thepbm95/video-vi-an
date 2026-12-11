"""The split_curtain transition (rendering/cgi_transitions.py): A parts into two halves that slide
to the sides with a motion blur and a cast shadow, revealing B behind them.

It is a builder of the custom-transition frame, so what must hold for it is what holds for the
CGI ones: the chains end in the one label the frame hands over, every label of its own starts with
it, the graph holds only numbers and fixed filter names, pixel sizes follow the width and the whole
effect covers exactly its frames."""

import re
from typing import get_args

import pytest
from tests.unit.rendering.test_cgi_transitions import (
    builder,
    draw,
    filter_names,
)
from tests.unit.rendering.test_filtergraph import build as build_plan
from tests.unit.rendering.test_filtergraph import draft_and_assets

from vian_studio.planning.effects import SOFT_TRANSITIONS
from vian_studio.planning.formats import FORMATS, Transition
from vian_studio.planning.prompts import TRANSITION_TEXT
from vian_studio.rendering.cgi_transitions import CGI_TRANSITIONS, curtain_ease
from vian_studio.rendering.filtergraph import (
    CUSTOM_TRANSITIONS,
    MIN_SOFT_OVERLAP_MS,
    XFADE_TRANSITIONS,
)

KIND = "split_curtain"
SIZES = ((540, 960, 30), (1080, 1920, 30), (540, 960, 24), (720, 1280, 30))
FILTERS = frozenset(
    "color format trim geq scale overlay split crop gblur perspective setpts".split()
)


# ------------------------------------------------------------------ the tables
def test_split_curtain_is_a_custom_strong_transition_with_a_horzopen_fallback() -> None:
    assert KIND in CGI_TRANSITIONS and KIND in CUSTOM_TRANSITIONS
    assert KIND not in XFADE_TRANSITIONS
    assert KIND not in SOFT_TRANSITIONS  # strong: at most two a video
    spec = CUSTOM_TRANSITIONS[KIND]
    assert spec.fallback_xfade == "horzopen"
    assert (spec.lead_ms, spec.overlap_ms, spec.settle_ms) == (200, 400, 300)
    assert MIN_SOFT_OVERLAP_MS <= spec.min_overlap_ms <= spec.overlap_ms
    assert spec.min_overlap_ms >= spec.overlap_ms // 2


def test_split_curtain_is_the_last_transition_and_is_planned_for_three_formats() -> None:
    assert list(get_args(Transition))[-1] == KIND
    assert {key for key, fmt in FORMATS.items() if KIND in fmt.transitions} == {
        "story",
        "space",
        "guest_pov",
    }


def test_split_curtain_is_described_in_a_few_words() -> None:
    text = TRANSITION_TEXT[KIND]
    assert text.startswith("split_curtain (rèm giữa khung tách đôi để lộ cảnh sau;")
    assert len(text.split()) <= 20  # timeline-v18: the whole line
    assert "tiếng" not in text


# ------------------------------------------------------------------ the graph
@pytest.mark.parametrize(("width", "height", "fps"), SIZES)
def test_labels_are_the_frames_or_start_with_out_and_each_is_made_and_used_once(
    width: int, height: int, fps: int
) -> None:
    graph, _ = draw(KIND, width, height, fps)
    labels = re.findall(r"\[([^\]]+)\]", graph)
    counts = {label: labels.count(label) for label in set(labels)}
    assert counts.pop("ct0_ta") == 1 and counts.pop("ct0_tb") == 1
    assert counts.pop("ct0_fx") == 1
    for label, count in counts.items():
        assert label.startswith("ct0_fx_"), label
        assert count == 2, (label, count)


@pytest.mark.parametrize(("width", "height", "fps"), SIZES)
def test_the_graph_holds_numbers_and_fixed_filter_names_only(
    width: int, height: int, fps: int
) -> None:
    graph, _ = draw(KIND, width, height, fps)
    assert re.fullmatch(r"[A-Za-z0-9_\[\];:=,.'()+\-*/<> ]+", graph)
    assert not re.search(r"\d[eE][-+]?\d", graph)  # no 1e-05 style numbers
    assert "nan" not in graph.lower() and "inf" not in graph.lower()
    assert filter_names(graph) <= FILTERS, filter_names(graph) - FILTERS
    assert graph.endswith("[ct0_fx]")
    assert "tiếng" not in graph


def test_two_transitions_of_one_video_share_no_label() -> None:
    first, _ = draw(KIND, 540, 960, 30, "ct0_fx")
    second, _ = draw(KIND, 540, 960, 30, "ct3_fx")

    def own(graph: str) -> set[str]:
        return set(re.findall(r"\[([^\]]+)\]", graph)) - {"ct0_ta", "ct0_tb"}

    assert not own(first) & own(second)


def test_the_frame_count_does_not_depend_on_the_picture_size() -> None:
    _, frames = draw(KIND, 540, 960, 30)
    _, full_frames = draw(KIND, 1080, 1920, 30)
    assert frames == full_frames


def test_the_effect_is_exactly_its_frames_long() -> None:
    graph, frames = draw(KIND, 540, 960, 30)
    ends = {int(x) for x in re.findall(r"trim=end_frame=(\d+)", graph)}
    assert ends and ends <= {frames}, (ends, frames)


def test_the_halves_are_cut_at_the_middle_of_the_picture() -> None:
    graph, _ = draw(KIND, 540, 960, 30)
    assert "crop=270:960:0:0" in graph and "crop=270:960:270:0" in graph
    full, _ = draw(KIND, 1080, 1920, 30)
    assert "crop=540:1920:0:0" in full and "crop=540:1920:540:0" in full


def test_the_motion_blur_and_the_shadow_follow_the_width() -> None:
    def widest(width: int, height: int) -> float:
        graph, _ = draw(KIND, width, height, 30)
        return max(float(x) for x in re.findall(r"gblur=sigma=([\d.]+)", graph))

    half, full = widest(540, 960), widest(1080, 1920)
    assert full > 10  # a real blur at the spike size
    assert abs(full - 2 * half) <= 0.1 * full

    def strip(width: int, height: int) -> int:
        graph, _ = draw(KIND, width, height, 30)
        return int(re.search(r"s=(\d+)x16", graph).group(1))  # type: ignore[union-attr]

    assert strip(1080, 1920) == 2 * strip(540, 960)


def test_the_halves_open_fast_with_a_strong_ease_out() -> None:
    """Most of the way is done in the first third of the opening; the halves are gone at its end."""
    assert curtain_ease(0.0) == 0.0 and curtain_ease(1.0) == 1.0
    assert curtain_ease(-1.0) == 0.0 and curtain_ease(2.0) == 1.0
    assert curtain_ease(1 / 3) > 0.8
    steps = [curtain_ease(i / 12) for i in range(13)]
    assert steps == sorted(steps)
    # fastest at the start, then ever slower: the ease-out
    gaps = [b - a for a, b in zip(steps, steps[1:], strict=False)]
    assert gaps == sorted(gaps, reverse=True)


def test_the_effect_is_lead_in_opening_and_settle_long() -> None:
    _, frames = draw(KIND, 1080, 1920, 30)
    assert frames == 6 + 12 + 9  # 200 ms + 400 ms + 300 ms at 30 fps


# ------------------------------------------------------------------ in a planned video
def test_a_clip_of_the_planned_video_can_carry_it() -> None:
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    clips[2] = clips[2].model_copy(update={"transition_out": KIND})
    plan = build_plan(builder(), changed, assets)
    assert "concat=n=3:v=1:a=0" in plan.filter_graph
    assert "ct3_fx" in plan.filter_graph
    assert plan.expected_duration_ms == 28_000
    assert not [w for w in plan.warnings if w.startswith("transition_simplified")]
