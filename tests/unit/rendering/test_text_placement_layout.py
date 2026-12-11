"""G2: `TextLayouter.layout(..., placement)`: the block's centre, its turn and its size come from
the placement; with none the old box is returned unchanged."""

import math
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    FilterGraphError,
    RenderAssets,
    RenderQuality,
    _text_windows,
)
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    STYLES,
    ApproxMeasure,
    TextLayouter,
    word_boxes,
)

MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
MARGIN = max(SAFE_ZONE.left, SAFE_ZONE.right)
SHORT = "Cơm ngon"


def place(x: float = 0.5, y: float = 0.5, scale: float = 1.0, rotation: float = 0.0) -> Placement:
    return Placement(x=x, y=y, scale=scale, rotation=rotation)


@pytest.mark.parametrize("style", ["hook_primary", "body", "cta"])
@pytest.mark.parametrize("position", [None, "top", "middle", "bottom"])
def test_without_a_placement_the_box_is_the_old_one(style: str, position: str | None) -> None:
    text = "Mâm cơm này khiến bạn muốn tan làm sớm"
    layout = LAYOUTER.layout(text, style, position)
    assert LAYOUTER.layout(text, style, position, None) == layout
    assert layout.rotation == 0.0
    assert layout.left == (REF_WIDTH - layout.width) // 2
    assert layout.bounds == (
        layout.left,
        layout.top,
        layout.left + layout.width,
        layout.top + layout.height,
    )
    assert layout.fits


def test_a_centred_placement_puts_the_block_around_the_given_point() -> None:
    layout = LAYOUTER.layout(SHORT, "body", placement=place(0.5, 0.5))
    assert layout.fits, layout.problems
    assert layout.font_size == STYLES["body"].font_size  # scale 1
    assert layout.anchor == "center"
    assert layout.top == REF_HEIGHT // 2 - layout.height // 2
    assert layout.left == (REF_WIDTH - layout.width) // 2


def test_an_off_centre_placement_moves_the_block_sideways() -> None:
    layout = LAYOUTER.layout(SHORT, "body", placement=place(0.4, 0.4))
    assert layout.fits, layout.problems
    assert layout.center_x == pytest.approx(0.4 * REF_WIDTH)
    assert layout.left == round(0.4 * REF_WIDTH - layout.width / 2)
    assert abs((layout.top + layout.height / 2) - 0.4 * REF_HEIGHT) <= 1


def test_a_placement_wins_over_a_position() -> None:
    plain = LAYOUTER.layout(SHORT, "body", "top", place(0.5, 0.5))
    assert plain == LAYOUTER.layout(SHORT, "body", None, place(0.5, 0.5))


def test_scale_sets_the_font_size() -> None:
    big = LAYOUTER.layout(SHORT, "body", placement=place(scale=1.5))
    assert big.fits, big.problems
    assert big.font_size == round(STYLES["body"].font_size * 1.5)
    assert big.height > LAYOUTER.layout(SHORT, "body", placement=place()).height


@pytest.mark.parametrize(
    ("style", "scale"),
    [("body", 0.5), ("body", 0.8), ("cta", 0.6), ("hook_primary", 0.5), ("hook_primary", 0.7)],
)
def test_a_scale_that_makes_the_text_smaller_than_the_floor_is_an_error(
    style: str, scale: float
) -> None:
    layout = LAYOUTER.layout(SHORT, style, placement=place(scale=scale))
    assert not layout.fits
    assert any("smaller than" in problem for problem in layout.problems), layout.problems
    assert layout.font_size == round(STYLES[style].font_size * scale)


@pytest.mark.parametrize(
    ("style", "scale", "size"),
    [("body", 0.86, 48), ("cta", 0.8, 48), ("hook_primary", 0.73, 53)],
)
def test_the_floor_is_48_px_and_52_for_the_hook(style: str, scale: float, size: int) -> None:
    layout = LAYOUTER.layout(SHORT, style, placement=place(scale=scale))
    assert layout.fits, layout.problems
    assert layout.font_size == size


def test_a_long_text_shrinks_down_to_the_floor_but_never_below_it() -> None:
    text = " ".join(["cơm nóng canh ngọt"] * 3)
    fitted = LAYOUTER.layout(text, "body", placement=place(scale=1.6))
    assert fitted.fits, fitted.problems
    assert 48 <= fitted.font_size <= round(56 * 1.6)
    hopeless = LAYOUTER.layout(" ".join(["cơm nóng canh ngọt"] * 40), "body", placement=place())
    assert not hopeless.fits
    assert hopeless.font_size >= 48


def test_the_rotation_is_carried_on_the_layout() -> None:
    layout = LAYOUTER.layout(SHORT, "body", placement=place(rotation=12.5))
    assert layout.fits, layout.problems
    assert layout.rotation == 12.5


@pytest.mark.parametrize("rotation", [-30.0, -10.0, 10.0, 30.0])
def test_the_bounds_are_the_box_after_the_turn(rotation: float) -> None:
    layout = LAYOUTER.layout(SHORT, "body", placement=place(0.5, 0.5, rotation=rotation))
    assert layout.fits, layout.problems
    radians = math.radians(abs(rotation))
    wide = layout.width * math.cos(radians) + layout.height * math.sin(radians)
    high = layout.width * math.sin(radians) + layout.height * math.cos(radians)
    left, top, right, bottom = layout.bounds
    assert right - left == pytest.approx(wide, abs=2)
    assert bottom - top == pytest.approx(high, abs=2)
    assert (left + right) / 2 == pytest.approx(layout.center_x, abs=1)
    assert (top + bottom) / 2 == pytest.approx(layout.top + layout.height / 2, abs=1)


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_a_turn_that_pushes_the_box_out_of_the_safe_zone_is_an_error(sign: float) -> None:
    # centre 260 px down: the flat block is inside the zone (top 209 >= 200) and the same block
    # turned 30 degrees is not, however small it is made.
    y = 260 / REF_HEIGHT
    flat = LAYOUTER.layout(SHORT, "body", placement=place(0.5, y))
    assert flat.fits, flat.problems
    turned = LAYOUTER.layout(SHORT, "body", placement=place(0.5, y, rotation=30 * sign))
    assert not turned.fits
    assert any("safe zone" in problem for problem in turned.problems), turned.problems


def test_a_turn_can_make_a_full_width_block_too_wide_unless_the_font_shrinks() -> None:
    text = "Cơm nóng canh ngọt cá kho tộ rau muống luộc"
    flat = LAYOUTER.layout(text, "body", placement=place())
    turned = LAYOUTER.layout(text, "body", placement=place(rotation=8))
    assert flat.fits and turned.fits
    left, _, right, _ = turned.bounds
    assert left >= MARGIN and right <= REF_WIDTH - MARGIN
    assert turned.font_size <= flat.font_size


@pytest.mark.parametrize(
    ("x", "y"), [(0.05, 0.5), (0.95, 0.5), (0.5, 0.05), (0.5, 0.95), (0.5, 0.85)]
)
def test_a_centre_in_the_ui_area_is_an_error(x: float, y: float) -> None:
    layout = LAYOUTER.layout(SHORT, "body", placement=place(x, y))
    assert not layout.fits


def test_a_placement_outside_the_allowed_range_is_an_error_not_a_crash() -> None:
    wild = Placement.model_construct(x=0.5, y=0.5, scale=1.0, rotation=45.0)
    layout = LAYOUTER.layout(SHORT, "body", placement=wild)
    assert not layout.fits
    assert any("turn" in problem for problem in layout.problems)
    huge = Placement.model_construct(x=0.5, y=0.5, scale=3.0, rotation=0.0)
    assert not LAYOUTER.layout(SHORT, "body", placement=huge).fits


def test_blank_text_is_still_an_error_with_a_placement() -> None:
    assert not LAYOUTER.layout("  ", "body", placement=place()).fits


def test_the_words_of_a_placed_block_are_centred_on_its_centre() -> None:
    layout = LAYOUTER.layout("Cơm ngon canh ngọt", "body", placement=place(0.4, 0.4))
    assert layout.fits, layout.problems
    for number, line in enumerate(layout.lines):
        boxes = [box for box in word_boxes(layout, MEASURE) if box.line == number]
        first, last = boxes[0], boxes[-1]
        line_width = MEASURE.width(line, layout.font_size)
        assert first.x == pytest.approx(layout.center_x - line_width / 2)
        assert last.x + MEASURE.width(last.text, layout.font_size) == pytest.approx(
            layout.center_x + line_width / 2
        )


@pytest.mark.parametrize("style", ["hook_primary", "body", "cta"])
def test_the_words_of_an_unplaced_block_are_where_they_always_were(style: str) -> None:
    layout = LAYOUTER.layout("Cơm ngon canh ngọt cá kho tộ", style)
    for box in word_boxes(layout, MEASURE):
        line = layout.lines[box.line]
        assert box.x == (REF_WIDTH - MEASURE.width(line, layout.font_size)) / 2 + MEASURE.width(
            line[: box.start - sum(len(prev) + 1 for prev in layout.lines[: box.line])],
            layout.font_size,
        )


def test_a_narrower_zone_applies_to_the_rotated_box_too() -> None:
    narrow = TextLayouter(MEASURE, replace(SAFE_ZONE, left=300, right=300))
    assert narrow.layout(SHORT, "body", placement=place()).fits
    assert not narrow.layout(SHORT, "body", placement=place(0.2, 0.5)).fits


# ------------------------------------------------------------ the renderer's own calls

BOUNDS = make_bounds(20)
HOOK = "Mâm cơm này khiến bạn muốn tan làm sớm"


def draft_with(hook_placement: dict[str, Any] | None, animation: str = "pop") -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        overlay = raw["timeline"]["tracks"]["text"][0]
        overlay.update(animation=animation, text=HOOK)
        if hook_placement is not None:
            overlay["placement"] = hook_placement

    return make_effect_draft(BOUNDS, edit)


def build(draft: TimelineDraft) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(
        clips={s: ClipAsset(Path("C:/data/source.mp4"), True) for s in BOUNDS},
        font=Path("C:/Windows/Fonts/arial.ttf"),
    )
    return builder.build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def test_the_renderer_lays_a_placed_overlay_out_by_its_placement() -> None:
    placement = {"x": 0.5, "y": 0.22, "scale": 0.9, "rotation": 6}
    plan = build(draft_with(placement))
    expected = LAYOUTER.layout(HOOK, "hook_primary", None, Placement.model_validate(placement))
    assert plan.layouts[0] == expected
    assert plan.layouts[0].rotation == 6
    assert plan.layouts[0] != LAYOUTER.layout(HOOK, "hook_primary")


def test_the_renderer_refuses_a_placed_overlay_outside_the_safe_zone() -> None:
    with pytest.raises(FilterGraphError, match="safe zone"):
        build(draft_with({"x": 0.5, "y": 0.97}))


def test_a_placed_hook_is_not_punched_it_is_drawn_as_pop() -> None:
    placed = build(draft_with({"x": 0.5, "y": 0.22}, animation="punch"))
    plain = build(draft_with(None, animation="punch"))
    placed_text = re.search(r"drawtext=[^;]*?textfile=overlay_00\.txt[^;]*", placed.filter_graph)
    plain_text = re.search(r"drawtext=[^;]*?textfile=overlay_00\.txt[^;]*", plain.filter_graph)
    assert placed_text is not None and plain_text is not None
    assert "0.6+0.4*clip(" in placed_text.group(0)  # pop
    assert "0.6+0.4*clip(" not in plain_text.group(0)  # punch


def test_the_boxes_other_effects_avoid_are_the_placed_ones() -> None:
    placement = {"x": 0.5, "y": 0.22, "rotation": 10}
    draft = draft_with(placement)
    (on, off, box), *_ = _text_windows(draft.timeline, LAYOUTER)
    assert box == LAYOUTER.layout(HOOK, "hook_primary", None, Placement.model_validate(placement))
    assert box.rotation == 10 and box.bounds != (
        box.left,
        box.top,
        box.left + box.width,
        box.top + box.height,
    )
