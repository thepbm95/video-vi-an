"""Soft warnings (never blocking, never edited): the same transition more than twice in a row,
more than 60% of single-scene clips moving, and a legacy-format video longer than 35 s. They join
the other guideline warnings."""

from collections.abc import Callable
from typing import Any

from tests.helpers.planning import BRAND_PLAN, FOOD_PLAN, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, make_effect_draft, verified_checker

from vian_studio.domain.enums import ContentPillar
from vian_studio.planning.schemas import PlanningContext, TimelineDraft, timeline_warnings

SCENES = make_bounds(40, length_ms=6000)
Edit = Callable[[dict[str, Any]], None]


def ctx() -> PlanningContext:
    return PlanningContext(
        pillar="food_craving",
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format="fast_montage",
    )


def fast(*changes: tuple[int, dict[str, Any]]) -> TimelineDraft:
    """A fast_montage answer (16 one-scene clips of 1 s) with `changes` on the given clips."""

    def edit(raw: dict[str, Any]) -> None:
        clips = raw["timeline"]["tracks"]["video"]
        for index, update in changes:
            clips[index].update(update)

    return make_effect_draft(SCENES, edit, video_format="fast_montage")


def repeats(draft: TimelineDraft) -> list[str]:
    return [w for w in timeline_warnings(draft.timeline, ctx()) if "in a row" in w]


def share(draft: TimelineDraft) -> list[str]:
    return [w for w in timeline_warnings(draft.timeline, ctx()) if "have a motion" in w]


# ------------------------------------------------------------------ the same transition in a row
def slides(*indexes: int) -> tuple[tuple[int, dict[str, Any]], ...]:
    return tuple((i, {"transition_out": "slide_right"}) for i in indexes)


def test_two_of_the_same_transition_in_a_row_is_fine() -> None:
    assert repeats(fast(*slides(0, 1))) == []


def test_three_of_the_same_transition_in_a_row_is_warned_once() -> None:
    assert len(repeats(fast(*slides(0, 1, 2)))) == 1


def test_a_longer_run_is_still_one_warning() -> None:
    assert len(repeats(fast(*slides(0, 1, 2, 3)))) == 1


def test_a_different_transition_breaks_the_run() -> None:
    draft = fast(*slides(0, 1, 3, 4), (2, {"transition_out": "slide_up"}))
    assert repeats(draft) == []


def test_the_last_clip_has_no_transition_after_it_to_count() -> None:
    # Clips 13 and 14 make a run of two; clip 15 (the last) is not counted.
    assert repeats(fast(*slides(13, 14, 15))) == []


def test_cuts_never_make_a_run() -> None:
    assert repeats(fast()) == []


# ------------------------------------------------------------------ motion on too many clips
def moving(*indexes: int) -> tuple[tuple[int, dict[str, Any]], ...]:
    return tuple((i, {"motion": "push_in"}) for i in indexes)


def test_motion_on_sixty_percent_of_the_one_scene_clips_is_fine() -> None:
    # 9 of 16 is 56%: under the 60% guideline.
    assert share(fast(*moving(*range(1, 10)))) == []


def test_motion_on_more_than_sixty_percent_is_warned() -> None:
    # 10 of 16 is 62%: over the guideline.
    assert len(share(fast(*moving(*range(1, 11))))) == 1


def test_the_motion_share_is_not_warned_on_a_plain_timeline() -> None:
    assert share(fast()) == []


# ------------------------------------------------------------------ a legacy video over 35 s
def legacy_ctx(video_format: str) -> PlanningContext:
    return PlanningContext(
        pillar=ContentPillar.FOOD_CRAVING.value,
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format=video_format,
    )


def with_plan(video_format: str, extra_ms: tuple[int, ...]) -> TimelineDraft:
    """A legacy answer of 28 s plus `extra_ms` more clips (a food or table clip each), its last
    beat kept (interaction for story, resolution for space)."""
    if video_format == "story":
        plan = (*FOOD_PLAN[:-1], *(("food", ms) for ms in extra_ms), FOOD_PLAN[-1])
    else:
        plan = (*BRAND_PLAN[:-1], *(("table", ms) for ms in extra_ms), BRAND_PLAN[-1])
    pillar = "brand_story" if video_format == "space" else "food_craving"
    return make_effect_draft(
        SCENES, lambda raw: None, video_format=video_format, pillar=pillar, plan=plan
    )


def too_long(draft: TimelineDraft, video_format: str) -> list[str]:
    return [w for w in timeline_warnings(draft.timeline, legacy_ctx(video_format)) if "35 s" in w]


def test_a_legacy_video_of_forty_seconds_gets_one_length_warning() -> None:
    draft = with_plan("story", (5000, 5000, 2000))
    assert draft.timeline.duration_ms == 40_000
    warnings = too_long(draft, "story")
    assert len(warnings) == 1
    assert "40000 ms" in warnings[0]


def test_a_legacy_video_of_thirty_seconds_gets_no_length_warning() -> None:
    assert too_long(with_plan("story", (2000,)), "story") == []


def test_a_legacy_video_of_exactly_thirty_five_seconds_gets_no_length_warning() -> None:
    assert too_long(with_plan("story", (5000, 2000)), "story") == []


def test_the_space_format_gets_the_same_length_warning() -> None:
    draft = with_plan("space", (5000, 5000, 2000))
    assert draft.timeline.duration_ms == 40_000
    assert len(too_long(draft, "space")) == 1


def test_a_format_with_a_hard_range_gets_no_length_warning() -> None:
    # fast_montage is not legacy: the same 40 s stretched over its 16 clips is not warned here.
    draft = fast()
    stretched = draft.timeline.model_copy(
        update={
            "tracks": draft.timeline.tracks.model_copy(
                update={
                    "video": [
                        clip.model_copy(update={"source_out_ms": clip.source_in_ms + 2500})
                        for clip in draft.timeline.tracks.video
                    ]
                }
            )
        }
    )
    assert stretched.duration_ms == 40_000
    assert [w for w in timeline_warnings(stretched, ctx()) if "35 s" in w] == []
