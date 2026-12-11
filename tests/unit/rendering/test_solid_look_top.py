"""4b (setting `render_solid_look_top`): a text look with a solid card behind it (3, 7, 13, 14,
15, 16b, 16c, 17, 23) at the style's own top spot, in a clip whose dish nobody has located (no
`Scene.regions`, no `focus`), goes up to the top edge of the safe zone, so the card does not
cover a face below it. With the dish known the dish rule decides as before; any other look, a
chosen position or placement, a bottom-anchored text and the flag off are not touched."""

from typing import Any, get_args

import pytest
from tests.unit.rendering.test_look_motion_render import (
    BOUNDS,
    FONT,
    SOURCE,
    build,
    with_focus,
)

from vian_studio.rendering.dish_place import SOLID_LOOKS, TOP_EDGE, place_by_dish
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import SAFE_ZONE, STYLES
from vian_studio.rendering.text_looks import DRAWN_LOOKS

SOLID = sorted(SOLID_LOOKS)


def tops(look: str | None, y: float | None = None, **overlay: Any) -> int:
    """`top` of the hook's box in the plan, with its look and the clip's focus (None: unknown)."""
    plan = build(with_focus(y, look=look, **overlay), render_solid_look_top=True)
    return plan.layouts[0].top


def test_the_solid_looks_are_drawn_looks_and_the_plain_ones_are_not_among_them() -> None:
    assert set(SOLID_LOOKS) <= set(DRAWN_LOOKS)
    assert {"3", "7", "16b", "16c"} <= set(SOLID_LOOKS)
    assert not {"1", "2", "4", "5", "6", "19", "21", "24"} & set(SOLID_LOOKS)


@pytest.mark.parametrize("look", SOLID)
def test_a_solid_look_with_no_dish_known_sits_at_the_top_edge_of_the_safe_zone(look: str) -> None:
    draft = with_focus(None, look=look)
    assert place_by_dish(draft.timeline, {}, solid_top=True) == {0: TOP_EDGE}
    assert build(draft, render_solid_look_top=True).layouts[0].top == SAFE_ZONE.top  # not 300
    assert STYLES["hook_primary"].y > SAFE_ZONE.top


@pytest.mark.parametrize("look", ["1", "5", "21"])
def test_a_look_without_a_card_keeps_the_style_spot(look: str) -> None:
    assert place_by_dish(with_focus(None, look=look).timeline, {}, solid_top=True) == {}
    assert tops(look) == STYLES["hook_primary"].y


def test_with_the_dish_known_the_dish_rule_decides_as_before() -> None:
    low = with_focus(None, look="7")
    assert place_by_dish(low.timeline, {"scene-1": (0.5, 0.8)}, solid_top=True) == {0: "top"}
    assert place_by_dish(low.timeline, {"scene-1": (0.5, 0.2)}, solid_top=True) == {0: "bottom"}
    assert (
        place_by_dish(low.timeline, {"scene-1": (0.5, 0.5)}, solid_top=True) == {}
    )  # in the middle: left
    focused = with_focus(0.5, look="7")  # the clip's own focus is a known dish too
    assert place_by_dish(focused.timeline, {}, solid_top=True) == {}
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS},
        font=FONT,
        dish_focus={"scene-1": (0.5, 0.5)},
    )
    plan = build(low, assets, render_solid_look_top=True)
    assert plan.layouts[0].top == STYLES["hook_primary"].y


def test_a_chosen_position_a_placement_and_a_bottom_style_are_never_moved() -> None:
    assert (
        place_by_dish(with_focus(None, look="7", position="top").timeline, {}, solid_top=True) == {}
    )
    assert (
        place_by_dish(with_focus(None, look="7", position="bottom").timeline, {}, solid_top=True)
        == {}
    )
    from vian_studio.planning.schemas import Placement

    placed = with_focus(None, look="7", placement=Placement(x=0.5, y=0.3))
    assert place_by_dish(placed.timeline, {}, solid_top=True) == {}
    for style in ("body", "cta"):  # drawn at the bottom: nothing to lift
        assert place_by_dish(with_focus(None, style, look="7").timeline, {}, solid_top=True) == {}


def test_the_clip_must_be_shown_alone() -> None:
    draft = with_focus(None, look="7")
    clip = draft.timeline.tracks.video[0].model_copy(update={"layout": "split2"})
    draft.timeline.tracks.video[0] = clip
    assert place_by_dish(draft.timeline, {}, solid_top=True) == {}


def test_the_flags_off_change_nothing() -> None:
    draft = with_focus(None, look="7")
    assert place_by_dish(draft.timeline, {}) == {}  # solid_top is off unless asked for
    default = build(draft)  # render_solid_look_top off: the card keeps the style's top spot
    assert default.layouts[0].top == STYLES["hook_primary"].y
    assert default.filter_graph == build(draft, render_solid_look_top=False).filter_graph
    no_looks = build(draft, render_text_looks=False, render_solid_look_top=True)
    same = build(with_focus(None, look=None), render_text_looks=False)
    assert no_looks.filter_graph == same.filter_graph  # no looks: no dish rule at all


def test_the_top_edge_is_a_render_only_position() -> None:
    from vian_studio.planning.formats import TextPosition
    from vian_studio.rendering.subtitles import POSITION_ANCHORS

    assert TOP_EDGE not in POSITION_ANCHORS and TOP_EDGE not in get_args(TextPosition)
