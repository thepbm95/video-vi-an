"""G5 (2/2): the steam, the glass tag and the checklist a person placed (`VideoClip.placements`,
`Timeline.checklist_at`): drawn at the placement's centre (moved into the safe zone), at its scale
(a tag and a list never under 48 px), the steam also turned; a tag and a list cannot be turned and
say so (`effect_rotation_ignored`). A placed effect is not moved to a free place: where a person
put it is where it goes. Nothing placed = the graph it always had."""

import io
import math
import re
from typing import Any

import pytest
from PIL import Image
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.unit.rendering import test_checklist_render as checklist_tests
from tests.unit.rendering import test_glass_tag_render as glass_tests
from tests.unit.rendering import test_steam_render as steam_tests

from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.effect_place import safe_bounds
from vian_studio.rendering.overlays import (
    CHECK_FONT_SIZES,
    GLASS_SIZES,
    STEAM_H,
    STEAM_W,
    fit_glass_text,
    placed_steam_rect,
    steam_work_size,
)
from vian_studio.rendering.subtitles import MIN_READABLE_SIZE, REF_HEIGHT, REF_WIDTH, SAFE_ZONE

BOUNDS = make_bounds(20)


def spot(x: float, y: float, scale: float = 1.0, rotation: float = 0.0) -> dict[str, Any]:
    return {"x": x, "y": y, "scale": scale, "rotation": rotation}


# ---------------------------------------------------------------- steam
def steam_overlay(plan: Any) -> tuple[int, int]:
    found = re.search(r"\[stm3\]overlay=x=(-?\d+):y=(-?\d+):", plan.filter_graph)
    assert found, plan.filter_graph
    return int(found.group(1)), int(found.group(2))


def test_a_placed_steam_region_is_centred_on_the_placement_inside_the_safe_zone() -> None:
    rect = placed_steam_rect(540, 768, 1.0)
    assert (rect.x, rect.y, rect.w, rect.h) == (540 - STEAM_W // 2, 768 - STEAM_H // 2, 520, 480)
    left, top, right, bottom = safe_bounds()
    corner = placed_steam_rect(0, 0, 1.0)
    assert (corner.x, corner.y) == (left, top)
    low = placed_steam_rect(REF_WIDTH, REF_HEIGHT, 1.0)
    assert (low.x + low.w, low.y + low.h) == (right, bottom)
    big = placed_steam_rect(100, 100, 2.0)  # bigger than the zone: its middle
    assert (big.w, big.h) == (1040, 960)


@pytest.mark.parametrize("quality_scale", [1.0, 0.5])
def test_a_placed_steam_is_overlaid_on_its_region(quality_scale: float) -> None:
    from vian_studio.rendering.filtergraph import RenderQuality

    quality = RenderQuality.REVIEW if quality_scale == 1.0 else RenderQuality.PREVIEW
    plan = steam_tests.build(steam_tests.draft_with(placements={"steam": spot(0.5, 0.4)}), quality)
    x, y = steam_overlay(plan)
    assert (x, y) == (round(280 * quality_scale) // 2 * 2, round(528 * quality_scale) // 2 * 2)


def test_a_placed_steam_is_enlarged_to_its_scale_with_the_same_wisps() -> None:
    plain = steam_tests.build(steam_tests.draft_with())
    big = steam_tests.build(steam_tests.draft_with(placements={"steam": spot(0.5, 0.45, 1.5)}))
    ws, hs = steam_work_size(1.0)
    usual = f"scale={ws * 3}:{hs * 3}:flags=bicubic"
    bigger = (
        f"scale={math.ceil(ws * 3 * 1.5 / 2) * 2}:{math.ceil(hs * 3 * 1.5 / 2) * 2}:flags=bicubic"
    )
    assert usual in plain.filter_graph and usual not in big.filter_graph
    assert bigger in big.filter_graph
    assert "rotate=" not in big.filter_graph


def test_a_turned_steam_is_rotated_on_a_canvas_that_holds_it() -> None:
    plan = steam_tests.build(steam_tests.draft_with(placements={"steam": spot(0.5, 0.4, 1, -20)}))
    layer = next(c for c in plan.filter_graph.split(";") if c.endswith("[stm3]"))
    ws, hs = steam_work_size(1.0)
    rw, rh = ws * 3, hs * 3
    radians = math.radians(20)
    ow = math.ceil((rw * math.cos(radians) + rh * math.sin(radians)) / 2) * 2
    oh = math.ceil((rw * math.sin(radians) + rh * math.cos(radians)) / 2) * 2
    assert f"format=rgba,rotate=a=-0.349066:ow={ow}:oh={oh}:c=black@0,setpts=PTS+" in layer
    x, y = steam_overlay(plan)  # the turned canvas is centred where the region would be
    assert (x, y) == (round(540 - ow / 2) // 2 * 2, round(768 - oh / 2) // 2 * 2)


def test_a_placement_for_another_effect_leaves_the_steam_where_it_was() -> None:
    plain = steam_tests.build(steam_tests.draft_with())
    other = steam_tests.build(steam_tests.draft_with(placements={"sticker": spot(0.2, 0.2)}))
    assert other.filter_graph == plain.filter_graph


# ---------------------------------------------------------------- glass tag
def glass_centre(plan: Any) -> tuple[float, float]:
    x, y, w, h = glass_tests.panel_box(plan)
    return x + w / 2, y + h / 2


def glass_fontsize(plan: Any) -> int:
    found = re.search(r"glass_03\.txt:expansion=none:fontsize=(\d+)", plan.filter_graph)
    assert found, plan.filter_graph
    return int(found.group(1))


def test_the_glass_sizes_are_those_times_the_scale_and_never_under_48() -> None:
    measure = glass_tests.MEASURE
    one = fit_glass_text(glass_tests.NAME, measure)
    small = fit_glass_text(glass_tests.NAME, measure, 0.5)
    big = fit_glass_text(glass_tests.NAME, measure, 1.5)
    assert one is not None and small is not None and big is not None
    assert (one[1], small[1], big[1]) == (GLASS_SIZES[0], MIN_READABLE_SIZE, 72)
    assert small[2] < one[2] < big[2]
    assert fit_glass_text(glass_tests.NAME, measure, 1.0) == one


def test_a_placed_tag_is_centred_on_the_placement() -> None:
    plan = glass_tests.build(glass_tests.draft_with(placements={"glass_tag": spot(0.5, 0.35)}))
    cx, cy = glass_centre(plan)
    assert cx == pytest.approx(540, abs=3) and cy == pytest.approx(0.35 * REF_HEIGHT, abs=3)
    assert glass_fontsize(plan) == 60
    left = glass_tests.build(glass_tests.draft_with(placements={"glass_tag": spot(0.4, 0.6, 0.5)}))
    assert glass_centre(left)[0] == pytest.approx(0.4 * REF_WIDTH, abs=3)  # a small tag: fits there


def test_a_placed_tag_is_scaled() -> None:
    big = glass_tests.build(glass_tests.draft_with(placements={"glass_tag": spot(0.5, 0.5, 1.5)}))
    small = glass_tests.build(glass_tests.draft_with(placements={"glass_tag": spot(0.5, 0.5, 0.5)}))
    plain = glass_tests.build(glass_tests.draft_with())
    assert glass_fontsize(big) == 72 and glass_fontsize(small) == 48
    assert glass_tests.panel_box(small)[2] < glass_tests.panel_box(plain)[2]
    assert glass_tests.panel_box(plain)[2] < glass_tests.panel_box(big)[2]


def test_a_placed_tag_is_moved_into_the_safe_zone_never_resized() -> None:
    plan = glass_tests.build(glass_tests.draft_with(placements={"glass_tag": spot(1.0, 1.0)}))
    x, y, w, h = glass_tests.panel_box(plan)
    left, top, right, bottom = safe_bounds()
    assert x + w <= right + 1 and y + h <= bottom + 1 and x >= left - 1 and y >= top - 1
    assert glass_fontsize(plan) == 60


def test_a_placed_tag_stays_where_it_was_put_even_over_text() -> None:
    """The tag would leave a place the top text is in; a placed one does not search."""
    covered = glass_tests.draft_with(
        top_text=(11_000, 16_000), placements={"glass_tag": spot(0.5, 0.25)}
    )
    plan = glass_tests.build(covered)
    cx, cy = glass_centre(plan)
    assert (round(cx), round(cy)) == pytest.approx((540, 480), abs=3)
    assert not [w for w in plan.warnings if w.startswith("glass_tag_skipped")]


def test_a_turned_tag_is_drawn_upright_and_says_so() -> None:
    plan = glass_tests.build(
        glass_tests.draft_with(placements={"glass_tag": spot(0.5, 0.5, 1, 15)})
    )
    assert (
        plan.warnings.count(
            "effect_rotation_ignored: clip 3 glass_tag is drawn upright; its turn is not used"
        )
        == 1
    )
    assert "rotate=" not in plan.filter_graph
    quiet = glass_tests.build(glass_tests.draft_with(placements={"glass_tag": spot(0.5, 0.5)}))
    assert not [w for w in quiet.warnings if w.startswith("effect_rotation_ignored")]


def test_a_placement_for_another_effect_leaves_the_tag_where_it_was() -> None:
    plain = glass_tests.build(glass_tests.draft_with())
    other = glass_tests.build(glass_tests.draft_with(placements={"steam": spot(0.5, 0.5)}))
    assert other.filter_graph == plain.filter_graph


# ---------------------------------------------------------------- checklist
def checklist_draft(at: dict[str, Any] | None, top_text: tuple[int, int] | None = None) -> Any:
    def edit(raw: dict[str, Any]) -> None:
        for index, line in checklist_tests.TICKED.items():
            checklist_tests.clip(raw, index).update(tick=line)
        if at is not None:
            raw["timeline"]["checklist_at"] = at
        if top_text is not None:
            raw["timeline"]["tracks"]["text"].append(
                {
                    "text": "Mâm cơm này thơm quá trời ơi",
                    "start_ms": top_text[0],
                    "end_ms": top_text[1],
                    "style": "body",
                    "position": "top",
                }
            )

    draft: TimelineDraft = make_effect_draft(
        BOUNDS, edit, video_format="story", claims=list(checklist_tests.CLAIMS)
    )
    return draft


def block_size(plan: Any) -> tuple[int, int]:
    picture = Image.open(io.BytesIO(checklist_tests.staged(plan, "check_0.png").data))
    return picture.width, picture.height


def check_fontsize(plan: Any) -> int:
    found = re.search(r"check_00\.txt:expansion=none:fontsize=(\d+)", plan.filter_graph)
    assert found, plan.filter_graph
    return int(found.group(1))


def test_a_placed_checklist_is_centred_on_the_placement() -> None:
    plan = checklist_tests.build(checklist_draft(spot(0.5, 0.5)))
    x, y = checklist_tests.block_xy(plan)
    width, height = block_size(plan)
    assert x + width / 2 == pytest.approx(540, abs=2) and y + height / 2 == pytest.approx(
        960, abs=2
    )
    usual = checklist_tests.build(checklist_draft(None))
    assert block_size(usual) == (width, height) and check_fontsize(usual) == check_fontsize(plan)


def test_a_placed_checklist_is_scaled_and_never_under_48_px() -> None:
    usual = checklist_tests.build(checklist_draft(None))
    big = checklist_tests.build(checklist_draft(spot(0.5, 0.5, 1.2)))
    small = checklist_tests.build(checklist_draft(spot(0.5, 0.5, 0.5)))
    assert check_fontsize(usual) == CHECK_FONT_SIZES[0]
    assert check_fontsize(big) == round(CHECK_FONT_SIZES[0] * 1.2)
    assert check_fontsize(small) == MIN_READABLE_SIZE
    assert block_size(small)[0] < block_size(usual)[0] < block_size(big)[0]
    assert block_size(small)[1] < block_size(usual)[1] < block_size(big)[1]


def test_a_placed_checklist_never_gets_wider_than_the_safe_zone() -> None:
    plan = checklist_tests.build(checklist_draft(spot(0.5, 0.5, 2.0)))
    width, _ = block_size(plan)
    assert width <= REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right)


def test_a_placed_checklist_is_moved_into_the_safe_zone() -> None:
    plan = checklist_tests.build(checklist_draft(spot(0.0, 1.0)))
    x, y = checklist_tests.block_xy(plan)
    width, height = block_size(plan)
    left, _, _, bottom = safe_bounds()
    assert x == pytest.approx(left, abs=2) and y + height == pytest.approx(bottom, abs=3)


def test_a_placed_checklist_stays_over_text_no_search_for_a_free_place() -> None:
    plan = checklist_tests.build(checklist_draft(spot(0.5, 0.2), top_text=(3000, 9000)))
    x, y = checklist_tests.block_xy(plan)
    width, height = block_size(plan)
    assert y + height / 2 == pytest.approx(0.2 * REF_HEIGHT, abs=4) or y == SAFE_ZONE.top
    assert not [w for w in plan.warnings if w.startswith("checklist_skipped")]


def test_a_turned_checklist_is_drawn_upright_and_says_so() -> None:
    plan = checklist_tests.build(checklist_draft(spot(0.5, 0.5, 1, -12)))
    assert (
        plan.warnings.count(
            "effect_rotation_ignored: the checklist is drawn upright; its turn is not used"
        )
        == 1
    )
    assert "rotate=" not in plan.filter_graph


def test_no_placement_keeps_the_usual_place() -> None:
    plan = checklist_tests.build(checklist_draft(None))
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    assert checklist_tests.block_xy(plan) == (margin, SAFE_ZONE.top + 8)
