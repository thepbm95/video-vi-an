"""Each video format has its own rules; drafts without a format keep today's rules."""

import copy
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import FORMAT_PLANS, build_draft, concept, dish_claims, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import (
    ConceptBatch,
    PlanningContext,
    TimelineDraft,
    timeline_warnings,
    validate_output,
)

SCENES = make_bounds(24, length_ms=6000)


def ctx(
    video_format: str | None, pillar: str = "food_craving", **overrides: Any
) -> PlanningContext:
    values: dict[str, Any] = {
        "pillar": pillar,
        "concept_id": "concept-1",
        "scenes": SCENES,
        "evidence_refs": frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        "dish_checker": verified_checker,
        "menu_terms": NEUTRAL_MENU_TERMS,
        "video_format": video_format,
    }
    values.update(overrides)
    return PlanningContext(**values)


def check(data: dict[str, Any], video_format: str | None) -> TimelineDraft:
    return validate_output(TimelineDraft, data, ctx(video_format, data["timeline"]["pillar"]))


def errors_of(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def draft_for(key: str, **kwargs: Any) -> dict[str, Any]:
    return build_draft(FORMATS[key].pillars[0], SCENES, video_format=key, **kwargs)


DISHES = ("Cá kho tộ", "Thịt kho tàu", "Canh chua")


def top3(dishes: tuple[str, str, str] = DISHES) -> dict[str, Any]:
    data = draft_for("top3")
    items = [beat for beat in data["beats"] if beat["role"] == "item"]
    data["timeline"]["claims"] = dish_claims(
        [(beat["scene_ids"][0], dish) for beat, dish in zip(items, dishes, strict=True)]
    )
    return data


# ---- valid drafts --------------------------------------------------------------------------


@pytest.mark.parametrize("key", [k for k in FORMAT_PLANS if k != "top3"])
def test_the_reference_plan_of_each_format_is_valid(key: str) -> None:
    draft = check(draft_for(key), key)
    assert draft.timeline.pillar == FORMATS[key].pillars[0]


def test_top3_with_three_different_named_dishes_is_valid() -> None:
    check(top3(), "top3")


@pytest.mark.parametrize("pillar", ["food_craving", "brand_story"])
def test_old_drafts_without_a_format_keep_todays_rules(pillar: str) -> None:
    data = build_draft(pillar, SCENES)  # 4-5 s shots: a guideline in the old formulas
    check(data, None)
    legacy = "story" if pillar == "food_craving" else "space"
    check(data, legacy)
    context = ctx(None, pillar)
    warnings = timeline_warnings(check(data, None).timeline, context)
    assert any("usual 600-2500 ms" in warning for warning in warnings)


def test_space_accepts_an_ambience_middle_beat() -> None:
    plan = (("cultural_hook", 3000), ("ambience", 6000), ("table", 6000), ("resolution", 4000))
    check(build_draft("brand_story", SCENES, plan=plan), "space")


# ---- beats ---------------------------------------------------------------------------------


def test_beats_out_of_order_are_rejected() -> None:
    data = build_draft(
        "food_craving",
        SCENES,
        plan=(("hook", 2000), ("cta", 2500), ("item#1", 2500), ("item#2", 2500),
              ("item#3", 2500), ("item#3", 2500), ("item#3", 2500)),
    )  # fmt: skip
    with pytest.raises(ValidationError) as excinfo:
        check(data, "top3")
    assert "top3 beats must follow hook -> item x3-3 -> cta|interaction" in errors_of(excinfo)


def test_a_role_of_another_format_is_rejected() -> None:
    plan = (("hook", 2000), ("item", 3000), ("detail", 3000), ("detail", 3000),
            ("detail", 3000), ("resolution", 3000))  # fmt: skip
    with pytest.raises(ValidationError, match="'item' is not a slow_closeup beat"):
        check(build_draft("food_craving", SCENES, plan=plan), "slow_closeup")


def test_kitchen_needs_three_to_five_process_clips() -> None:
    plan = (("hook", 2000), ("process", 2500), ("process", 2500), ("food", 2500),
            ("food", 2500), ("food", 2000), ("interaction", 2000))  # fmt: skip
    with pytest.raises(ValidationError) as excinfo:
        check(build_draft("food_craving", SCENES, plan=plan), "kitchen")
    assert "kitchen needs 3-5 'process' clips; got 2" in errors_of(excinfo)


def test_top3_needs_three_different_dishes() -> None:
    with pytest.raises(ValidationError) as excinfo:
        check(top3(("Cá kho tộ", "Cá kho tộ", "Canh chua")), "top3")
    assert "top3 needs 3 different dishes, one per item; got 2" in errors_of(excinfo)


def test_every_top3_item_must_name_its_dish() -> None:
    data = top3()
    data["timeline"]["claims"] = data["timeline"]["claims"][:2]
    with pytest.raises(ValidationError) as excinfo:
        check(data, "top3")
    assert "item 3 names no dish" in errors_of(excinfo)


# ---- pacing --------------------------------------------------------------------------------


def test_a_shot_outside_the_format_range_is_an_error() -> None:
    plan = (("hook", 1000), ("food", 2000), *((("food", 1000),) * 13), ("cta", 1000))
    with pytest.raises(ValidationError) as excinfo:
        check(build_draft("food_craving", SCENES, plan=plan), "fast_montage")
    assert "fast_montage shots last 400-1000 ms" in errors_of(excinfo)


def test_a_montage_longer_than_twenty_seconds_is_rejected() -> None:
    plan = (("hook", 1000), *((("food", 1000),) * 20), ("cta", 1000))
    with pytest.raises(ValidationError) as excinfo:
        check(build_draft("food_craving", SCENES, plan=plan), "fast_montage")
    assert "fast_montage lasts 15000-20000 ms" in errors_of(excinfo)


@pytest.mark.parametrize(("key", "transition"), [("slow_closeup", "slide"), ("space", "zoom")])
def test_a_transition_the_format_does_not_use_is_rejected(key: str, transition: str) -> None:
    data = draft_for(key)
    data["timeline"]["tracks"]["video"][0]["transition_out"] = transition
    with pytest.raises(ValidationError, match=f"transition '{transition}'"):
        check(data, key)


def test_the_last_clip_transition_is_ignored() -> None:
    data = draft_for("slow_closeup")
    data["timeline"]["tracks"]["video"][-1]["transition_out"] = "zoom"
    check(data, "slow_closeup")


# ---- text ----------------------------------------------------------------------------------


def body(text: str, start: int, end: int, position: str | None = None) -> dict[str, Any]:
    overlay: dict[str, Any] = {"text": text, "start_ms": start, "end_ms": end, "style": "body"}
    if position is not None:
        overlay["position"] = position
    return overlay


def test_slow_closeup_keeps_text_short() -> None:
    data = draft_for("slow_closeup")
    data["timeline"]["tracks"]["text"] += [body("Mềm", 3000, 5000), body("Thơm", 6000, 8000),
                                           body("Nóng", 9000, 11000)]  # fmt: skip
    with pytest.raises(ValidationError, match="at most 2 body overlays"):
        check(data, "slow_closeup")


def test_guest_pov_never_quotes_a_guest() -> None:
    data = draft_for("guest_pov")
    data["timeline"]["tracks"]["text"].append(body("“Ngon tuyệt vời”", 3000, 5000))
    with pytest.raises(ValidationError, match="quotes someone"):
        check(data, "guest_pov")


def test_two_texts_at_the_same_place_cannot_show_together() -> None:
    data = draft_for("kitchen")  # body text goes on top, where the hook already is (0-2 s)
    data["timeline"]["tracks"]["text"].append(body("Bạn có biết?", 1000, 3000))
    with pytest.raises(ValidationError, match="overlap at the top"):
        check(data, "kitchen")
    moved = copy.deepcopy(data)
    moved["timeline"]["tracks"]["text"][-1]["position"] = "middle"
    check(moved, "kitchen")


def test_an_unknown_position_is_rejected_by_the_schema() -> None:
    data = draft_for("kitchen")
    data["timeline"]["tracks"]["text"].append(body("Bạn có biết?", 3000, 5000, "left"))
    with pytest.raises(ValidationError):
        check(data, "kitchen")


# ---- format and pillar ---------------------------------------------------------------------


def test_a_format_must_fit_the_pillar() -> None:
    with pytest.raises(ValidationError, match="format 'space' does not fit pillar 'food_craving'"):
        check(build_draft("food_craving", SCENES), "space")


def test_an_unknown_format_is_rejected() -> None:
    with pytest.raises(ValidationError, match="unknown video format 'dance'"):
        check(build_draft("food_craving", SCENES), "dance")


# ---- concepts ------------------------------------------------------------------------------


def concepts(*formats: str | None) -> dict[str, Any]:
    return {
        "concepts": [
            concept("food_craving", i, **({"format": f} if f is not None else {}))
            for i, f in enumerate(formats, 1)
        ]
    }


def test_a_concept_picks_one_of_the_offered_formats() -> None:
    offered = PlanningContext(pillar="food_craving", format_candidates=("kitchen", "story"))
    batch = validate_output(ConceptBatch, concepts("kitchen", "story", None), offered)
    assert [c.format for c in batch.concepts] == ["kitchen", "story", None]
    with pytest.raises(ValidationError, match="format 'top3' is not one of the offered formats"):
        validate_output(ConceptBatch, concepts("kitchen", "top3", None), offered)


def test_a_concept_format_must_be_a_known_key() -> None:
    with pytest.raises(ValidationError):
        validate_output(
            ConceptBatch, concepts("dance", None, None), PlanningContext(pillar="food_craving")
        )
