"""Effects and the checklist placed by hand must lie WHOLE in the safe zone (phase B, task G3):
the centre plus or minus half the size the renderer gives the layer, after the placement's scale
and rotation, not only the centre."""

import math
from typing import Any

import pytest
from tests.helpers.planning import dish_claims
from tests.helpers.timelines import make_effect_draft
from tests.unit.planning.test_house_rules import FIRST_MOVES, SCENES, readable, tune

from vian_studio.planning.overlay_edit import (
    OverlayState,
    box_fits_somewhere,
    box_in_safe_zone,
    check_effect_boxes,
    checklist_size,
    effect_size,
    placed_extent,
    safe_rect,
)
from vian_studio.planning.schemas import Placement, Timeline
from vian_studio.planning.timeline_edit import EditProblem
from vian_studio.rendering.overlays import STEAM_H, STEAM_W, fit_checklist, fit_glass_text
from vian_studio.rendering.sticker import STICKER_SIZE
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, ApproxMeasure

MEASURE = ApproxMeasure()
NAMED = dish_claims(
    [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
)
LEFT, TOP, RIGHT, BOTTOM = safe_rect()


def story() -> Timeline:
    """Seven single clips; clips 1, 3 and 5 have a verified dish name."""
    return make_effect_draft(
        SCENES, readable(tune(FIRST_MOVES)), video_format="story", claims=list(NAMED)
    ).timeline


def at(x_px: float, y_px: float, scale: float = 1.0, rotation: float = 0.0) -> Placement:
    return Placement(x=x_px / REF_WIDTH, y=y_px / REF_HEIGHT, scale=scale, rotation=rotation)


def moved(timeline: Timeline, index: int, slot: str, placement: Placement) -> OverlayState:
    clip = timeline.tracks.video[index]
    clip.placements = {slot: placement}  # type: ignore[dict-item]
    return OverlayState({}, moved_effects=[(index, slot)])


# ---- geometry -------------------------------------------------------------------------------


def test_the_extent_is_half_the_scaled_and_turned_box() -> None:
    assert placed_extent(240, 100, at(0, 0)) == (120, 50)
    assert placed_extent(240, 100, at(0, 0, scale=2)) == (240, 100)
    half_w, half_h = placed_extent(240, 240, at(0, 0, rotation=30))
    assert half_w == half_h == pytest.approx(120 * (math.cos(math.pi / 6) + 0.5))
    # a turn of -30 degrees gives the same bounds as +30
    assert placed_extent(300, 100, at(0, 0, rotation=-30)) == placed_extent(
        300, 100, at(0, 0, rotation=30)
    )


@pytest.mark.parametrize(
    ("centre", "inside"),
    [
        ((LEFT + 120, 960), True),  # the picture touches the left edge exactly
        ((LEFT + 119, 960), False),  # one px over
        ((RIGHT - 120, 960), True),
        ((RIGHT - 119, 960), False),
        ((540, TOP + 120), True),
        ((540, TOP + 119), False),
        ((540, BOTTOM - 120), True),
        ((540, BOTTOM - 119), False),
    ],
)
def test_a_square_touching_the_edge_is_inside_and_one_pixel_further_is_not(
    centre: tuple[int, int], inside: bool
) -> None:
    assert box_in_safe_zone(240, 240, at(*centre)) is inside


def test_the_scale_and_the_turn_grow_the_box() -> None:
    near_left = at(LEFT + 130, 960)
    assert box_in_safe_zone(240, 240, near_left)
    assert not box_in_safe_zone(240, 240, at(LEFT + 130, 960, scale=1.2))  # half is 144 > 130
    turned = at(LEFT + 130, 960, rotation=30)  # half is 163.8
    assert not box_in_safe_zone(240, 240, turned)
    assert box_in_safe_zone(240, 240, at(LEFT + 164, 960, rotation=30))


def test_a_box_bigger_than_the_zone_fits_nowhere() -> None:
    assert box_fits_somewhere(240, 240, at(540, 960))
    assert not box_fits_somewhere(RIGHT - LEFT + 2, 100, at(540, 960))
    assert not box_fits_somewhere(500, 500, at(540, 960, scale=2))
    assert box_fits_somewhere(800, 400, at(540, 960))
    assert not box_fits_somewhere(800, 400, at(540, 960, rotation=30))  # the turn widens it


# ---- the renderer's size of each layer --------------------------------------------------------


def test_the_size_of_each_layer_is_the_renderers_own() -> None:
    timeline = story()
    named, unnamed = timeline.tracks.video[1], timeline.tracks.video[2]
    assert effect_size("sticker", unnamed, None, MEASURE) == (STICKER_SIZE, STICKER_SIZE)
    assert effect_size("steam", unnamed, None, MEASURE) == (STEAM_W, STEAM_H)
    fit = fit_glass_text("Cá kho tộ", MEASURE)
    assert fit is not None
    assert effect_size("glass_tag", named, "Cá kho tộ", MEASURE) == (fit[2], fit[3])
    named.numeral = 2
    ink = effect_size("numeral", named, "Cá kho tộ", MEASURE)
    assert ink is not None and 0 < ink[0] < REF_WIDTH and 0 < ink[1] < REF_HEIGHT


def test_a_layer_the_renderer_leaves_out_has_no_size() -> None:
    timeline = story()
    clip = timeline.tracks.video[2]
    assert effect_size("glass_tag", clip, None, MEASURE) is None  # no verified dish name
    assert effect_size("numeral", clip, None, MEASURE) is None  # no numeral
    clip.numeral = 12
    assert effect_size("numeral", clip, None, MEASURE) is None  # a digit outside 1-9
    clip.numeral = 3
    clip.layout = "split2"
    assert effect_size("numeral", clip, None, MEASURE) is None  # not a single clip
    assert effect_size("glass_tag", clip, "Cá kho tộ", MEASURE) is None
    assert effect_size("sticker", clip, None, MEASURE) == (STICKER_SIZE, STICKER_SIZE)


def test_the_checklist_block_is_the_renderers_fit_of_the_ticked_names() -> None:
    timeline = story()
    assert checklist_size(timeline, MEASURE) is None  # no ticked clip
    for tick, index in enumerate((1, 3, 5), start=1):
        timeline.tracks.video[index].tick = tick
    fit = fit_checklist(["Cá kho tộ", "Thịt kho tàu", "Canh chua"], MEASURE)
    assert fit is not None
    assert checklist_size(timeline, MEASURE) == (fit[1], fit[2])
    timeline.tracks.video[2].tick = 4  # a ticked clip with no verified name: nothing is drawn
    assert checklist_size(timeline, MEASURE) is None


# ---- check_effect_boxes -----------------------------------------------------------------------


def refused(timeline: Timeline, state: OverlayState) -> EditProblem:
    with pytest.raises(EditProblem) as caught:
        check_effect_boxes(state, timeline, MEASURE)
    assert caught.value.status == 422 and caught.value.code == "placement_safe_zone"
    return caught.value


def test_a_sticker_whose_centre_is_inside_but_whose_picture_spills_out_is_refused() -> None:
    timeline = story()
    state = moved(timeline, 2, "sticker", at(LEFT + 60, 960))  # centre inside, half picture out
    problem = refused(timeline, state)
    assert "hình dán của cảnh 3" in problem.message.lower()
    assert "vùng an toàn" in problem.message
    state = moved(timeline, 2, "sticker", at(LEFT + 120, 960))
    check_effect_boxes(state, timeline, MEASURE)  # touching the edge is inside


def test_the_scale_and_rotation_of_a_sticker_count() -> None:
    timeline = story()
    refused(timeline, moved(timeline, 0, "sticker", at(LEFT + 130, 960, scale=1.2)))
    refused(timeline, moved(timeline, 0, "sticker", at(LEFT + 130, 960, rotation=30)))
    check_effect_boxes(
        moved(timeline, 0, "sticker", at(LEFT + 164, 960, rotation=30)), timeline, MEASURE
    )


def test_the_steam_region_is_the_whole_box() -> None:
    timeline = story()
    refused(timeline, moved(timeline, 1, "steam", at(540, TOP + STEAM_H // 2 - 1)))
    check_effect_boxes(moved(timeline, 1, "steam", at(540, TOP + STEAM_H // 2)), timeline, MEASURE)
    refused(timeline, moved(timeline, 1, "steam", at(RIGHT - STEAM_W // 2 + 1, 960)))


def test_a_glass_tag_is_tested_by_the_box_of_its_dish_name() -> None:
    timeline = story()
    fit = fit_glass_text("Cá kho tộ", MEASURE)
    assert fit is not None
    half = fit[2] // 2
    refused(timeline, moved(timeline, 1, "glass_tag", at(LEFT + half - 1, 960)))
    check_effect_boxes(moved(timeline, 1, "glass_tag", at(LEFT + half, 960)), timeline, MEASURE)
    # a clip with no verified name draws no tag: only its centre was tested
    check_effect_boxes(moved(timeline, 2, "glass_tag", at(LEFT + 1, 960)), timeline, MEASURE)


def test_a_numeral_is_tested_by_its_digit() -> None:
    timeline = story()
    timeline.tracks.video[1].numeral = 1
    ink = effect_size("numeral", timeline.tracks.video[1], None, MEASURE)
    assert ink is not None
    half_w = ink[0] / 2
    refused(timeline, moved(timeline, 1, "numeral", at(LEFT + half_w - 1, 960)))
    check_effect_boxes(moved(timeline, 1, "numeral", at(LEFT + half_w + 1, 960)), timeline, MEASURE)
    refused(timeline, moved(timeline, 1, "numeral", at(540, 960, scale=2)))  # taller than the zone


def test_an_effect_bigger_than_the_zone_says_it_is_too_big() -> None:
    timeline = story()
    problem = refused(timeline, moved(timeline, 1, "steam", at(540, 960, scale=2.0)))
    assert "quá lớn" in problem.message


def test_the_checklist_block_is_tested_by_its_size() -> None:
    timeline = story()
    for tick, index in enumerate((1, 3, 5), start=1):
        timeline.tracks.video[index].tick = tick
    size = checklist_size(timeline, MEASURE)
    assert size is not None
    half_w = size[0] / 2
    state = OverlayState({}, moved_checklist=True)
    timeline.checklist_at = at(LEFT + half_w - 1, 400)
    assert "danh sách tích món" in refused(timeline, state).message.lower()
    timeline.checklist_at = at(LEFT + half_w, 400)
    check_effect_boxes(state, timeline, MEASURE)
    # no checklist drawn (fewer than three ticked dishes): only the centre was tested
    timeline.tracks.video[5].tick = None
    timeline.checklist_at = at(LEFT + 1, 400)
    check_effect_boxes(state, timeline, MEASURE)


def test_an_effect_the_request_did_not_move_is_left_alone() -> None:
    timeline = story()
    timeline.tracks.video[2].placements = {"sticker": at(LEFT + 1, 960)}  # stored earlier
    check_effect_boxes(OverlayState({}), timeline, MEASURE)


def test_the_messages_pass_the_forbidden_words_filter() -> None:
    import re

    banned = [r"\bplacement\b", r"\bjson\b", r"\bclaims?\b", r"\btimelines?\b"]
    timeline = story()
    texts: list[Any] = [
        refused(timeline, moved(timeline, 2, "sticker", at(LEFT + 60, 960))).message,
        refused(timeline, moved(timeline, 1, "steam", at(540, 960, scale=2.0))).message,
    ]
    for text in texts:
        for pattern in banned:
            assert not re.search(pattern, text, re.IGNORECASE)
