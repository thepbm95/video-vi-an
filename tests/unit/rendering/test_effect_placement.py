"""G5: effects a person placed (`VideoClip.placements`): the sticker and the big numeral are drawn
at the placement's centre (moved into the safe zone), at its scale and turned by its rotation. A
clip without a placement, or with one for another effect, keeps the graph it always had (the SHA
pins in the other render tests)."""

import math
import re
from typing import Any

import pytest
from tests.helpers.drawexpr import argument, evaluate
from tests.unit.rendering.test_numeral_layer import (
    BOX_H,
    BOX_W,
    LAYOUTER,
    numeral_chain,
    numeral_drawtext,
)
from tests.unit.rendering.test_numeral_layer import build as build_numeral
from tests.unit.rendering.test_numeral_layer import draft_with as numeral_draft
from tests.unit.rendering.test_sticker_render import (
    STICKER_SIZE,
    angle_of,
    build,
    centre_of,
    draft_with,
    overlay_chain,
    scale_of,
    sticker_chain,
)

from vian_studio.rendering.effect_place import clamp_centre, safe_bounds, turned_extent
from vian_studio.rendering.filtergraph import (
    NUMERAL_FROM,
    RenderQuality,
    numeral_font_size,
    numeral_rect,
)
from vian_studio.rendering.sticker import STICKER_TILT_FROM, rotated_canvas, sticker_extent
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH


def spot(x: float, y: float, scale: float = 1.0, rotation: float = 0.0) -> dict[str, Any]:
    return {"x": x, "y": y, "scale": scale, "rotation": rotation}


# ---------------------------------------------------------------- the shared maths
def test_the_centre_moves_into_the_safe_zone_and_the_size_never_changes() -> None:
    left, top, right, bottom = safe_bounds()
    assert (left, top, right, bottom) == (120, 200, 960, 1440)
    assert clamp_centre(540, 960, 100, 100) == (540, 960)  # inside: where it was
    assert clamp_centre(0, 0, 100, 100) == (170, 250)  # the box's edge on the zone's edge
    assert clamp_centre(1080, 1920, 100, 100) == (910, 1390)
    assert clamp_centre(300, 960, 2000, 3000) == (540, 820)  # bigger than the zone: its middle


def test_a_turned_box_has_the_known_upright_extent() -> None:
    assert turned_extent(100, 40, 0) == (100, 40)
    width, height = turned_extent(100, 40, -30)
    assert width == pytest.approx(100 * math.cos(math.pi / 6) + 40 * 0.5)
    assert height == pytest.approx(100 * 0.5 + 40 * math.cos(math.pi / 6))


# ---------------------------------------------------------------- sticker
STICKER_AT = {"sticker": spot(0.3, 0.4)}


@pytest.mark.parametrize(
    ("quality", "factor"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_a_placed_sticker_is_centred_where_the_placement_says(
    quality: RenderQuality, factor: float
) -> None:
    plan = build(draft_with(placements=STICKER_AT), quality)
    x, y = centre_of(plan)
    assert (x, y) == (round(0.3 * REF_WIDTH * factor), round(0.4 * REF_HEIGHT * factor))


def test_a_placed_sticker_goes_into_the_safe_zone_by_its_own_extent() -> None:
    plan = build(draft_with(placements={"sticker": spot(0.99, 0.99, 1.5)}))
    side = sticker_extent(0, 1.5)
    left, top, right, bottom = safe_bounds()
    assert centre_of(plan) == (round(right - side / 2), round(bottom - side / 2))
    corner = build(draft_with(placements={"sticker": spot(0.0, 0.0, 1.5)}))
    assert centre_of(corner) == (round(left + side / 2), round(top + side / 2))


def test_a_placed_sticker_is_not_sent_to_a_corner_nor_skipped() -> None:
    """Text at the top and the bottom leaves no free corner (the sticker would be skipped); a
    placed one is where the person put it, with no warning."""
    blocked = draft_with(texts=[(1, 12_000, 15_000)], top_text=(12_000, 15_000))
    assert [w for w in build(blocked).warnings if w.startswith("sticker_skipped")]
    drawn = build(
        draft_with(placements=STICKER_AT, texts=[(1, 12_000, 15_000)], top_text=(12_000, 15_000))
    )
    assert not [w for w in drawn.warnings if w.startswith("sticker_skipped")]
    assert centre_of(drawn) == (324, 768)


def test_a_placed_sticker_is_scaled_and_keeps_its_pop() -> None:
    plan = build(draft_with(placements={"sticker": spot(0.5, 0.5, 1.5)}))
    canvas = rotated_canvas(max(0, STICKER_TILT_FROM))
    base = STICKER_SIZE * 1.5 * canvas / 512
    width = scale_of(plan)

    def even(value: float) -> float:
        return max(2, math.trunc(value / 2) * 2)

    assert evaluate(width, t=0) == even(base * 0.5)
    assert evaluate(width, t=1.0) == even(base)
    assert evaluate(width, t=1.8) == even(base * 0.85)


@pytest.mark.parametrize("turn", [-12.0, 0.0, 20.0, 30.0])
def test_a_placed_sticker_rests_at_the_placements_rotation_and_arrives_14_degrees_round(
    turn: float,
) -> None:
    plan = build(draft_with(placements={"sticker": spot(0.5, 0.5, 1.0, turn)}))
    angle = angle_of(plan)
    assert math.degrees(evaluate(angle, t=1.5)) == pytest.approx(turn, abs=1e-4)
    assert math.degrees(evaluate(angle, t=0)) == pytest.approx(turn + 14, abs=1e-4)
    canvas = rotated_canvas(max(abs(turn), abs(turn + STICKER_TILT_FROM)))
    assert f"ow={canvas}:oh={canvas}:c=black@0" in sticker_chain(plan)


def test_a_placement_for_another_effect_leaves_the_sticker_where_it_was() -> None:
    plain = build(draft_with())
    other = build(draft_with(placements={"steam": spot(0.5, 0.5)}))
    assert other.filter_graph == plain.filter_graph
    assert overlay_chain(other) == overlay_chain(plain)


# ---------------------------------------------------------------- numeral
def overlay_of(plan: Any) -> str:
    return next(c for c in plan.filter_graph.split(";") if re.search(r"\[num\d+\]overlay=", c))


def test_a_placed_numeral_is_a_frame_size_canvas_centred_on_the_digit() -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.3, 0.3, 0.5)}))
    chain = numeral_chain(plan)
    assert f"s={REF_WIDTH}x{REF_HEIGHT}:" in chain
    centre_x, centre_y = 0.3 * REF_WIDTH, 0.3 * REF_HEIGHT  # half size: it fits there
    assert f"overlay=x={round(centre_x - REF_WIDTH / 2)}:y={round(centre_y - REF_HEIGHT / 2)}:" in (
        overlay_of(plan)
    )


def test_a_placed_numeral_at_the_middle_of_the_frame_overlays_at_the_corner() -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.5, 0.5, 0.5)}))
    assert "overlay=x=0:y=0:" in overlay_of(plan)


def test_a_placed_numeral_is_scaled() -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.5, 0.5, 0.5)}))
    size = numeral_font_size(LAYOUTER.measure, 2)
    fontsize = argument("fontsize", numeral_drawtext(plan))
    assert evaluate(fontsize, t=0.88) == round(size * 0.5)
    assert evaluate(fontsize, t=0.0) == round(size * 0.5 * NUMERAL_FROM)


def test_a_placed_numeral_at_scale_one_is_as_big_as_the_old_one() -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.5, 0.5)}))
    size = numeral_font_size(LAYOUTER.measure, 2)
    assert evaluate(argument("fontsize", numeral_drawtext(plan)), t=0.88) == size


def test_a_numeral_too_big_for_the_safe_zone_at_its_peak_is_made_smaller() -> None:
    big = build_numeral(numeral_draft(placements={"numeral": spot(0.5, 0.5, 2.0)}))
    size = numeral_font_size(LAYOUTER.measure, 2)
    shown = evaluate(argument("fontsize", numeral_drawtext(big)), t=0.88)
    assert size <= shown < 2 * size
    peak = numeral_rect(LAYOUTER.measure, numeral_clip(big_draft(2.0)))
    assert peak.w * NUMERAL_FROM <= BOX_W + 1 and peak.h * NUMERAL_FROM <= BOX_H + 1


def big_draft(scale: float) -> Any:
    return numeral_draft(placements={"numeral": spot(0.5, 0.5, scale)})


def numeral_clip(draft: Any) -> Any:
    return draft.timeline.tracks.video[1]


def test_a_placed_numeral_is_moved_into_the_safe_zone() -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.02, 0.02, 0.5)}))
    clip = numeral_clip(numeral_draft(placements={"numeral": spot(0.02, 0.02, 0.5)}))
    rect = numeral_rect(LAYOUTER.measure, clip)
    left, top, _, _ = safe_bounds()
    assert rect.x >= left - 1 and rect.y >= top - 1  # the digit at rest is inside the zone
    centre_x = rect.x + rect.w / 2
    assert f"overlay=x={round(centre_x - REF_WIDTH / 2)}:" in overlay_of(plan)


@pytest.mark.parametrize("turn", [-20.0, 30.0])
def test_a_turned_numeral_is_rotated_about_its_canvas_centre(turn: float) -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.5, 0.5, 0.5, turn)}))
    chain = next(c for c in plan.filter_graph.split(";") if c.endswith("[num1]"))
    assert f",rotate=a={math.radians(turn):.6f}:ow=iw:oh=ih:c=black@0,format=rgba[num1]" in chain
    assert chain.index("concat=n=3") < chain.index("rotate=") < chain.index("[num1]")


def test_an_unturned_placed_numeral_has_no_rotate() -> None:
    plan = build_numeral(numeral_draft(placements={"numeral": spot(0.5, 0.5, 0.5)}))
    assert "rotate=" not in plan.filter_graph


def test_a_placed_numeral_is_what_the_others_keep_clear_of() -> None:
    """The sticker of the same clip waits for the numeral by time, and the rect it keeps clear of
    is the placed digit's, not the one in the middle of the safe zone."""
    clip = numeral_clip(numeral_draft(placements={"numeral": spot(0.3, 0.3, 0.5)}))
    rect = numeral_rect(LAYOUTER.measure, clip)
    middle = numeral_rect(LAYOUTER.measure, numeral_clip(numeral_draft()))
    assert (rect.x, rect.y) != (middle.x, middle.y)
    assert rect.w < middle.w  # half size
    assert math.isclose(rect.x + rect.w / 2, 0.3 * REF_WIDTH, abs_tol=2)
    assert math.isclose(rect.y + rect.h / 2, 0.3 * REF_HEIGHT, abs_tol=2)
