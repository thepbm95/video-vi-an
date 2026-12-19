"""Checklist ("Danh sách tích món"): the verified dishes of a video listed one per line, a line
ticked when its dish's clip starts. Code decides it, the planner is never asked (`VideoClip.tick`,
`apply_checklist`). A timeline without one stores and renders exactly as before."""

from typing import Any

import pytest
from tests.helpers.planning import dish_claims
from tests.helpers.timelines import make_effect_draft
from tests.unit.planning.test_house_rules import SCENES, panels, readable, revalidated, tune

from vian_studio.planning.effects import (
    CHECKLIST_MAX_DISHES,
    CHECKLIST_MIN_DISHES,
    apply_checklist,
)
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import Timeline, TimelineDraft, json_schema_for

# Story clips show scene-1 ... scene-7 and start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms.
# The drafts here are stories (a draft that is not a valid Top 3 is fine for the rule, which only
# reads the claims and the clips) and the rule is given the format under test.
THREE = dish_claims(
    [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
)


def top3(claims: Any = THREE, edit: Any = None) -> TimelineDraft:
    return make_effect_draft(
        SCENES, readable(edit or tune()), video_format="story", claims=list(claims)
    )


def ticks(timeline: Timeline) -> list[int | None]:
    return [clip.tick for clip in timeline.tracks.video]


# ---------------------------------------------------------------- the value
def test_a_clip_has_no_tick_by_default_and_dumps_without_the_key() -> None:
    clip = top3().timeline.tracks.video[1]
    assert clip.tick is None and "tick" not in clip.model_dump(mode="json")


def test_the_planner_is_never_shown_the_tick() -> None:
    schema = json_schema_for(TimelineDraft)
    clip = schema["properties"]["timeline"]["properties"]["tracks"]["properties"]["video"]["items"]
    assert "tick" not in clip["properties"] and "numeral" not in clip["properties"]
    assert "steam" not in clip["properties"]  # steam was dropped


def test_a_tick_round_trips_through_the_stored_dump() -> None:
    draft = top3()
    timeline, _ = apply_checklist(draft.timeline, FORMATS["top3"])
    assert timeline.model_dump(mode="json")["tracks"]["video"][1]["tick"] == 1
    assert ticks(revalidated(draft, timeline, "story").timeline) == ticks(timeline)


def test_only_the_formats_with_several_dishes_offer_a_checklist() -> None:
    assert {key for key, fmt in FORMATS.items() if fmt.checklist} == {
        "top3",
        "guest_pov",
        "fast_montage",
    }


# ---------------------------------------------------------------- the ticks
def test_each_dish_is_ticked_on_the_first_clip_that_shows_it() -> None:
    timeline, fixes = apply_checklist(top3().timeline, FORMATS["top3"])
    assert ticks(timeline) == [None, 1, None, 2, None, 3, None]
    assert fixes == ["tick_added:clip_1", "tick_added:clip_3", "tick_added:clip_5"]


def test_the_lines_follow_the_order_the_dishes_come_on_not_the_claim_order() -> None:
    claims = dish_claims([("scene-6", "Canh chua"), ("scene-2", "Cá kho tộ"), ("scene-4", "Thịt")])
    timeline, _ = apply_checklist(top3(claims).timeline, FORMATS["top3"])
    assert ticks(timeline) == [None, 1, None, 2, None, 3, None]


def test_a_dish_shown_twice_is_ticked_once_and_names_are_told_apart_without_case() -> None:
    claims = dish_claims(
        [
            ("scene-2", "Cá kho tộ"),
            ("scene-3", "cá kho tộ"),
            ("scene-4", "Thịt kho tàu"),
            ("scene-6", "Canh chua"),
        ]
    )
    timeline, fixes = apply_checklist(top3(claims).timeline, FORMATS["top3"])
    assert ticks(timeline) == [None, 1, None, 2, None, 3, None]
    assert len(fixes) == 3


def test_a_dish_that_only_a_collage_shows_is_not_listed() -> None:
    draft = top3(edit=tune((1, {"layout": "split2", "panels": panels("scene-20", length=4000)})))
    timeline, fixes = apply_checklist(draft.timeline, FORMATS["top3"])
    assert ticks(timeline) == [None] * 7
    assert fixes == ["checklist_skipped:not_enough_dishes"]  # two dishes are left: no list


def test_fewer_than_three_dishes_make_no_checklist() -> None:
    assert CHECKLIST_MIN_DISHES == 3
    claims = dish_claims([("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu")])
    timeline, fixes = apply_checklist(top3(claims, edit=tune()).timeline, FORMATS["fast_montage"])
    assert ticks(timeline) == [None] * 7
    assert fixes == ["checklist_skipped:not_enough_dishes"]


def test_a_claim_flagged_for_review_does_not_list_its_dish() -> None:
    claims = dish_claims(
        [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh")]
    )
    claims[2]["human_review"] = True
    timeline, fixes = apply_checklist(top3(claims).timeline, FORMATS["top3"])
    assert ticks(timeline) == [None] * 7 and fixes == ["checklist_skipped:not_enough_dishes"]


def test_more_than_four_dishes_make_no_checklist() -> None:
    assert CHECKLIST_MAX_DISHES == 4
    claims = dish_claims([(f"scene-{n}", f"Món số {n}") for n in range(1, 6)])
    timeline, fixes = apply_checklist(top3(claims).timeline, FORMATS["top3"])
    assert ticks(timeline) == [None] * 7 and fixes == ["checklist_skipped:too_many_dishes"]


def test_four_dishes_are_a_list_of_four() -> None:
    claims = dish_claims([(f"scene-{n}", f"Món số {n}") for n in (2, 4, 5, 6)])
    timeline, _ = apply_checklist(top3(claims).timeline, FORMATS["top3"])
    assert ticks(timeline) == [None, 1, None, 2, 3, 4, None]


def test_a_format_without_a_checklist_removes_a_tick_and_otherwise_does_nothing() -> None:
    draft = top3()
    ticked, _ = apply_checklist(draft.timeline, FORMATS["top3"])
    removed, fixes = apply_checklist(ticked, FORMATS["story"])
    assert ticks(removed) == [None] * 7
    assert fixes == ["tick_removed:clip_1", "tick_removed:clip_3", "tick_removed:clip_5"]
    same, nothing = apply_checklist(draft.timeline, FORMATS["story"])
    assert same is draft.timeline and nothing == []


def test_running_it_twice_changes_nothing_and_returns_the_same_object() -> None:
    once, first = apply_checklist(top3().timeline, FORMATS["top3"])
    twice, second = apply_checklist(once, FORMATS["top3"])
    assert first and twice is once and second == []


def test_a_clip_whose_dish_changes_has_its_tick_moved() -> None:
    once, _ = apply_checklist(top3().timeline, FORMATS["top3"])
    claims = dish_claims(
        [("scene-3", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh")]
    )
    again, fixes = apply_checklist(
        top3(claims).timeline.model_copy(update={"tracks": once.tracks}), FORMATS["top3"]
    )
    assert ticks(again) == [None, None, 1, 2, None, 3, None]
    assert "tick_removed:clip_1" in fixes and "tick_added:clip_2" in fixes


@pytest.mark.parametrize("bad", [0, 10, -1])
def test_a_tick_outside_1_to_9_is_not_a_clip(bad: int) -> None:
    from pydantic import ValidationError

    clip = top3().timeline.tracks.video[1]
    data = clip.model_dump(mode="json") | {"tick": bad}
    with pytest.raises(ValidationError):
        type(clip).model_validate(data, context=None)
