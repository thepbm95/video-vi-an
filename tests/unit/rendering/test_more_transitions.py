"""Eleven more soft transitions (FFmpeg `xfade`) on top of dissolve, fade_black, slide and zoom.

The timeline value, its xfade name, the formats that allow it and its prompt text all come from
one table, so these tests check that the table is complete and that nothing that existed before
moved. The two pinned graphs were built BEFORE the table was extended."""

import hashlib
from typing import get_args

import pytest
from tests.unit.rendering.test_filtergraph import build as build_plan
from tests.unit.rendering.test_filtergraph import draft_and_assets

from vian_studio.config import Settings
from vian_studio.planning.effects import SOFT_TRANSITIONS
from vian_studio.planning.formats import FORMATS, Transition
from vian_studio.planning.prompts import TRANSITION_TEXT
from vian_studio.rendering.filtergraph import (
    CUSTOM_TRANSITIONS,
    XFADE_TRANSITIONS,
    FilterGraphBuilder,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

NEW_TRANSITIONS: tuple[tuple[str, str], ...] = (
    ("slide_right", "slideright"),
    ("slide_up", "slideup"),
    ("slide_down", "slidedown"),
    ("wipe_left", "wipeleft"),
    ("wipe_right", "wiperight"),
    ("circle_open", "circleopen"),
    ("circle_close", "circleclose"),
    ("fade_white", "fadewhite"),
    ("blur", "hblur"),
    ("radial", "radial"),
    ("pixelize", "pixelize"),
)

# The transitions each format allowed BEFORE this change (read from formats.py then). Every
# format must keep all of them; the new values are added on top.
OLD_FORMAT_TRANSITIONS: dict[str, frozenset[str]] = {
    "story": frozenset({"cut", "match_cut", "dissolve", "slide"}),
    "top3": frozenset({"cut", "match_cut", "slide", "zoom"}),
    "slow_closeup": frozenset({"cut", "dissolve", "fade_black"}),
    "kitchen": frozenset({"cut", "match_cut", "slide"}),
    "guest_pov": frozenset({"cut", "match_cut", "dissolve", "slide"}),
    "space": frozenset({"cut", "match_cut", "dissolve", "fade_black"}),
    "fast_montage": frozenset({"cut", "match_cut", "zoom"}),
}

# sha256 of the filter graph of two existing 7-clip timelines, pinned BEFORE the change:
# the all-cut timeline (no xfade at all) and the same timeline with one dissolve.
CUT_ONLY_SHA256 = "755467f6ba41b2e8ecae05f28d09fa007dabba9ae475c4de744ba520ebff7428"
DISSOLVE_SHA256 = "a9ad128641e07a655af18d7f77a7b5fa15f77fd076ac998121933deb1bbd3cc6"


@pytest.fixture
def builder() -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_long_dissolve_ms=300),
        TextLayouter(ApproxMeasure()),
    )


def digest(graph: str) -> str:
    return hashlib.sha256(graph.encode("utf-8")).hexdigest()


@pytest.mark.parametrize(("transition", "xfade"), NEW_TRANSITIONS)
def test_each_new_transition_is_an_ffmpeg_xfade(
    builder: FilterGraphBuilder, transition: str, xfade: str
) -> None:
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    clips[2] = clips[2].model_copy(update={"transition_out": transition})
    plan = build_plan(builder, changed, assets)
    assert f"xfade=transition={xfade}:" in plan.filter_graph
    assert plan.expected_duration_ms == 28_000


def test_the_xfade_and_custom_tables_hold_every_soft_transition() -> None:
    hard = {"cut", "match_cut"}
    assert set(XFADE_TRANSITIONS) | set(CUSTOM_TRANSITIONS) == set(get_args(Transition)) - hard
    assert not set(XFADE_TRANSITIONS) & set(CUSTOM_TRANSITIONS)
    assert {name for name, _ in NEW_TRANSITIONS} <= set(XFADE_TRANSITIONS)


def test_the_xfade_table_maps_the_new_values_to_their_ffmpeg_names() -> None:
    assert {name: XFADE_TRANSITIONS[name] for name, _ in NEW_TRANSITIONS} == dict(NEW_TRANSITIONS)


def test_every_format_allows_only_known_transitions_and_keeps_its_old_ones() -> None:
    known = set(get_args(Transition))
    assert {name for name, _ in NEW_TRANSITIONS} <= known
    assert set(OLD_FORMAT_TRANSITIONS) == set(FORMATS)
    for key, old in OLD_FORMAT_TRANSITIONS.items():
        allowed = set(FORMATS[key].transitions)
        assert allowed <= known, key
        assert old <= allowed, key


def test_the_prompt_describes_every_transition() -> None:
    assert set(TRANSITION_TEXT) == set(get_args(Transition))
    assert {name for name, _ in NEW_TRANSITIONS} <= set(TRANSITION_TEXT)


CGI_TRANSITION_NAMES = (
    "whip",
    "zoom_through",
    "flash_hit",
    "spin",
    "cube_flip",
    "light_leak",
    "lens_warp",
)


def test_the_cgi_transitions_are_strong_custom_ones_described_in_a_few_words() -> None:
    assert set(CGI_TRANSITION_NAMES) <= set(CUSTOM_TRANSITIONS)
    assert not set(CGI_TRANSITION_NAMES) & (set(XFADE_TRANSITIONS) | set(SOFT_TRANSITIONS))
    assert list(get_args(Transition))[-8:-1] == list(CGI_TRANSITION_NAMES)  # added at the end
    for name in CGI_TRANSITION_NAMES:
        text = TRANSITION_TEXT[name]
        assert text.startswith(f"{name} (") and text.endswith(")")
        assert len(text.split()) <= 20, text  # timeline-v18: the whole line
        assert "tiếng" not in text


def test_the_graphs_of_the_existing_timelines_did_not_change(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    cut_only = build_plan(builder, draft, assets)
    assert "xfade" not in cut_only.filter_graph
    assert digest(cut_only.filter_graph) == CUT_ONLY_SHA256

    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    clips[2] = clips[2].model_copy(update={"transition_out": "dissolve"})
    dissolve = build_plan(builder, changed, assets)
    assert "xfade=transition=fade:" in dissolve.filter_graph
    assert digest(dissolve.filter_graph) == DISSOLVE_SHA256
