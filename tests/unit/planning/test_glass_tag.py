"""Glass tag ("Nhãn tên món"): a frosted-glass tag over a clip with the name of the dish the
timeline VERIFIED for it. The planner may ask for one (`VideoClip.glass_tag`, a boolean); the
house rules remove a tag that may not stay (no verified dish for the clip included), never reject.
A timeline without one stores, prompts and renders exactly as before."""

from dataclasses import replace
from typing import Any

import pytest
from tests.helpers.planning import dish_claims
from tests.helpers.timelines import make_effect_draft
from tests.unit.planning.test_house_rules import (
    FIRST_MOVES,
    SCENES,
    panels,
    readable,
    revalidated,
    run,
    tune,
)
from tests.unit.planning.test_new_house_rules import top3

from vian_studio.planning.effects import (
    GLASS_TAG_MIN_CLIP_MS,
    GLASS_TAG_NUMERAL_MIN_CLIP_MS,
    MAX_GLASS_TAGS,
    apply_house_rules,
    apply_numerals,
    dish_names_by_clip,
)
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import GLASS_TAG_TEXT, effects_text
from vian_studio.planning.schemas import Timeline, TimelineDraft, json_schema_for
from vian_studio.rendering.overlays import (
    GLASS_MIN_CLIP_MS,
    GLASS_MIN_LIFE_MS,
    GLASS_NUMERAL_GAP_MS,
    NUMERAL_LIFE_MS,
    glass_timing,
)

GLASS_FORMATS = {"story", "top3", "slow_closeup", "kitchen", "guest_pov"}
# Story clip i shows scene-(i+1): clips start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms.
NAMED = dish_claims(
    [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
)


def story(edit: Any, claims: Any = NAMED) -> TimelineDraft:
    return make_effect_draft(SCENES, readable(edit), video_format="story", claims=list(claims))


def tagged(timeline: Timeline) -> list[bool]:
    return [clip.glass_tag for clip in timeline.tracks.video]


def tag(index: int) -> tuple[int, dict[str, Any]]:
    return (index, {"glass_tag": True})


# ---------------------------------------------------------------- the value
def test_a_clip_has_no_glass_tag_by_default_and_dumps_without_the_key() -> None:
    clip = story(tune(FIRST_MOVES)).timeline.tracks.video[1]
    assert clip.glass_tag is False
    assert "glass_tag" not in clip.model_dump(mode="json")


def test_a_glass_tag_round_trips_and_an_old_timeline_dump_is_unchanged() -> None:
    draft = story(tune(tag(1)))
    assert draft.timeline.tracks.video[1].model_dump(mode="json")["glass_tag"] is True
    assert revalidated(draft, draft.timeline, "story").timeline.tracks.video[1].glass_tag is True
    plain = story(tune(FIRST_MOVES))
    assert all("glass_tag" not in c.model_dump(mode="json") for c in plain.timeline.tracks.video)
    assert revalidated(plain, plain.timeline, "story").timeline == plain.timeline


def test_the_planner_sees_the_glass_tag_field() -> None:
    assert "glass_tag" in str(json_schema_for(TimelineDraft))


# ---------------------------------------------------------------- the allow-list
def test_glass_tags_are_offered_for_the_five_formats_with_a_dish() -> None:
    assert {key for key, fmt in FORMATS.items() if fmt.glass_tags} == GLASS_FORMATS


# ---------------------------------------------------------------- which name a clip has
def test_a_clip_is_named_by_a_dish_claim_that_cites_its_scene() -> None:
    names = dish_names_by_clip(story(tune(FIRST_MOVES)).timeline)
    assert names == {1: "Cá kho tộ", 3: "Thịt kho tàu", 5: "Canh chua"}


def test_a_claim_flagged_for_review_names_no_clip() -> None:
    claims = dish_claims([("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu")])
    claims[0]["human_review"] = True
    assert dish_names_by_clip(story(tune(FIRST_MOVES), claims).timeline) == {3: "Thịt kho tàu"}


def test_a_brand_fact_or_a_claim_citing_another_scene_names_no_clip() -> None:
    claims = dish_claims([("scene-2", "Cá kho tộ")])
    claims.append(
        {
            "text": "Mở cửa từ 10 giờ",
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": [{"kind": "scene_text", "ref": "scene-4"}],
            "human_review": False,
        }
    )
    assert dish_names_by_clip(story(tune(FIRST_MOVES), claims).timeline) == {1: "Cá kho tộ"}


def test_the_first_claim_names_the_clip_and_spaces_are_tidied() -> None:
    claims = dish_claims([("scene-2", "  Cá   kho tộ "), ("scene-2", "Thịt kho tàu")])
    assert dish_names_by_clip(story(tune(FIRST_MOVES), claims).timeline) == {1: "Cá kho tộ"}


def test_without_claims_no_clip_is_named() -> None:
    assert dish_names_by_clip(story(tune(FIRST_MOVES), []).timeline) == {}


# ---------------------------------------------------------------- the house rule
def test_two_verified_tags_stay_and_nothing_changes() -> None:
    draft = story(tune(FIRST_MOVES, tag(1), tag(3)))
    timeline, fixes = run(draft, "story")
    assert fixes == [] and timeline is draft.timeline
    assert tagged(timeline)[1] and tagged(timeline)[3]


def test_a_tag_on_a_clip_with_no_verified_dish_is_removed_and_recorded() -> None:
    draft = story(tune(FIRST_MOVES, tag(0), tag(2)))  # scene-1 and scene-3 have no claim
    timeline, fixes = run(draft, "story")
    assert fixes == ["glass_tag_unverified:clip_0", "glass_tag_unverified:clip_2"]
    assert not any(tagged(timeline))


def test_a_claim_flagged_for_review_does_not_verify_the_clip() -> None:
    claims = dish_claims([("scene-2", "Cá kho tộ")])
    claims[0]["human_review"] = True
    timeline, fixes = run(story(tune(FIRST_MOVES, tag(1)), claims), "story")
    assert fixes == ["glass_tag_unverified:clip_1"] and not any(tagged(timeline))


def test_the_third_tag_is_removed_by_the_cap() -> None:
    assert MAX_GLASS_TAGS == 2
    timeline, fixes = run(story(tune(FIRST_MOVES, tag(1), tag(3), tag(5))), "story")
    assert fixes == ["glass_tag_removed:clip_5"]
    assert tagged(timeline)[1] and tagged(timeline)[3] and not tagged(timeline)[5]


def test_a_tag_in_a_format_without_it_is_removed() -> None:
    draft = story(tune(FIRST_MOVES, tag(1)))
    off = replace(FORMATS["story"], glass_tags=False)
    timeline, fixes = apply_house_rules(draft.timeline, off)
    assert fixes == ["glass_tag_not_in_format:clip_1"] and not any(tagged(timeline))


def test_a_tag_on_a_collage_is_removed() -> None:
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"layout": "split2", "panels": panels("scene-20", length=4000), "glass_tag": True}),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["glass_tag_on_collage:clip_1"] and not any(tagged(timeline))


def test_a_clip_under_the_minimum_loses_its_tag() -> None:
    assert GLASS_TAG_MIN_CLIP_MS == GLASS_MIN_CLIP_MS == 1_500
    draft = story(tune(FIRST_MOVES, tag(1)))
    clips = list(draft.timeline.tracks.video)
    clips[1] = clips[1].model_copy(update={"source_out_ms": clips[1].source_in_ms + 1_400})
    tracks = draft.timeline.tracks.model_copy(update={"video": clips})
    timeline, fixes = apply_house_rules(
        draft.timeline.model_copy(update={"tracks": tracks}), FORMATS["story"]
    )
    assert "glass_tag_too_short:clip_1" in fixes and not tagged(timeline)[1]


def sized(timeline: Timeline, index: int, length_ms: int, **update: Any) -> Timeline:
    """`timeline` with clip `index` `length_ms` long (and `update` set on it)."""
    clips = list(timeline.tracks.video)
    clip = clips[index]
    clips[index] = clip.model_copy(
        update={"source_out_ms": clip.source_in_ms + length_ms, **update}
    )
    tracks = timeline.tracks.model_copy(update={"video": clips})
    return timeline.model_copy(update={"tracks": tracks})


def test_the_minimum_with_a_numeral_comes_from_the_renderer_constants() -> None:
    assert GLASS_TAG_NUMERAL_MIN_CLIP_MS == (
        NUMERAL_LIFE_MS + GLASS_NUMERAL_GAP_MS + GLASS_MIN_LIFE_MS
    )
    assert GLASS_TAG_NUMERAL_MIN_CLIP_MS > GLASS_TAG_MIN_CLIP_MS


def test_the_renderer_and_the_rule_agree_on_the_edge_of_a_clip_with_a_numeral() -> None:
    need = GLASS_TAG_NUMERAL_MIN_CLIP_MS
    numeral_end = 4_000 + NUMERAL_LIFE_MS  # the clip starts at 4 s; its numeral lives that long
    assert glass_timing(4_000, need, numeral_end) is not None
    assert glass_timing(4_000, need - 1, numeral_end) is None
    # ... and without a numeral the edge is the plain minimum
    assert glass_timing(4_000, GLASS_TAG_MIN_CLIP_MS) is not None
    assert glass_timing(4_000, GLASS_TAG_MIN_CLIP_MS - 1) is None


def test_a_short_top3_clip_with_a_numeral_loses_its_tag_in_the_house_rules() -> None:
    draft = top3(tune(FIRST_MOVES, tag(1)))
    timeline = sized(draft.timeline, 1, 2_400, numeral=1)
    result, fixes = apply_house_rules(timeline, FORMATS["top3"])
    assert fixes == ["glass_tag_too_short:clip_1"] and not any(tagged(result))


def test_a_long_enough_top3_clip_with_a_numeral_keeps_its_tag() -> None:
    draft = top3(tune(FIRST_MOVES, tag(1)))
    timeline = sized(draft.timeline, 1, GLASS_TAG_NUMERAL_MIN_CLIP_MS, numeral=1)
    result, fixes = apply_house_rules(timeline, FORMATS["top3"])
    assert fixes == [] and tagged(result)[1]


def test_the_same_short_clip_without_a_numeral_keeps_its_tag() -> None:
    draft = top3(tune(FIRST_MOVES, tag(1)))
    result, fixes = apply_house_rules(sized(draft.timeline, 1, 2_400), FORMATS["top3"])
    assert fixes == [] and tagged(result)[1]


def test_a_numeral_the_code_adds_later_also_takes_the_tag_off_a_short_clip() -> None:
    # The numerals come after the house rules (service.py), so they check the tag too.
    draft = top3(tune(FIRST_MOVES, tag(1), tag(3)))
    timeline = sized(draft.timeline, 1, 2_400)
    kept, _ = apply_house_rules(timeline, FORMATS["top3"])
    assert tagged(kept)[1]  # no numeral yet: the rules alone keep it
    result, fixes = apply_numerals(kept, draft.beats, FORMATS["top3"])
    assert "glass_tag_too_short:clip_1" in fixes and not tagged(result)[1]
    assert tagged(result)[3]  # a clip that is long enough keeps its tag
    again, more = apply_numerals(result, draft.beats, FORMATS["top3"])
    assert more == [] and again is result


def test_a_stripped_tag_uses_no_slot() -> None:
    claims = dish_claims([("scene-4", "Thịt kho tàu"), ("scene-5", "Cá kho"), ("scene-6", "Canh")])
    draft = story(tune(FIRST_MOVES, tag(0), tag(3), tag(4), tag(5)), claims)
    timeline, fixes = run(draft, "story")
    assert fixes == ["glass_tag_unverified:clip_0", "glass_tag_removed:clip_5"]
    assert tagged(timeline)[3] and tagged(timeline)[4]


def test_running_the_rules_twice_gives_the_same_timeline() -> None:
    draft = story(tune(FIRST_MOVES, tag(0), tag(1), tag(3), tag(5)))
    once, first = run(draft, "story")
    twice, second = apply_house_rules(once, FORMATS["story"])
    assert first and second == [] and twice is once


# ---------------------------------------------------------------- the prompt
@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_prompt_offers_the_tag_exactly_where_the_format_does(key: str) -> None:
    assert (GLASS_TAG_TEXT in effects_text(FORMATS[key])) is (key in GLASS_FORMATS)


def test_the_tag_line_is_short_and_has_no_forbidden_word() -> None:
    assert len(GLASS_TAG_TEXT.split()) <= 20  # timeline-v18: the whole line
    assert "tiếng" not in GLASS_TAG_TEXT.lower() and GLASS_TAG_TEXT.startswith("glass_tag ")
