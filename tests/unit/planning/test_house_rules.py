"""House rules (quy chuẩn đợt 1): the editing limits the planner is only asked to keep are
enforced after its answer is valid. Each trim is recorded in `fixes`; nothing is rejected."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any, get_args

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, make_effect_draft, verified_checker

from vian_studio.intelligence.text import tokens
from vian_studio.planning.effects import (
    MAX_STRONG_TRANSITIONS,
    SOFT_TRANSITIONS,
    apply_house_rules,
    reading_ms,
)
from vian_studio.planning.formats import FORMATS, Transition, VideoFormat, effective_position
from vian_studio.planning.schemas import (
    PlanningContext,
    Timeline,
    TimelineDraft,
    timeline_warnings,
    validate_output,
)

SCENES = make_bounds(40, length_ms=6000)
Edit = Callable[[dict[str, Any]], None]


def ctx(video_format: str, pillar: str) -> PlanningContext:
    return PlanningContext(
        pillar=pillar,
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format=video_format,
    )


def tune(*changes: tuple[int, dict[str, Any]]) -> Edit:
    """Edit = set these keys on the raw clips at these indexes (Claude's raw answer)."""

    def edit(raw: dict[str, Any]) -> None:
        clips = raw["timeline"]["tracks"]["video"]
        for index, update in changes:
            clips[index].update(update)

    return edit


def panels(*scene_ids: str, length: int) -> list[dict[str, Any]]:
    """Panels that last as long as their clip (both start at the scenes' first frame)."""
    return [
        {"scene_id": s, "source_in_ms": 10_000, "source_out_ms": 10_000 + length} for s in scene_ids
    ]


def readable(edit: Edit) -> Edit:
    """`edit`, plus texts that already take as long to read as they last (a 9-word hook for 3 s,
    a 4-word cta for 3 s): the house rules would lengthen shorter ones, which these fixtures
    are not about."""

    def apply(raw: dict[str, Any]) -> None:
        clips = raw["timeline"]["tracks"]["video"]
        total = sum(clip["source_out_ms"] - clip["source_in_ms"] for clip in clips)
        raw["timeline"]["tracks"]["text"] = [
            {"text": HOOK, "start_ms": 0, "end_ms": 3000, "style": "hook_primary"},
            {"text": CTA, "start_ms": total - 3000, "end_ms": total, "style": "cta"},
        ]
        edit(raw)  # after the defaults: a test's own texts win

    return apply


HOOK = "Mâm cơm này khiến bạn muốn tan làm sớm"
CTA = "Bạn chọn món nào?"


def story(edit: Edit) -> TimelineDraft:
    return make_effect_draft(SCENES, readable(edit), video_format="story")


def fast(edit: Edit) -> TimelineDraft:
    return make_effect_draft(SCENES, readable(edit), video_format="fast_montage")


def revalidated(draft: TimelineDraft, timeline: Timeline, video_format: str) -> TimelineDraft:
    """The whole answer rebuilt from the fixed timeline must still pass the schema."""
    data = draft.model_copy(update={"timeline": timeline}).model_dump(mode="json")
    return validate_output(TimelineDraft, data, ctx(video_format, draft.timeline.pillar))


def run(draft: TimelineDraft, video_format: str) -> tuple[Timeline, list[str]]:
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS[video_format])
    revalidated(draft, timeline, video_format)  # the fixed answer still passes the schema
    return timeline, fixes


def motions(timeline: Timeline) -> list[str]:
    return [clip.motion for clip in timeline.tracks.video]


# A story draft's clip 0 (the hook) moves, so R6 stays out of the way of the rules under test.
FIRST_MOVES = (0, {"motion": "zoom_in"})
# A fast_montage clip 0 moves, for the same reason.
FAST_FIRST_MOVES = (0, {"motion": "push_in"})


# ------------------------------------------------------------------ valid answers are untouched
def test_a_valid_timeline_comes_back_unchanged() -> None:
    draft = story(tune(FIRST_MOVES))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline == draft.timeline


def test_a_valid_fast_montage_with_two_spaced_shakes_is_unchanged() -> None:
    draft = fast(tune((0, {"motion": "shake"}), (5, {"motion": "shake"})))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["fast_montage"])
    assert fixes == []
    assert timeline == draft.timeline


# ------------------------------------------------------------------ R1: shake at most twice
def test_r1_keeps_the_first_two_shakes_and_removes_the_rest() -> None:
    # Shakes at 0, 5, 10 and 15 s: 5 s apart is enough for R4, so only R1 trims.
    draft = fast(tune(*((i, {"motion": "shake"}) for i in (0, 5, 10, 15))))
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["shake_removed:clip_10", "shake_removed:clip_15"]
    assert motions(timeline)[0] == "shake" and motions(timeline)[5] == "shake"
    assert motions(timeline)[10] == "none" and motions(timeline)[15] == "none"


# ------------------------------------------------------------------ R2: one bw reveal
def test_r2_keeps_the_first_black_and_white_reveal_only() -> None:
    draft = fast(tune(FAST_FIRST_MOVES, (2, {"look": "bw_reveal"}), (9, {"look": "bw_reveal"})))
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["bw_reveal_removed:clip_9"]
    looks = [clip.look for clip in timeline.tracks.video]
    assert looks[2] == "bw_reveal"
    assert looks[9] == "none"


# ------------------------------------------------------------------ R3: one polaroid
def test_r3_keeps_the_first_polaroid_and_turns_the_second_into_one_scene() -> None:
    # Clips 1 (at 2 s) and 3 (at 11 s) are 9 s apart, so only R3 applies.
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=4000)}),
            (3, {"layout": "polaroid", "panels": panels("scene-22", "scene-23", length=5000)}),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["polaroid_removed:clip_3"]
    kept, trimmed = timeline.tracks.video[1], timeline.tracks.video[3]
    assert kept.layout == "polaroid" and len(kept.panels) == 2
    assert trimmed.layout == "single" and trimmed.panels == [] and trimmed.label is None


# ------------------------------------------------------------------ R4: big effects 5 s apart
def test_r4_removes_a_shake_that_comes_3_seconds_after_another() -> None:
    draft = fast(tune((0, {"motion": "shake"}), (3, {"motion": "shake"})))
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["big_effect_too_close:clip_3"]
    assert motions(timeline)[0] == "shake"
    assert motions(timeline)[3] == "none"


def test_r4_keeps_both_shakes_6_seconds_apart() -> None:
    draft = fast(tune((0, {"motion": "shake"}), (6, {"motion": "shake"})))
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == []
    assert motions(timeline)[0] == "shake" and motions(timeline)[6] == "shake"


def test_r4_strips_a_collage_too_close_to_a_black_and_white_reveal() -> None:
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"look": "bw_reveal"}),  # at 2000 ms, the first big effect
            (2, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=5000)}),
        )
    )
    timeline, fixes = run(draft, "story")  # 4000 ms after the bw reveal
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[1].look == "bw_reveal"
    assert timeline.tracks.video[2].layout == "single"
    assert timeline.tracks.video[2].panels == []


def test_a_second_polaroid_too_close_to_the_first_is_logged_once_as_too_close() -> None:
    # Clip 2 is the second polaroid and 4 s after clip 1's collage. Too close comes first, so it
    # is stripped as too close (not as a second polaroid): one entry only.
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=4000)}),
            (2, {"layout": "polaroid", "panels": panels("scene-22", "scene-23", length=5000)}),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[2].layout == "single"


# ------------------------------------------------------------------ R5: last clip is a cut
def test_r5_the_last_clip_ends_with_a_cut() -> None:
    draft = fast(tune(FAST_FIRST_MOVES, (15, {"transition_out": "slide_right"})))
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["last_cut:clip_15"]
    assert timeline.tracks.video[15].transition_out == "cut"


# ------------------------------------------------------------------ R6: the opening moves
def test_r6_gives_a_plain_opening_clip_the_first_gentle_motion() -> None:
    draft = story(tune())
    timeline, fixes = run(draft, "story")
    assert fixes == ["first_clip_motion:clip_0"]
    assert timeline.tracks.video[0].motion == "zoom_in"


def test_r6_never_assigns_a_shake() -> None:
    draft = fast(tune())  # fast_montage allows push_in and shake; the opening gets push_in
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["first_clip_motion:clip_0"]
    assert timeline.tracks.video[0].motion == "push_in"


def test_r6_is_skipped_when_the_format_allows_no_motion() -> None:
    draft = story(tune())
    timeline, fixes = apply_house_rules(
        draft.timeline, replace(FORMATS["story"], motions=frozenset())
    )
    assert fixes == []
    assert timeline == draft.timeline


# ------------------------------------------------------------------ R1-R6 on two kinds of video
def test_top3_collage_and_shake_trims_still_pass_the_schema() -> None:
    # Top 3 (planning/formats.py): a shake at 0 s makes the polaroid at 2 s too close (stripped to
    # one scene); the shake at 11 s is 4.5 s after the kept shake at 6.5 s, so it is too close too.
    claims = dish_claims(
        [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
    )
    draft = make_effect_draft(
        SCENES,
        readable(
            tune(
                (0, {"motion": "shake"}),
                (1, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=2500)}),
                (3, {"motion": "shake"}),
                (5, {"motion": "shake"}),
            )
        ),
        video_format="top3",
        claims=claims,
    )
    timeline, fixes = run(draft, "top3")
    assert fixes == ["big_effect_too_close:clip_1", "big_effect_too_close:clip_5"]
    assert timeline.tracks.video[1].layout == "single"
    assert [clip.motion for clip in timeline.tracks.video] == [
        "shake",
        "none",
        "none",
        "shake",
        "none",
        "none",
        "none",
    ]


# ------------------------------------------------------------------ text: time to read
# Ten words: 3000 ms to read (300 ms a word). Fixed in these tests so the counts are visible.
TEN_WORDS = "Mâm cơm nhà hàng này rất ngon và đáng thử"


def with_texts(*overlays: dict[str, Any]) -> Edit:
    """The hook (it must come first, at 0 ms) and then `overlays`, so they are overlay 1 on."""
    hook = {"text": HOOK, "start_ms": 0, "end_ms": 3000, "style": "hook_primary"}

    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["text"] = [hook, *overlays]

    return edit


def body(text: str, start: int, end: int, **extra: Any) -> dict[str, Any]:
    return {"text": text, "start_ms": start, "end_ms": end, "style": "body", **extra}


def both(*edits: Edit) -> Edit:
    def edit(raw: dict[str, Any]) -> None:
        for step in edits:
            step(raw)

    return edit


def read_warnings(timeline: Timeline) -> list[str]:
    """The warnings about text that is still too brief to read."""
    found = timeline_warnings(timeline, ctx("story", "food_craving"))
    return [w for w in found if "to read" in w]


def test_reading_time_is_300_ms_a_word_and_at_least_one_second() -> None:
    assert len(tokens(TEN_WORDS)) == 10
    assert reading_ms(TEN_WORDS) == 3000
    assert reading_ms("Ăn đi") == 1000  # two words: the one-second floor


def test_ten_words_shown_for_a_second_and_a_half_are_stretched_to_three_seconds() -> None:
    draft = story(both(tune(FIRST_MOVES), with_texts(body(TEN_WORDS, 3100, 4600))))
    timeline, fixes = run(draft, "story")
    assert fixes == ["text_extended:overlay_1"]
    assert (timeline.tracks.text[1].start_ms, timeline.tracks.text[1].end_ms) == (3100, 6100)


def test_a_text_stops_where_the_next_text_in_the_same_place_begins() -> None:
    # The next text starts at 5.2 s: the first stretches up to it and the two keep a 100 ms gap.
    draft = story(
        both(
            tune(FIRST_MOVES),
            with_texts(body(TEN_WORDS, 3100, 4600), body(CTA, 5200, 7200, style="cta")),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["text_extended:overlay_1", "text_overlap_moved:overlay_2"]
    assert timeline.tracks.text[1].end_ms == 5200
    assert timeline.tracks.text[2].start_ms == 5300
    assert len(read_warnings(draft.timeline)) == 1  # the 1.5 s original is short too
    assert len(read_warnings(timeline)) == 1  # 2.1 s after the stretch: still short, so warned


def test_a_text_in_another_place_does_not_overlap_after_the_stretch() -> None:
    blocker = {"text": CTA, "start_ms": 4500, "end_ms": 7000, "style": "cta", "position": "middle"}
    draft = story(both(tune(FIRST_MOVES), with_texts(body(TEN_WORDS, 3100, 4600), blocker)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["text_extended:overlay_1", "text_overlap_moved:overlay_2"]
    assert (timeline.tracks.text[1].start_ms, timeline.tracks.text[1].end_ms) == (3100, 6100)
    assert timeline.tracks.text[2].start_ms == 6200


def test_a_text_at_the_end_stops_at_the_end_of_the_video() -> None:
    draft = story(both(tune(FIRST_MOVES), with_texts(body(TEN_WORDS, 26000, 27000))))
    timeline, fixes = run(draft, "story")  # the video lasts 28 s
    assert fixes == ["text_extended:overlay_1"]
    assert timeline.tracks.text[1].end_ms == 28000


def test_a_text_that_is_long_enough_is_not_touched() -> None:
    draft = story(both(tune(FIRST_MOVES), with_texts(body(TEN_WORDS, 3100, 6600))))
    timeline, fixes = run(draft, "story")
    assert fixes == []
    assert timeline == draft.timeline
    assert read_warnings(draft.timeline) == []


# ------------------------------------------------------------------ one pass: kept effects only
def test_a_too_close_shake_does_not_use_a_slot_or_move_the_window() -> None:
    # Shakes at 0, 3, 6 and 8 s: 3 s and 8 s are too close to a kept shake and are stripped
    # without using a slot; 0 s and 6 s are kept (6 s is 6 s after 0 s, so the window holds).
    draft = fast(
        tune(
            (0, {"motion": "shake"}),
            (3, {"motion": "shake"}),
            (6, {"motion": "shake"}),
            (8, {"motion": "shake"}),
        )
    )
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["big_effect_too_close:clip_3", "big_effect_too_close:clip_8"]
    assert motions(timeline)[0] == "shake" and motions(timeline)[6] == "shake"
    assert motions(timeline)[3] == "none" and motions(timeline)[8] == "none"


def test_a_third_shake_spaced_from_the_kept_ones_is_removed_by_the_cap() -> None:
    draft = fast(
        tune((0, {"motion": "shake"}), (6, {"motion": "shake"}), (12, {"motion": "shake"}))
    )
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == ["shake_removed:clip_12"]
    assert motions(timeline)[0] == "shake" and motions(timeline)[6] == "shake"
    assert motions(timeline)[12] == "none"


def test_a_shake_too_close_to_a_kept_polaroid_is_stripped() -> None:
    # Top 3: the polaroid opens the video (0 s, kept); the shake at 2 s is too close to it.
    claims = dish_claims(
        [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
    )
    draft = make_effect_draft(
        SCENES,
        readable(
            tune(
                (0, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=2000)}),
                (1, {"motion": "shake"}),
            )
        ),
        video_format="top3",
        claims=claims,
    )
    timeline, fixes = run(draft, "top3")
    assert fixes == ["big_effect_too_close:clip_1"]
    assert timeline.tracks.video[0].layout == "polaroid"
    assert timeline.tracks.video[1].motion == "none"


# ------------------------------------------------------------------ at most two strong transitions
def in_format(key: str, edit: Edit) -> TimelineDraft:
    return make_effect_draft(SCENES, readable(edit), video_format=key)


def slow(*transitions: str) -> TimelineDraft:
    """slow_closeup (6 clips; dissolve allowed) with a zoom on the opening clip and clip i's
    transition_out = transitions[i]."""
    changes = [(0, {"motion": "zoom_in"})]
    changes += [(i, {"transition_out": kind}) for i, kind in enumerate(transitions)]
    return in_format("slow_closeup", tune(*changes))


def top3_with(*transitions: str) -> TimelineDraft:
    """top3 (7 clips; no dissolve) with the same kind of transition changes."""
    claims = dish_claims(
        [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
    )
    changes = [(0, {"motion": "zoom_in"})]
    changes += [(i, {"transition_out": kind}) for i, kind in enumerate(transitions)]
    return make_effect_draft(SCENES, readable(tune(*changes)), video_format="top3", claims=claims)


def softening(fixes: list[str]) -> list[str]:
    """The strong-transition fixes among `fixes`: these tests are about them. A text the fixture
    starts at a clip's first frame may also be moved past the change into it (K2fix-textedge)."""
    return [code for code in fixes if code.startswith("strong_transition_softened")]


def kinds(timeline: Timeline) -> list[str]:
    return [clip.transition_out for clip in timeline.tracks.video]


def test_the_soft_transitions_are_the_five_named_in_the_plan() -> None:
    assert SOFT_TRANSITIONS == ("cut", "match_cut", "dissolve", "fade_black", "blur")
    assert MAX_STRONG_TRANSITIONS == 2
    assert set(SOFT_TRANSITIONS) <= set(get_args(Transition))


def test_five_strong_transitions_where_dissolve_is_allowed_soften_the_last_three() -> None:
    draft = slow("circle_open", "fade_white", "circle_open", "fade_white", "circle_open", "cut")
    timeline, fixes = run(draft, "slow_closeup")
    assert softening(fixes) == [
        "strong_transition_softened:clip_2",
        "strong_transition_softened:clip_3",
        "strong_transition_softened:clip_4",
    ]
    assert kinds(timeline) == [
        "circle_open",
        "fade_white",
        "dissolve",
        "dissolve",
        "dissolve",
        "cut",
    ]


def test_five_strong_transitions_where_dissolve_is_not_allowed_become_cuts() -> None:
    draft = top3_with("slide_right", "slide_up", "zoom", "wipe_left", "radial", "cut", "cut")
    timeline, fixes = run(draft, "top3")
    assert fixes == [
        "strong_transition_softened:clip_2",
        "strong_transition_softened:clip_3",
        "strong_transition_softened:clip_4",
    ]
    assert kinds(timeline) == ["slide_right", "slide_up", "cut", "cut", "cut", "cut", "cut"]


def test_two_strong_transitions_are_left_alone() -> None:
    draft = slow("circle_open", "cut", "fade_white", "dissolve", "cut", "cut")
    timeline, fixes = run(draft, "slow_closeup")
    assert fixes == []
    assert timeline == draft.timeline


def test_soft_transitions_never_count_toward_the_two() -> None:
    # Four soft ones and two strong ones among the clips that have a transition after them.
    draft = slow("dissolve", "fade_black", "circle_open", "blur", "fade_white", "cut")
    _, fixes = run(draft, "slow_closeup")
    assert softening(fixes) == []


def test_the_last_clips_transition_is_not_counted_and_r5_handles_it() -> None:
    draft = slow("circle_open", "fade_white", "dissolve", "blur", "cut", "circle_open")
    timeline, fixes = run(draft, "slow_closeup")
    assert fixes == ["last_cut:clip_5"]
    assert kinds(timeline)[-1] == "cut"


def test_a_transition_the_person_just_set_is_kept_and_another_strong_one_is_lowered() -> None:
    # strong at 0 and 1; the person sets 4: the one farthest from it (0) is the one lowered
    draft = slow("circle_open", "fade_white", "cut", "cut", "lens_warp", "cut")
    timeline, fixes = apply_house_rules(
        draft.timeline, FORMATS["slow_closeup"], keep_strong=frozenset({4})
    )
    assert softening(fixes) == ["strong_transition_softened:clip_0"]
    assert kinds(timeline) == ["dissolve", "fade_white", "cut", "cut", "lens_warp", "cut"]


def test_a_tie_in_distance_lowers_the_later_other_one() -> None:
    draft = slow("circle_open", "cut", "lens_warp", "cut", "fade_white", "cut")
    timeline, fixes = apply_house_rules(
        draft.timeline, FORMATS["slow_closeup"], keep_strong=frozenset({2})
    )
    assert softening(fixes) == ["strong_transition_softened:clip_4"]
    assert kinds(timeline)[:5] == ["circle_open", "cut", "lens_warp", "cut", "dissolve"]


def test_more_than_two_just_set_keep_the_first_two_in_time_order() -> None:
    draft = slow("circle_open", "fade_white", "lens_warp", "cut", "cut", "cut")
    timeline, fixes = apply_house_rules(
        draft.timeline, FORMATS["slow_closeup"], keep_strong=frozenset({0, 1, 2})
    )
    assert fixes == ["strong_transition_softened:clip_2"]
    assert kinds(timeline)[:3] == ["circle_open", "fade_white", "dissolve"]


def test_a_kept_transition_that_is_soft_or_the_last_clip_changes_nothing() -> None:
    draft = slow("circle_open", "fade_white", "lens_warp", "cut", "cut", "cut")
    timeline, fixes = apply_house_rules(
        draft.timeline, FORMATS["slow_closeup"], keep_strong=frozenset({3, 5})
    )  # soft / last: not strong clips with a transition, so the usual order decides
    assert fixes == ["strong_transition_softened:clip_2"]
    assert kinds(timeline)[:3] == ["circle_open", "fade_white", "dissolve"]


def test_without_a_kept_transition_the_order_in_time_decides_as_before() -> None:
    draft = slow("circle_open", "fade_white", "circle_open", "fade_white", "circle_open", "cut")
    with_empty, fixes_empty = apply_house_rules(
        draft.timeline, FORMATS["slow_closeup"], keep_strong=frozenset()
    )
    plain, fixes = apply_house_rules(draft.timeline, FORMATS["slow_closeup"])
    assert (with_empty, fixes_empty) == (plain, fixes)


# ------------------------------------------------------------------ texts that overlap
OVERLAP_BODY = "Món này ngon quá"  # 4 words: 1200 ms to read
LONG_BODY = "Món này ngon quá, ai cũng muốn thử"  # 8 words: 2400 ms to read
# The opening clip moves (R6 would add a fix to the codes under test otherwise).
MOVES_FIRST = tune(FIRST_MOVES)


def space(edit: Edit) -> TimelineDraft:
    return make_effect_draft(SCENES, readable(edit), video_format="space", pillar="brand_story")


def same_place_overlaps(timeline: Timeline, fmt: VideoFormat) -> list[tuple[int, int]]:
    """Pairs of text overlays drawn in the same place at the same time."""
    found: list[tuple[int, int]] = []
    overlays = timeline.tracks.text
    for i, first in enumerate(overlays):
        for j in range(i + 1, len(overlays)):
            second = overlays[j]
            same = effective_position(first.style, first.position, fmt) == effective_position(
                second.style, second.position, fmt
            )
            if same and first.start_ms < second.end_ms and second.start_ms < first.end_ms:
                found.append((i, j))
    return found


def spans(timeline: Timeline) -> list[tuple[int, int]]:
    return [(overlay.start_ms, overlay.end_ms) for overlay in timeline.tracks.text]


@pytest.mark.parametrize(
    ("make", "key", "first_motion"),
    [(story, "story", "zoom_in"), (space, "space", "pan_left")],
    ids=["story", "space"],
)
def test_two_texts_at_the_same_place_that_overlap_end_before_the_later_one_starts(
    make: Callable[[Edit], TimelineDraft], key: str, first_motion: str
) -> None:
    moves = tune((0, {"motion": first_motion}))  # a motion the format allows
    draft = make(
        both(with_texts(body(OVERLAP_BODY, 3100, 6100), body(OVERLAP_BODY, 5100, 8100)), moves)
    )
    timeline, fixes = run(draft, key)
    assert spans(timeline)[1:] == [(3100, 5000), (5100, 8100)]
    assert fixes == ["text_overlap_trimmed:overlay_1"]


def test_texts_at_different_places_that_overlap_in_time_are_separated() -> None:
    draft = story(
        both(
            with_texts(
                body(OVERLAP_BODY, 3100, 6100),
                body(OVERLAP_BODY, 5100, 8100, position="middle"),
            ),
            MOVES_FIRST,
        )
    )
    timeline, fixes = run(draft, "story")
    assert spans(timeline)[1:] == [(3100, 5000), (5100, 8100)]
    assert fixes == ["text_overlap_trimmed:overlay_1"]


def test_a_chain_of_overlapping_texts_is_trimmed_in_time_order() -> None:
    draft = story(
        both(
            with_texts(
                body(OVERLAP_BODY, 3100, 6100),
                body(OVERLAP_BODY, 5100, 8100),
                body(OVERLAP_BODY, 7100, 10100),
            ),
            MOVES_FIRST,
        )
    )
    timeline, fixes = run(draft, "story")
    assert spans(timeline)[1:] == [(3100, 5000), (5100, 7000), (7100, 10100)]
    assert fixes == ["text_overlap_trimmed:overlay_1", "text_overlap_trimmed:overlay_2"]


def test_texts_that_start_at_the_same_moment_are_separated() -> None:
    draft = story(
        both(
            with_texts(body(OVERLAP_BODY, 4000, 6000), body(OVERLAP_BODY, 4000, 5500)), MOVES_FIRST
        )
    )
    timeline, fixes = run(draft, "story")
    assert spans(timeline)[1:] == [(4000, 6000), (6100, 7300)]
    assert fixes == ["text_overlap_moved:overlay_2"]


def test_texts_that_do_not_overlap_are_returned_unchanged() -> None:
    draft = story(
        both(
            with_texts(body(OVERLAP_BODY, 3100, 5100), body(OVERLAP_BODY, 6100, 8100)), MOVES_FIRST
        )
    )
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline is draft.timeline


def test_a_trimmed_text_is_not_lengthened_back_over_the_next_one() -> None:
    # A is trimmed to 3100-4100; it needs 2400 ms, so the lengthening stage leaves it short and
    # text_timing pushes B to 4200 (100 ms gap). C (short, nothing after it) is still lengthened.
    draft = story(
        both(
            with_texts(
                body(LONG_BODY, 3100, 6100),
                body(OVERLAP_BODY, 4100, 8100),
                body(OVERLAP_BODY, 13100, 13600),
            ),
            MOVES_FIRST,
        )
    )
    timeline, fixes = run(draft, "story")
    assert spans(timeline)[1:] == [(3100, 4100), (4200, 8100), (13100, 14300)]
    assert fixes == [
        "text_overlap_trimmed:overlay_1",
        "text_extended:overlay_3",
        "text_overlap_moved:overlay_2",
    ]
    assert same_place_overlaps(timeline, FORMATS["story"]) == []
    # the trimmed text is still too brief: the existing warning reports it, nothing new is added
    assert [w for w in read_warnings(timeline) if "overlay 1 " in w]
