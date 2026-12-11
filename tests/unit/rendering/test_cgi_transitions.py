"""The seven CGI transitions (rendering/cgi_transitions.py): whip, zoom_through, flash_hit, spin,
cube_flip, light_leak, lens_warp, each a builder of the custom-transition frame.

What must hold for every one of them, whatever the picture size and frame rate: the chains end in
the one label the frame hands over, every label of its own starts with that label (two of them in a
video never share one), the graph holds only numbers and fixed filter names, and pixel sizes follow
the width (the 540x960 preview is the 1080x1920 look at half size)."""

import re
from typing import get_args

import pytest
from tests.unit.rendering.test_filtergraph import build as build_plan
from tests.unit.rendering.test_filtergraph import draft_and_assets

from vian_studio.config import Settings
from vian_studio.planning.effects import SOFT_TRANSITIONS
from vian_studio.planning.formats import FORMATS, Transition
from vian_studio.rendering.cgi_transitions import CGI_TRANSITIONS
from vian_studio.rendering.filtergraph import (
    CUSTOM_TRANSITIONS,
    MIN_SOFT_OVERLAP_MS,
    XFADE_TRANSITIONS,
    FilterGraphBuilder,
    _frames,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

KINDS = ("whip", "zoom_through", "flash_hit", "spin", "cube_flip", "light_leak", "lens_warp")
SIZES = ((540, 960, 30), (1080, 1920, 30), (540, 960, 24))
FILTERS = frozenset(
    "color format trim geq scale maskedmerge overlay split hflip avgblur fps perspective tmix "
    "framestep setpts eq blend drawbox gblur lutrgb lenscorrection".split()
)
FORMAT_KINDS = {
    "fast_montage": {"whip", "flash_hit", "spin", "zoom_through"},
    "top3": {"whip", "flash_hit", "spin", "zoom_through"},
    "kitchen": {"whip", "flash_hit", "zoom_through"},
    "guest_pov": {"whip", "zoom_through", "light_leak"},
    "story": {"whip", "light_leak", "cube_flip", "lens_warp"},
    "space": {"light_leak", "cube_flip", "lens_warp"},
    "slow_closeup": {"light_leak", "lens_warp"},
}


def draw(kind: str, width: int, height: int, fps: int, prefix: str = "ct0_fx") -> tuple[str, int]:
    """The kind's graph at that size (its own overlap/lead/settle in frames) and its frame count."""
    spec = CUSTOM_TRANSITIONS[kind]
    lead, overlap, settle = (
        _frames(ms, fps) for ms in (spec.lead_ms, spec.overlap_ms, spec.settle_ms)
    )
    graph = spec.builder(
        ta="ct0_ta", tb="ct0_tb", out=prefix, lead=lead, overlap=overlap, settle=settle,
        width=width, height=height, fps=fps,
    )  # fmt: skip
    return graph, lead + overlap + settle


def filter_names(graph: str) -> set[str]:
    """The filter names of a graph: its chains split on ; and , outside quotes."""
    names: set[str] = set()
    for chain in split_outside(graph, ";"):
        chain = re.sub(r"^(\[[^\]]+\])+", "", chain)
        for part in split_outside(chain, ","):
            name = re.match(r"[a-z0-9_]+", part)
            assert name, part[:60]
            names.add(name.group(0))
    return names


def split_outside(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    depth, quoted, start = 0, False, 0
    for i, char in enumerate(text):
        if char == "'":
            quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            depth -= 1
        elif not quoted and depth == 0 and char == sep:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [part for part in parts if part]


def builder() -> FilterGraphBuilder:
    settings = Settings(_env_file=None, render_fps=30)  # type: ignore[call-arg]
    return FilterGraphBuilder(settings, TextLayouter(ApproxMeasure()))


# ------------------------------------------------------------------ the tables
def test_the_seven_kinds_are_custom_hard_transitions_with_a_fallback() -> None:
    assert set(KINDS) <= set(CGI_TRANSITIONS) <= set(CUSTOM_TRANSITIONS)
    assert set(KINDS) <= set(get_args(Transition))
    assert not set(KINDS) & set(XFADE_TRANSITIONS)
    assert not set(KINDS) & set(SOFT_TRANSITIONS)  # strong: at most two a video
    for kind in KINDS:
        spec = CUSTOM_TRANSITIONS[kind]
        assert spec.lead_ms == 300, kind
        assert 500 <= spec.overlap_ms <= 700 and 300 <= spec.settle_ms <= 400, kind
        assert MIN_SOFT_OVERLAP_MS <= spec.min_overlap_ms <= spec.overlap_ms, kind
        assert spec.min_overlap_ms >= spec.overlap_ms // 2, kind
        assert spec.fallback_xfade in set(XFADE_TRANSITIONS.values()), kind


def test_the_fallbacks_are_the_closest_ffmpeg_xfades() -> None:
    assert {kind: CUSTOM_TRANSITIONS[kind].fallback_xfade for kind in KINDS} == {
        "whip": "slideleft",
        "zoom_through": "zoomin",
        "flash_hit": "fadewhite",
        "spin": "radial",
        "cube_flip": "slideleft",
        "light_leak": "fade",
        "lens_warp": "zoomin",
    }


def test_each_format_allows_exactly_the_cgi_kinds_planned_for_it() -> None:
    assert set(FORMAT_KINDS) == set(FORMATS)
    for key, kinds in FORMAT_KINDS.items():
        assert set(FORMATS[key].transitions) & set(KINDS) == kinds, key


# ------------------------------------------------------------------ the graphs
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("width", "height", "fps"), SIZES)
def test_labels_are_the_frames_or_start_with_out_and_each_is_made_and_used_once(
    kind: str, width: int, height: int, fps: int
) -> None:
    graph, _ = draw(kind, width, height, fps)
    labels = re.findall(r"\[([^\]]+)\]", graph)
    counts = {label: labels.count(label) for label in set(labels)}
    assert counts.pop("ct0_ta") == 1 and counts.pop("ct0_tb") == 1  # each input is read once
    assert counts.pop("ct0_fx") == 1  # the one output, made once
    for label, count in counts.items():
        assert label.startswith("ct0_fx_"), label
        assert count == 2, (label, count)  # made once, used once


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("width", "height", "fps"), SIZES)
def test_the_graph_holds_numbers_and_fixed_filter_names_only(
    kind: str, width: int, height: int, fps: int
) -> None:
    graph, _ = draw(kind, width, height, fps)
    assert re.fullmatch(r"[A-Za-z0-9_\[\];:=,.'()+\-*/<> ]+", graph)
    assert not re.search(r"\d[eE][-+]?\d", graph)  # no 1e-05 style numbers
    assert "nan" not in graph.lower().replace("lanczos", "") and "inf" not in graph.lower()
    assert filter_names(graph) <= FILTERS, filter_names(graph) - FILTERS
    assert graph.endswith("[ct0_fx]")
    assert "tiếng" not in graph


@pytest.mark.parametrize("kind", KINDS)
def test_two_transitions_of_one_video_share_no_label(kind: str) -> None:
    first, _ = draw(kind, 540, 960, 30, "ct0_fx")
    second, _ = draw(kind, 540, 960, 30, "ct3_fx")

    def own(graph: str) -> set[str]:
        return set(re.findall(r"\[([^\]]+)\]", graph)) - {"ct0_ta", "ct0_tb"}

    assert not own(first) & own(second)


@pytest.mark.parametrize("kind", KINDS)
def test_nothing_is_drawn_at_the_spike_size_when_the_picture_is_half_of_it(kind: str) -> None:
    graph, frames = draw(kind, 540, 960, 30)
    assert "1080x1920" not in graph and "1080:1920" not in graph
    assert "540x960" in graph or "540:960" in graph
    full, full_frames = draw(kind, 1080, 1920, 30)
    assert frames == full_frames
    assert "1080x1920" in full or "1080:1920" in full


def test_the_whip_blur_follows_the_width() -> None:
    def widest(width: int, height: int) -> int:
        graph, _ = draw("whip", width, height, 30)
        return max(int(x) for x in re.findall(r"avgblur=sizeX=(\d+)", graph))

    half, full = widest(540, 960), widest(1080, 1920)
    assert abs(full - 2 * half) <= 2 and full > 200


def test_the_flash_shake_follows_the_width() -> None:
    half, _ = draw("flash_hit", 540, 960, 30)
    full, _ = draw("flash_hit", 1080, 1920, 30)
    assert "20.00*pow" in half and "40.00*pow" in full


@pytest.mark.parametrize("kind", KINDS)
def test_every_effect_is_exactly_its_frames_long(kind: str) -> None:
    """A frame-per-frame table (a mask, a strength, an enable window) covers the whole effect."""
    graph, frames = draw(kind, 540, 960, 30)
    ends = {int(x) for x in re.findall(r"trim=end_frame=(\d+)", graph)}
    assert ends <= {frames}, (kind, ends, frames)


@pytest.mark.parametrize("kind", (*KINDS, "split_curtain"))
def test_an_overlay_expression_looks_its_table_up_at_n_minus_one(kind: str) -> None:
    """The `n` of an overlay expression counts from 1 in the FFmpeg builds this studio runs (every
    other filter counts from 0): a position table read at a bare `n` runs one frame early."""
    graph, _ = draw(kind, 540, 960, 30)
    seen = 0
    for chain in split_outside(graph, ";"):
        for part in split_outside(chain, ","):
            if not re.search(r"(^|\])overlay=", part):
                continue
            for expression in re.findall(r"(?:x|y)='([^']*)'", part):
                seen += 1
                bare = re.sub(r"(?<![A-Za-z_0-9])n-1(?![0-9])", "", expression)
                assert not re.search(r"(?<![A-Za-z_0-9])n(?![A-Za-z_0-9])", bare), expression
    assert seen or kind != "whip"


def test_the_whip_strip_is_looked_up_at_n_minus_one_in_every_overlay() -> None:
    graph, frames = draw("whip", 540, 960, 30)
    overlays = re.findall(r"overlay=x='([^']*)'", graph)
    assert len(overlays) == 3
    for expression in overlays:
        # one lookup per frame of the effect, each on the shifted counter
        assert expression.count("lt(n-1,") == frames - 1, expression
        assert "lt(n," not in expression


def test_a_clip_of_the_planned_video_can_carry_each_kind() -> None:
    for kind in KINDS:
        draft, assets = draft_and_assets()
        changed = draft.model_copy(deep=True)
        clips = changed.timeline.tracks.video
        clips[2] = clips[2].model_copy(update={"transition_out": kind})
        plan = build_plan(builder(), changed, assets)
        assert "concat=n=3:v=1:a=0" in plan.filter_graph, kind
        assert "ct3_fx" in plan.filter_graph, kind  # the boundary into clip 3
        assert plan.expected_duration_ms == 28_000, kind
        assert not [w for w in plan.warnings if w.startswith("transition_simplified")], kind
