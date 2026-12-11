"""House rules for the five new effects (plan 2026-11-11, H1): the freeze-and-push cap, the marker
and punch text rules, and the numerals a Top 3 video gets from its item beats (apply_numerals).
Each fix code has its own test; nothing here rejects an answer."""

from typing import Any

from tests.helpers.planning import dish_claims
from tests.helpers.timelines import make_effect_draft
from tests.unit.planning.test_house_rules import (
    FAST_FIRST_MOVES,
    FIRST_MOVES,
    HOOK,
    SCENES,
    Edit,
    body,
    both,
    in_format,
    panels,
    readable,
    run,
    story,
    tune,
    with_texts,
)

from vian_studio.planning.effects import apply_house_rules, apply_numerals
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import Timeline, TimelineDraft

CLAIMS = dish_claims(
    [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
)


def top3(edit: Edit) -> TimelineDraft:
    return make_effect_draft(SCENES, readable(edit), video_format="top3", claims=CLAIMS)


def freeze(index: int) -> tuple[int, dict[str, Any]]:
    return (index, {"motion": "freeze_push"})


def numerals(timeline: Timeline) -> list[int | None]:
    return [clip.numeral for clip in timeline.tracks.video]


def with_numeral(timeline: Timeline, index: int, value: int | None) -> Timeline:
    clips = list(timeline.tracks.video)
    clips[index] = clips[index].model_copy(update={"numeral": value})
    tracks = timeline.tracks.model_copy(update={"video": clips})
    return timeline.model_copy(update={"tracks": tracks})


def texts(timeline: Timeline) -> list[tuple[str, str | None]]:
    return [(overlay.animation, overlay.highlight_text) for overlay in timeline.tracks.text]


def marker_text(text: str, start: int, end: int, phrase: str | None) -> dict[str, Any]:
    extra: dict[str, Any] = {"animation": "marker"}
    if phrase is not None:
        extra["highlight_text"] = phrase
    return body(text, start, end, **extra)


# ------------------------------------------------------------------ freeze and push: one per video
# Story clips start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms (clip 0 keeps zoom_in).
def test_a_second_freeze_push_is_removed_by_the_cap() -> None:
    draft = story(tune(FIRST_MOVES, freeze(1), freeze(3)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["freeze_push_removed:clip_3"]
    assert [clip.motion for clip in timeline.tracks.video][1] == "freeze_push"
    assert timeline.tracks.video[3].motion == "none"


def test_a_freeze_push_too_close_to_a_bw_reveal_is_stripped_as_too_close() -> None:
    # bw reveal at 2000 ms; the freeze at 6000 ms is 4 s later (under the 5 s gap).
    draft = story(tune(FIRST_MOVES, (1, {"look": "bw_reveal"}), freeze(2)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[2].motion == "none"
    assert timeline.tracks.video[1].look == "bw_reveal"


def test_a_too_close_freeze_does_not_use_the_cap_slot() -> None:
    # Kept at 2000 ms; 6000 ms is too close (stripped, no slot); 16000 ms is 14 s after the kept
    # one, so only the cap applies and it is removed.
    draft = story(tune(FIRST_MOVES, freeze(1), freeze(2), freeze(4)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2", "freeze_push_removed:clip_4"]
    assert [clip.motion for clip in timeline.tracks.video][1] == "freeze_push"


def test_one_freeze_push_alone_comes_back_as_the_same_timeline() -> None:
    draft = story(tune(FIRST_MOVES, freeze(1)))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline is draft.timeline


# ------------------------------------------------------------------ speed_ramp, boomerang
def ramp(index: int) -> tuple[int, dict[str, Any]]:
    return (index, {"motion": "speed_ramp"})


def swing(index: int) -> tuple[int, dict[str, Any]]:
    return (index, {"motion": "boomerang"})


def kitchen(*changes: tuple[int, dict[str, Any]]) -> TimelineDraft:
    # kitchen clips start at 0, 2000, 4500, 7000, 9500, 12000, 14000 ms (clip 0 keeps push_in)
    return in_format("kitchen", tune(FAST_FIRST_MOVES, *changes))


def test_a_second_speed_ramp_is_removed_by_the_cap() -> None:
    draft = story(tune(FIRST_MOVES, ramp(1), ramp(4)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["speed_ramp_removed:clip_4"]
    assert [clip.motion for clip in timeline.tracks.video][1] == "speed_ramp"
    assert timeline.tracks.video[4].motion == "none"


def test_a_second_boomerang_is_removed_by_the_cap() -> None:
    timeline, fixes = run(kitchen(swing(1), swing(5)), "kitchen")
    assert fixes == ["boomerang_removed:clip_5"]
    assert timeline.tracks.video[1].motion == "boomerang"
    assert timeline.tracks.video[5].motion == "none"


def test_one_speed_ramp_and_one_boomerang_far_apart_are_both_kept() -> None:
    draft = kitchen(ramp(1), swing(5))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["kitchen"])
    assert fixes == []
    assert timeline is draft.timeline


def test_a_boomerang_right_after_a_speed_ramp_is_stripped_as_too_close() -> None:
    # speed_ramp at 2000 ms, boomerang at 4500 ms: 2.5 s later, under the 5 s gap
    timeline, fixes = run(kitchen(ramp(1), swing(2)), "kitchen")
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[1].motion == "speed_ramp"
    assert timeline.tracks.video[2].motion == "none"


def test_a_speed_ramp_too_close_to_a_bw_reveal_is_stripped_as_too_close() -> None:
    draft = story(tune(FIRST_MOVES, (1, {"look": "bw_reveal"}), ramp(2)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[2].motion == "none"


def test_a_too_close_speed_ramp_does_not_use_the_cap_slot() -> None:
    draft = story(tune(FIRST_MOVES, ramp(1), ramp(2), ramp(4)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2", "speed_ramp_removed:clip_4"]
    assert [clip.motion for clip in timeline.tracks.video][1] == "speed_ramp"


def test_one_speed_ramp_alone_comes_back_as_the_same_timeline() -> None:
    draft = story(tune(FIRST_MOVES, ramp(1)))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline is draft.timeline


# ------------------------------------------------------------------ shutter
def shot(index: int) -> tuple[int, dict[str, Any]]:
    return (index, {"motion": "shutter"})


def test_a_second_shutter_is_removed_by_the_cap() -> None:
    draft = story(tune(FIRST_MOVES, shot(1), shot(4)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["shutter_removed:clip_4"]
    assert timeline.tracks.video[1].motion == "shutter"
    assert timeline.tracks.video[4].motion == "none"


def test_a_shutter_right_after_a_speed_ramp_is_stripped_as_too_close() -> None:
    draft = story(tune(FIRST_MOVES, ramp(1), shot(2)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[1].motion == "speed_ramp"
    assert timeline.tracks.video[2].motion == "none"


def test_a_too_close_shutter_does_not_use_the_cap_slot() -> None:
    draft = story(tune(FIRST_MOVES, shot(1), shot(2), shot(4)))
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2", "shutter_removed:clip_4"]
    assert timeline.tracks.video[1].motion == "shutter"


def test_one_shutter_alone_comes_back_as_the_same_timeline() -> None:
    draft = story(tune(FIRST_MOVES, shot(1)))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline is draft.timeline


def test_rack_focus_and_letterbox_are_not_big_effects() -> None:
    draft = story(tune(FIRST_MOVES, (1, {"motion": "rack_focus"}), (2, {"motion": "letterbox"})))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline is draft.timeline
    assert [clip.motion for clip in timeline.tracks.video][1:3] == ["rack_focus", "letterbox"]


def test_a_rack_focus_next_to_a_shutter_is_kept() -> None:
    draft = story(tune(FIRST_MOVES, shot(1), (2, {"motion": "rack_focus"})))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert fixes == []
    assert timeline.tracks.video[2].motion == "rack_focus"


# ------------------------------------------------------------------ marker: two per video
def three_markers(third_phrase: str) -> Edit:
    return with_texts(
        marker_text("Phở bò tái", 4000, 6000, "Phở bò"),
        marker_text("Bún chả Hà Nội", 7000, 9000, "Bún chả"),
        marker_text("Cơm tấm sườn", 10000, 12000, third_phrase),
    )


def test_a_third_marker_becomes_a_highlight_with_the_same_phrase() -> None:
    draft = story(both(tune(FIRST_MOVES), three_markers("Cơm tấm")))
    timeline, fixes = run(draft, "story")
    assert fixes == ["marker_softened:overlay_3"]
    assert texts(timeline)[1:] == [
        ("marker", "Phở bò"),
        ("marker", "Bún chả"),
        ("highlight", "Cơm tấm"),
    ]


def test_a_third_marker_whose_phrase_is_not_in_the_text_becomes_pop() -> None:
    # A highlight must quote its text, so a marker that cannot be a highlight is drawn as pop.
    draft = story(both(tune(FIRST_MOVES), three_markers("Chả giò")))
    timeline, fixes = run(draft, "story")
    assert fixes == ["marker_softened:overlay_3"]
    assert texts(timeline)[3] == ("pop", None)


def test_a_marker_without_a_phrase_becomes_pop() -> None:
    draft = story(both(tune(FIRST_MOVES), with_texts(marker_text("Phở bò tái", 4000, 6000, None))))
    timeline, fixes = run(draft, "story")
    assert fixes == ["marker_without_phrase:overlay_1"]
    assert texts(timeline)[1] == ("pop", None)


def test_a_marker_without_a_phrase_in_kitchen_becomes_none_because_kitchen_has_no_pop() -> None:
    draft = in_format(
        "kitchen",
        both(tune(FAST_FIRST_MOVES), with_texts(marker_text("Phở bò tái", 4000, 6000, None))),
    )
    timeline, fixes = run(draft, "kitchen")
    assert fixes == ["marker_without_phrase:overlay_1"]
    assert texts(timeline)[1] == ("none", None)


def test_a_marker_within_the_cap_keeps_a_phrase_that_is_not_in_the_text() -> None:
    # A marker is not checked against its text (the renderer falls back to plain words).
    draft = story(
        both(tune(FIRST_MOVES), with_texts(marker_text("Phở bò tái", 4000, 6000, "Cơm tấm")))
    )
    timeline, fixes = run(draft, "story")
    assert fixes == []
    assert texts(timeline)[1] == ("marker", "Cơm tấm")


def test_two_markers_are_left_alone() -> None:
    draft = story(
        both(
            tune(FIRST_MOVES),
            with_texts(
                marker_text("Phở bò tái", 4000, 6000, "Phở bò"),
                marker_text("Bún chả Hà Nội", 7000, 9000, "Bún chả"),
            ),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == []
    assert timeline.tracks.text[1].animation == "marker"


# ------------------------------------------------------------------ punch: only the opening hook
def test_a_punch_on_a_body_text_becomes_pop() -> None:
    draft = story(
        both(tune(FIRST_MOVES), with_texts(body("Món này ngon quá", 4000, 6000, animation="punch")))
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["punch_moved:overlay_1"]
    assert timeline.tracks.text[1].animation == "pop"


def test_a_punch_on_a_body_text_in_kitchen_becomes_none_because_kitchen_has_no_pop_or_fade() -> (
    None
):
    draft = in_format(
        "kitchen",
        both(
            tune(FAST_FIRST_MOVES),
            with_texts(body("Món này ngon quá", 4000, 6000, animation="punch")),
        ),
    )
    timeline, fixes = run(draft, "kitchen")
    assert fixes == ["punch_moved:overlay_1"]
    assert timeline.tracks.text[1].animation == "none"


def test_a_punch_on_the_opening_hook_is_kept_and_the_first_clip_is_not_pulled() -> None:
    def hook_punch(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["text"][0]["animation"] = "punch"

    draft = story(hook_punch)
    timeline, fixes = run(draft, "story")
    assert fixes == []
    assert timeline.tracks.text[0].animation == "punch"
    assert timeline.tracks.video[0].motion == "none"


def test_a_punch_on_a_second_hook_is_moved_and_the_first_clip_gets_its_motion() -> None:
    # Only the opening hook (0 ms) may punch; a later hook_primary is drawn as pop.
    def second_hook(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["text"].append(
            {
                "text": HOOK,
                "start_ms": 4000,
                "end_ms": 7000,
                "style": "hook_primary",
                "animation": "punch",
            }
        )

    draft = story(second_hook)
    timeline, fixes = run(draft, "story")
    assert fixes == ["first_clip_motion:clip_0", "punch_moved:overlay_2"]
    assert timeline.tracks.text[2].animation == "pop"
    assert timeline.tracks.video[0].motion == "zoom_in"


# ------------------------------------------------------------------ idempotent
def test_running_the_house_rules_twice_gives_the_same_timeline() -> None:
    draft = story(both(tune(FIRST_MOVES, freeze(1), freeze(3)), three_markers("Cơm tấm")))
    once, first_fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    twice, second_fixes = apply_house_rules(once, FORMATS["story"])
    assert first_fixes
    assert twice is once
    assert second_fixes == []


# ------------------------------------------------------------------ numerals: Top 3 item beats
def test_three_items_get_the_numerals_1_2_3_on_their_first_single_clip() -> None:
    draft = top3(tune(FIRST_MOVES))
    timeline, fixes = apply_numerals(draft.timeline, draft.beats, FORMATS["top3"])
    assert numerals(timeline) == [None, 1, None, 2, None, 3, None]
    assert fixes == ["numeral_added:clip_1", "numeral_added:clip_3", "numeral_added:clip_5"]


def test_a_collage_first_clip_moves_the_numeral_to_the_next_single_clip() -> None:
    draft = top3(
        tune((1, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=2500)}))
    )
    timeline, fixes = apply_numerals(draft.timeline, draft.beats, FORMATS["top3"])
    assert numerals(timeline)[1] is None and numerals(timeline)[2] == 1
    assert fixes[0] == "numeral_added:clip_2"


def test_an_item_without_a_single_clip_is_skipped_and_the_next_item_keeps_its_number() -> None:
    draft = top3(tune(FIRST_MOVES))
    beats = [
        beat.model_copy(update={"scene_ids": ["scene-404"]})
        if beat.role == "item" and beat.start_ms == 2000
        else beat
        for beat in draft.beats
    ]
    timeline, fixes = apply_numerals(draft.timeline, beats, FORMATS["top3"])
    assert numerals(timeline) == [None, None, None, 2, None, 3, None]
    assert fixes == ["numeral_skipped:item_1", "numeral_added:clip_3", "numeral_added:clip_5"]


def test_a_numeral_on_a_format_without_numerals_is_removed() -> None:
    draft = story(tune(FIRST_MOVES))
    timeline = with_numeral(draft.timeline, 0, 2)
    result, fixes = apply_numerals(timeline, draft.beats, FORMATS["story"])
    assert fixes == ["numeral_removed:clip_0"]
    assert numerals(result)[0] is None


def test_a_story_without_numerals_comes_back_as_the_same_timeline() -> None:
    draft = story(tune(FIRST_MOVES))
    timeline, fixes = apply_numerals(draft.timeline, draft.beats, FORMATS["story"])
    assert fixes == []
    assert timeline is draft.timeline


def test_running_the_numerals_twice_gives_the_same_timeline() -> None:
    draft = top3(tune(FIRST_MOVES))
    once, first_fixes = apply_numerals(draft.timeline, draft.beats, FORMATS["top3"])
    twice, second_fixes = apply_numerals(once, draft.beats, FORMATS["top3"])
    assert first_fixes and twice is once
    assert second_fixes == []


def test_a_numeral_is_dumped_only_where_it_is_set() -> None:
    draft = top3(tune(FIRST_MOVES))
    timeline, _ = apply_numerals(draft.timeline, draft.beats, FORMATS["top3"])
    dumped = timeline.model_dump(mode="json")["tracks"]["video"]
    assert "numeral" not in dumped[0]
    assert dumped[1]["numeral"] == 1
