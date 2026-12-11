"""The storyboard (T10): at most 12 shots, at most 2 strong transitions, an unknown value is cut and
written down (never an error), a banned word is refused, and the idea's extra data keys never
break `ConceptDraft` (`split_concept_data`)."""

import copy
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import concept, make_bounds

from vian_studio.planning.formats import FORMATS, Transition
from vian_studio.planning.schemas import (
    CONCEPT_EXTRA_KEYS,
    MAX_SHOT_SUGGESTIONS,
    MAX_STORYBOARD_SHOTS,
    MAX_STRONG_STORYBOARD_TRANSITIONS,
    SCOPE_KEY,
    THREEJS_CODES,
    ConceptDraft,
    PlanningContext,
    StoryboardDraft,
    split_concept_data,
    validate_output,
)

SCENES = make_bounds(14)


def shot(index: int = 1, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "role": "food",
        "scene_id": f"scene-{index}",
        "keyframe_n": 1,
        "content": f"Cận cảnh món ăn số {index}.",
        "on_screen_text": None,
        "look": None,
        "effect": None,
        "transition": "cut",
        "duration_ms": 15_000,  # one such shot already makes the shortest video (15 s)
        "source": "library",
    }
    data.update(overrides)
    return data


def board(*shots: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "summary": "Mở bằng khói nóng, kết bằng cảnh bàn ăn.",
        "visual_plan": None,
        "shots": list(shots) or [shot(1), shot(2)],
    }
    data.update(overrides)
    return data


def ctx(video_format: str | None = None) -> PlanningContext:
    return PlanningContext(pillar="food_craving", scenes=SCENES, video_format=video_format)


# ---- shape -----------------------------------------------------------------------------------


def test_a_plain_storyboard_is_valid_and_survives_its_own_stored_form() -> None:
    draft = StoryboardDraft.model_validate(board())
    assert [s.scene_id for s in draft.shots] == ["scene-1", "scene-2"]
    assert draft.trimmed == []
    stored = draft.to_data()
    assert "trimmed" not in stored and "look" not in stored["shots"][0]  # empty values are left out
    assert StoryboardDraft.model_validate(stored) == draft


def test_at_most_twelve_shots_and_at_least_one() -> None:
    assert MAX_STORYBOARD_SHOTS == 12
    StoryboardDraft.model_validate(board(*[shot(i) for i in range(1, 13)]))
    with pytest.raises(ValidationError):
        StoryboardDraft.model_validate(board(*[shot(i) for i in range(1, 14)]))
    with pytest.raises(ValidationError):
        StoryboardDraft.model_validate(board(shots=[]))


def test_a_library_shot_needs_its_scene_and_a_pending_shot_has_none() -> None:
    with pytest.raises(ValidationError, match="needs a scene_id"):
        StoryboardDraft.model_validate(board(shot(1, scene_id=None)))
    with pytest.raises(ValidationError, match="pending"):
        StoryboardDraft.model_validate(board(shot(1, source="pending")))  # still names a scene
    pending = shot(2, source="pending", scene_id=None, keyframe_n=None)
    draft = StoryboardDraft.model_validate(board(shot(1), pending))
    assert draft.shots[1].source == "pending" and draft.shots[1].scene_id is None


def test_a_keyframe_needs_a_scene() -> None:
    with pytest.raises(ValidationError, match="keyframe_n"):
        StoryboardDraft.model_validate(
            board(shot(1, source="pending", scene_id=None, keyframe_n=2))
        )


def test_the_shots_must_add_up_to_the_shortest_format() -> None:
    with pytest.raises(ValidationError, match="15000"):
        StoryboardDraft.model_validate(board(shot(1, duration_ms=2500), shot(2, duration_ms=2500)))
    StoryboardDraft.model_validate(board(shot(1, duration_ms=7500), shot(2, duration_ms=7500)))


def test_one_scene_is_never_two_shots() -> None:
    with pytest.raises(ValidationError, match="used twice"):
        StoryboardDraft.model_validate(board(shot(1), shot(2, scene_id="scene-1")))


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        StoryboardDraft.model_validate(board(shot(1, mood="vui")))


def test_scenes_must_come_from_the_shortlist_when_one_is_given() -> None:
    validate_output(StoryboardDraft, board(), ctx())
    with pytest.raises(ValidationError, match="unknown scene_id 'scene-99'"):
        validate_output(StoryboardDraft, board(shot(99)), ctx())


def test_a_shot_length_outside_the_renderers_range_is_refused() -> None:
    for bad in (100, 60_000):
        with pytest.raises(ValidationError):
            StoryboardDraft.model_validate(board(shot(1, duration_ms=bad)))


# ---- unknown values are cut and written down --------------------------------------------------


def test_an_unknown_look_effect_or_transition_is_cut_and_recorded() -> None:
    draft = StoryboardDraft.model_validate(
        board(
            shot(1, look="neon_pink", effect="barrel_roll", transition="glitch"),
            shot(2, look="warm", effect="zoom_in", transition="dissolve"),
            shot(3),
        )
    )
    first, second, _ = draft.shots
    assert (first.look, first.effect, first.transition) == (None, None, None)
    assert (second.look, second.effect, second.transition) == ("warm", "zoom_in", "dissolve")
    assert draft.trimmed == [
        "look_unknown:shot_0:neon_pink",
        "effect_unknown:shot_0:barrel_roll",
        "transition_unknown:shot_0:glitch",
    ]


def test_none_values_are_not_a_cut() -> None:
    draft = StoryboardDraft.model_validate(board(shot(1, look="none", effect="none")))
    assert draft.shots[0].look is None and draft.shots[0].effect is None
    assert draft.trimmed == []


def test_the_format_allow_list_cuts_what_its_timeline_would_refuse() -> None:
    fmt = FORMATS["slow_closeup"]
    allowed = sorted(fmt.transitions - {"cut", "match_cut"})[0]
    refused: Transition = "spin"
    assert refused not in fmt.transitions
    draft = validate_output(
        StoryboardDraft,
        board(shot(1, transition=refused), shot(2, transition=allowed), shot(3)),
        ctx("slow_closeup"),
    )
    assert draft.shots[0].transition is None and draft.shots[1].transition == allowed
    assert draft.trimmed == ["transition_not_in_format:shot_0:spin"]


def test_at_most_two_strong_transitions_the_later_ones_go_soft() -> None:
    assert MAX_STRONG_STORYBOARD_TRANSITIONS == 2
    strong = ["spin", "whip", "zoom_through", "flash_hit"]
    draft = StoryboardDraft.model_validate(
        board(
            shot(1, transition="cut"),
            shot(2, transition=strong[0]),
            shot(3, transition="dissolve"),  # soft: does not count
            shot(4, transition=strong[1]),
            shot(5, transition=strong[2]),
            shot(6, transition=strong[3]),
            shot(7, transition="cut"),
        )
    )
    assert [s.transition for s in draft.shots] == [
        "cut", "spin", "dissolve", "whip", "dissolve", "dissolve", "cut",
    ]  # fmt: skip
    assert draft.trimmed == [
        "strong_transition_softened:shot_4",
        "strong_transition_softened:shot_5",
    ]


def test_with_a_format_that_has_no_dissolve_a_softened_transition_is_a_cut() -> None:
    fmt = FORMATS["fast_montage"]
    strong = [t for t in sorted(fmt.transitions) if t not in {"cut", "match_cut", "dissolve"}]
    if "dissolve" in fmt.transitions or len(strong) < 3:
        pytest.skip("the format offers a dissolve or too few strong transitions")
    draft = validate_output(
        StoryboardDraft,
        board(*[shot(i, transition=strong[(i - 1) % 3]) for i in range(1, 5)] + [shot(5)]),
        ctx("fast_montage"),
    )
    assert draft.shots[2].transition == "cut"


def test_the_last_shot_ends_with_a_cut_and_does_not_count_as_strong() -> None:
    draft = StoryboardDraft.model_validate(
        board(shot(1, transition="spin"), shot(2, transition="whip"), shot(3, transition="spin"))
    )
    assert [s.transition for s in draft.shots] == ["spin", "whip", "cut"]
    assert draft.trimmed == ["last_cut:shot_2"]


def test_an_unknown_visual_plan_value_is_cut_and_recorded() -> None:
    draft = StoryboardDraft.model_validate(
        board(visual_plan={"font_pack": "p99", "text_look": "7", "accent": "pink"})
    )
    assert draft.visual_plan is not None
    assert (draft.visual_plan.font_pack, draft.visual_plan.text_look) == (None, "7")
    assert draft.visual_plan.accent is None
    assert draft.trimmed == [
        "font_pack_unknown:p99",
        "accent_unknown:pink",
    ]


def test_a_text_look_the_ai_was_not_offered_is_cut_and_recorded() -> None:
    # T11-polish: 13 is a real look (the owner may pick it by hand) but not one the AI may choose
    plan = {"font_pack": "p2", "text_look": "13", "accent": "beige"}
    draft = validate_output(StoryboardDraft, board(visual_plan=plan), ctx())
    assert draft.visual_plan is not None
    assert (draft.visual_plan.font_pack, draft.visual_plan.text_look) == ("p2", None)
    assert draft.trimmed == ["text_look_not_offered:13"]
    alone = validate_output(StoryboardDraft, board(visual_plan={"text_look": "19"}), ctx())
    assert alone.visual_plan is None and alone.trimmed == ["text_look_not_offered:19"]
    offered = validate_output(StoryboardDraft, board(visual_plan={"text_look": "7"}), ctx())
    assert offered.visual_plan is not None and offered.visual_plan.text_look == "7"
    # a stored board (read back without the planning context) keeps its look: the owner may
    # have picked 13 by hand
    stored = StoryboardDraft.model_validate(board(visual_plan=plan))
    assert stored.visual_plan is not None and stored.visual_plan.text_look == "13"
    assert stored.trimmed == []


def test_a_visual_plan_with_nothing_left_is_dropped() -> None:
    draft = StoryboardDraft.model_validate(board(visual_plan={"font_pack": "p99"}))
    assert draft.visual_plan is None and draft.trimmed == ["font_pack_unknown:p99"]


def test_an_earlier_trim_note_is_kept_when_the_stored_draft_is_read_again() -> None:
    first = StoryboardDraft.model_validate(board(shot(1, look="bogus")))
    again = StoryboardDraft.model_validate(first.to_data())
    assert again.trimmed == first.trimmed == ["look_unknown:shot_0:bogus"]


# ---- what staff read -------------------------------------------------------------------------


def test_a_banned_word_in_what_the_shot_shows_is_refused() -> None:
    with pytest.raises(ValidationError, match="timeline"):
        StoryboardDraft.model_validate(board(shot(1, content="Cảnh này vào timeline thứ nhất")))
    with pytest.raises(ValidationError, match="job"):
        StoryboardDraft.model_validate(board(shot(1, on_screen_text="job lỗi")))
    with pytest.raises(ValidationError, match="storyboard"):
        StoryboardDraft.model_validate(board(summary="Một storyboard ngắn"))
    with pytest.raises(ValidationError, match="food_close_up"):
        StoryboardDraft.model_validate(board(shot(1, content="loại food_close_up")))


# ---- the idea's extra data keys ---------------------------------------------------------------


def stored_idea() -> dict[str, Any]:
    data = concept("food_craving")
    data.update(
        {
            SCOPE_KEY: {"source_ids": None, "note": "", "mode": "all", "days": 14, "fresh_ids": []},
            "visual_plan": {"font_pack": "vi_an"},
            "storyboard": board(),
            "storyboard_review": {"0": {"verdict": "keep"}},
            "storyboard_approved": True,
            "coverage": {"covered": [0], "missing": []},
            "origin": "user_idea",
            "idea": {"text": "Quay nồi kho", "shots": []},
            "flow_jobs": [],
        }
    )
    return data


def test_the_extra_keys_are_the_ones_the_plan_names() -> None:
    assert set(CONCEPT_EXTRA_KEYS) == {
        "visual_plan", "storyboard", "storyboard_review", "storyboard_approved", "coverage",
        "origin", "idea", "flow_jobs",
    }  # fmt: skip


def test_a_stored_idea_with_the_new_keys_splits_into_a_valid_draft_and_its_extras() -> None:
    data = stored_idea()
    with pytest.raises(ValidationError):
        ConceptDraft.model_validate(data)  # the trap: extra="forbid"
    payload, extras = split_concept_data(data)
    ConceptDraft.model_validate(payload)
    assert set(extras) == {SCOPE_KEY, *CONCEPT_EXTRA_KEYS}
    assert extras["origin"] == "user_idea"
    assert not set(payload) & set(extras)


def test_splitting_does_not_change_what_it_was_given() -> None:
    data = stored_idea()
    before = copy.deepcopy(data)
    split_concept_data(data)
    assert data == before


def test_an_idea_without_extras_and_an_empty_idea() -> None:
    plain = concept("food_craving")
    payload, extras = split_concept_data(plain)
    assert payload == plain and extras == {}
    assert split_concept_data(None) == ({}, {})
    assert split_concept_data({}) == ({}, {})


def test_a_key_nobody_knows_still_makes_the_idea_invalid() -> None:
    payload, _ = split_concept_data({**concept("food_craving"), "surprise": 1})
    with pytest.raises(ValidationError):
        ConceptDraft.model_validate(payload)


# ---- 3D / Flow suggestions are apart from the effects ------------------------------------------


def suggestion(kind: str = "threejs", value: str = "steam3", **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"kind": kind, "value": value, "reason": "Hơi nóng bốc lên rõ trên bát."}
    data.update(overrides)
    return data


def test_the_approved_threejs_codes_are_exactly_these_nine() -> None:
    assert set(THREEJS_CODES) == {
        "shatter", "curl", "particles", "InkBleed", "Swirl",
        "logo3d", "carousel", "sparks2", "steam3",
    }  # fmt: skip
    assert "ripple" not in THREEJS_CODES  # the owner rejected it


def test_a_shot_without_suggestions_stores_the_same_bytes_as_before() -> None:
    draft = StoryboardDraft.model_validate(board())
    assert draft.shots[0].suggestions == []
    stored = draft.to_data()
    assert "suggestions" not in stored["shots"][0]
    assert StoryboardDraft.model_validate(stored) == draft


def test_a_suggestion_is_unused_until_the_owner_takes_it() -> None:
    draft = StoryboardDraft.model_validate(
        board(
            shot(1, suggestions=[suggestion(), suggestion("flow", "Cảnh bát canh bốc khói chậm")])
        )
    )
    first, second = draft.shots[0].suggestions
    assert (first.kind, first.value, first.used) == ("threejs", "steam3", False)
    assert (second.kind, second.used) == ("flow", False)
    assert draft.trimmed == []
    stored = draft.to_data()["shots"][0]["suggestions"]
    assert all("used" not in item for item in stored)  # the default is left out
    assert StoryboardDraft.model_validate(draft.to_data()) == draft


def test_a_used_suggestion_keeps_its_flag_in_the_stored_form() -> None:
    draft = StoryboardDraft.model_validate(board(shot(1, suggestions=[suggestion(used=True)])))
    stored = draft.to_data()
    assert stored["shots"][0]["suggestions"][0]["used"] is True
    assert StoryboardDraft.model_validate(stored).shots[0].suggestions[0].used is True


def test_the_used_flag_is_set_by_code_so_the_model_never_sees_it() -> None:
    from vian_studio.planning.schemas import json_schema_for

    schema = json_schema_for(StoryboardDraft)
    item = schema["properties"]["shots"]["items"]["properties"]["suggestions"]["items"]
    assert "used" not in item["properties"]
    assert set(item["properties"]) == {"kind", "value", "reason"}


def test_a_threejs_value_in_the_effects_is_cut_and_recorded_not_kept() -> None:
    draft = StoryboardDraft.model_validate(
        board(
            shot(1, effect="shatter", look="Swirl", transition="curl"),
            shot(2, effect="particles"),
            shot(3),
        )
    )
    first, second, _ = draft.shots
    assert (first.effect, first.look, first.transition) == (None, None, None)
    assert second.effect is None
    assert draft.trimmed == [
        "look_threejs:shot_0:Swirl",
        "effect_threejs:shot_0:shatter",
        "transition_threejs:shot_0:curl",
        "effect_threejs:shot_1:particles",
    ]


def test_an_unknown_threejs_suggestion_is_dropped_and_recorded() -> None:
    draft = StoryboardDraft.model_validate(
        board(
            shot(
                1,
                suggestions=[suggestion("threejs", "ripple"), suggestion("threejs", "shatter")],
            ),
            shot(2),
        )
    )
    assert [s.value for s in draft.shots[0].suggestions] == ["shatter"]
    assert draft.trimmed == ["suggestion_unknown:shot_0:ripple"]


def test_a_threejs_code_in_another_case_is_read_as_the_approved_one() -> None:
    draft = StoryboardDraft.model_validate(
        board(shot(1, suggestions=[suggestion("threejs", "inkbleed")]), shot(2))
    )
    assert draft.shots[0].suggestions[0].value == "InkBleed" and draft.trimmed == []


def test_suggestions_beyond_the_limit_are_cut_and_recorded() -> None:
    items = [suggestion("flow", f"Cảnh thêm số {n}") for n in range(MAX_SHOT_SUGGESTIONS + 2)]
    draft = StoryboardDraft.model_validate(board(shot(1, suggestions=items), shot(2)))
    assert len(draft.shots[0].suggestions) == MAX_SHOT_SUGGESTIONS
    assert draft.trimmed == ["suggestions_over_limit:shot_0"]


def test_a_suggestion_needs_a_reason_and_a_known_kind() -> None:
    with pytest.raises(ValidationError):
        StoryboardDraft.model_validate(board(shot(1, suggestions=[suggestion(reason="")])))
    with pytest.raises(ValidationError):
        StoryboardDraft.model_validate(board(shot(1, suggestions=[suggestion(kind="blender")])))
    with pytest.raises(ValidationError):
        StoryboardDraft.model_validate(board(shot(1, suggestions=[{"kind": "flow"}])))


def test_a_banned_word_or_code_in_a_suggestion_is_refused() -> None:
    with pytest.raises(ValidationError, match="timeline"):
        StoryboardDraft.model_validate(
            board(shot(1, suggestions=[suggestion(reason="Hợp với timeline này")]))
        )
    with pytest.raises(ValidationError, match="words staff must not read"):
        StoryboardDraft.model_validate(
            board(shot(1, suggestions=[suggestion("flow", "scene_hook_one")]))
        )


def test_a_pending_shot_may_carry_a_suggestion_too() -> None:
    pending = shot(
        2, source="pending", scene_id=None, keyframe_n=None,
        suggestions=[suggestion("flow", "Cận cảnh nồi canh sôi")],
    )  # fmt: skip
    draft = StoryboardDraft.model_validate(board(shot(1), pending))
    assert draft.shots[1].suggestions[0].kind == "flow"
