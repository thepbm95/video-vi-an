"""Layout `polaroid`: the clip's scene fills the frame as a softened, darkened backdrop and its
two or three panels are photo cards (white border, thicker at the bottom, soft shadow) tilted by
a fixed angle, popping in one after another. Each card is its own moving footage; the whole thing
is one ordinary full-frame yuv420p stream, so soft transitions keep working."""

import math
from typing import Any

import pytest
from tests.helpers.timelines import make_effect_draft
from tests.unit.rendering.test_collage_layouts import (
    BOUNDS,
    clip,
    panel,
)
from tests.unit.rendering.test_pip_layout import PINNED, build, pinned_drafts, video_chain

from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.collage import (
    BACKDROP_BRIGHTNESS,
    BACKDROP_SATURATION,
    BACKDROP_SHRINK,
    BACKDROP_SIGMA,
    CARD_DROP,
    POLAROID_ANGLES,
    card_bounds,
    card_entrance,
    polaroid_cards,
)
from vian_studio.rendering.filtergraph import RenderQuality, _look
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, SAFE_ZONE


def polaroid_draft(
    count: int = 3,
    *,
    look: str | None = None,
    transition: str | None = None,
    texts: list[dict[str, Any]] | None = None,
) -> TimelineDraft:
    """story: clip 2 (scene-3, 6000-11000 ms) is a polaroid of `count` cards (scene-10...)."""

    def edit(raw: dict[str, Any]) -> None:
        panels = [panel(raw, 2, f"scene-{10 + n}") for n in range(count)]
        fields: dict[str, Any] = {"layout": "polaroid", "panels": panels}
        if look is not None:
            fields["look"] = look
        if transition is not None:
            fields["transition_out"] = transition
        clip(raw, 2).update(**fields)
        raw["timeline"]["tracks"]["text"] += texts or []

    return make_effect_draft(BOUNDS, edit, video_format="story")


def radians(degrees: float) -> str:
    return f"{math.radians(degrees):.5f}"


# ------------------------------------------------------------------ geometry
def test_the_card_angles_are_fixed_per_card() -> None:
    assert POLAROID_ANGLES == (-6.0, 4.0, -3.0)
    assert [c.angle for c in polaroid_cards(3)] == [-6.0, 4.0, -3.0]
    assert [c.angle for c in polaroid_cards(2)] == [-6.0, 4.0]


@pytest.mark.parametrize("count", [2, 3])
def test_every_card_stays_inside_the_safe_zone_even_while_it_drops_in(count: int) -> None:
    for card in polaroid_cards(count):
        box = card_bounds(card)
        assert SAFE_ZONE.left <= box.x and box.x + box.w <= REF_WIDTH - SAFE_ZONE.right
        assert SAFE_ZONE.top <= box.y and box.y + box.h <= REF_HEIGHT - SAFE_ZONE.bottom
        assert box.y - CARD_DROP >= 0  # the entrance never leaves the frame


@pytest.mark.parametrize("count", [2, 3])
def test_every_card_is_mostly_visible(count: int) -> None:
    """Cards may overlap at the edges (the collage look) but never hide much of each other."""
    cards = [card_bounds(c) for c in polaroid_cards(count)]
    for upper, lower in zip(cards, cards[1:], strict=False):
        width = min(upper.x + upper.w, lower.x + lower.w) - max(upper.x, lower.x)
        height = min(upper.y + upper.h, lower.y + lower.h) - max(upper.y, lower.y)
        shared = max(0, width) * max(0, height)
        assert shared <= 0.12 * upper.w * upper.h, (shared, upper)


def test_the_entrance_is_250_ms_apart_and_shrinks_for_a_very_short_clip() -> None:
    assert card_entrance(5_000) == (250, 200)
    assert card_entrance(1_200) == (150, 150)  # a short clip: all cards in within half of it
    assert card_entrance(700)[0] * 4 <= 700


# ------------------------------------------------------------------ the graph
def test_the_backdrop_is_the_clips_scene_blurred_and_darkened_at_full_frame() -> None:
    plan = build(polaroid_draft())
    backdrop = video_chain(plan, "v2p0")
    assert backdrop.startswith("[2:v:0]fps=30,") and "crop=1080:1920" in backdrop
    small = f"scale={1080 // BACKDROP_SHRINK}:{1920 // BACKDROP_SHRINK}:flags=area"
    assert small in backdrop
    assert f"gblur=sigma={BACKDROP_SIGMA}" in backdrop
    assert f"eq=brightness={BACKDROP_BRIGHTNESS}:saturation={BACKDROP_SATURATION}" in backdrop
    assert backdrop.index("gblur") < backdrop.index("scale=1080:1920:flags=bicubic")
    assert backdrop.endswith("setsar=1,format=yuv420p[v2p0]")


def test_each_card_is_its_own_input_with_a_white_border_thicker_at_the_bottom() -> None:
    plan = build(polaroid_draft(3))
    for number, source in enumerate((7, 8, 9), 1):  # 7 clips, then the panels in order
        raw = video_chain(plan, f"v2p{number}")
        assert raw.startswith(f"[{source}:v:0]fps=30,")
        assert "crop=400:420" in raw
        assert raw.endswith(f",pad=432:500:16:16:color=white,setsar=1[v2p{number}]")  # +64 chin
    two = build(polaroid_draft(2))
    assert "crop=460:500" in video_chain(two, "v2p1")  # fewer cards, bigger ones
    assert ",pad=492:580:16:16:color=white" in video_chain(two, "v2p2")


def test_each_card_gets_a_soft_shadow_a_tilt_on_a_transparent_canvas_and_a_fade_in() -> None:
    plan = build(polaroid_draft(3))
    angles = (-6.0, 4.0, -3.0)
    starts = ("0.250", "0.500", "0.750")
    for number in (1, 2, 3):
        assert f"[v2p{number}]format=rgba,split=2[v2a{number}][v2b{number}]" in plan.filter_graph
        shadow = video_chain(plan, f"v2s{number}")
        assert "colorchannelmixer=rr=0:gg=0:bb=0:aa=0.45" in shadow
        assert ",pad=480:548:30:34:color=black@0,boxblur=" in shadow  # offset down and right
        flat = video_chain(plan, f"v2f{number}")
        assert flat.endswith(f"pad=480:548:24:24:color=black@0[v2f{number}]")
        card = video_chain(plan, f"v2k{number}")
        assert card.startswith(f"[v2s{number}][v2f{number}]overlay=format=auto,format=rgba,")
        angle = radians(angles[number - 1])
        assert f"rotate=a={angle}:ow=rotw({angle}):oh=roth({angle}):c=black@0," in card
        assert f"fade=t=in:st={starts[number - 1]}:d=0.200:alpha=1" in card


def test_the_cards_are_laid_over_the_backdrop_in_order_at_their_centres() -> None:
    plan = build(polaroid_draft(3))
    cards = polaroid_cards(3)
    previous = "v2p0"
    for number, card in enumerate(cards, 1):
        chain = next(
            c
            for c in plan.filter_graph.split(";")
            if c.startswith(f"[{previous}][v2k{number}]overlay=")
        )
        assert f"x='{card.x}-overlay_w/2'" in chain
        assert f"y='{card.y}-overlay_h/2-{CARD_DROP}*pow(" in chain
        start = (0.25, 0.5, 0.75)[number - 1]
        assert f"(t-{start:.3f})/0.200" in chain
        last = number == len(cards)
        assert chain.endswith(",format=yuv420p,setsar=1[v2]" if last else f"[v2o{number}]")
        previous = f"v2o{number}"
    assert video_chain(plan, "v2").startswith("[v2o2][v2k3]overlay=")


def test_the_polaroid_clip_is_a_full_frame_yuv420p_stream_of_the_planned_length() -> None:
    draft = polaroid_draft(3)
    plan = build(draft)
    assert video_chain(plan, "v2").endswith("format=yuv420p,setsar=1[v2]")
    assert plan.expected_duration_ms == draft.timeline.duration_ms
    assert plan.warnings == ()


def test_the_preview_cards_are_half_size() -> None:
    plan = build(polaroid_draft(3), RenderQuality.PREVIEW)
    assert "crop=200:210" in video_chain(plan, "v2p1")
    assert ",pad=216:250:8:8:color=white," in video_chain(plan, "v2p1")
    assert "crop=540:960" in video_chain(plan, "v2p0")
    assert "x='155-overlay_w/2'" in plan.filter_graph  # centre (310, 480) at half size


def test_a_look_on_a_polaroid_clip_colours_the_backdrop_only() -> None:
    draft = polaroid_draft(3, look="warm")
    plan = build(draft)
    item = draft.timeline.tracks.video[2]
    look = _look(item, item.duration_ms)
    assert look
    assert look in video_chain(plan, "v2p0")
    others = [c for c in plan.filter_graph.split(";") if not c.endswith("[v2p0]")]
    assert all(look not in c for c in others)


def test_a_polaroid_draws_no_text_and_stages_no_label_file() -> None:
    plan = build(polaroid_draft(3))
    plain = build(make_effect_draft(BOUNDS, lambda raw: None, video_format="story"))
    assert not any(f.name.startswith("label_") for f in plan.staged)
    assert plan.filter_graph.count("drawtext") == plain.filter_graph.count("drawtext")
    assert plan.staged == plain.staged


def test_a_soft_transition_after_a_polaroid_extends_it_and_its_cards_hold_their_last_frame() -> (
    None
):
    draft = polaroid_draft(3, transition="slide")
    plan = build(draft)
    assert plan.expected_duration_ms == draft.timeline.duration_ms
    assert "xfade=" in plan.filter_graph
    for number in (1, 2, 3):
        assert "tpad=stop_mode=clone:stop_duration=1" in video_chain(plan, f"v2p{number}")


@pytest.mark.parametrize("name", sorted(PINNED))
def test_layouts_that_existed_before_keep_the_exact_graph_they_had(name: str) -> None:
    from tests.unit.rendering.test_collage_layouts import fingerprint

    assert fingerprint(build(pinned_drafts()[name])) == PINNED[name]
