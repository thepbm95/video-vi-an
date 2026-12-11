"""Where to use a 3D effect on an approved script (phase B, task J3): the pure part.

The AI is asked on its own (its own prompt and budget); what it answers is only a proposal. Every
proposal is checked here against the rules the renderer applies (rendering/threejs/graph.py,
filtergraph.threejs_sites), so staff are never offered a place the effect would be left out."""

import copy
import json
from typing import Any

import pytest
from tests.fakes.claude import FakeClaudeClient, block

from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.prompts import SYSTEM_PROMPT
from vian_studio.planning.suggest_3d import (
    COST_LABEL,
    EFFECT_LABELS,
    EFFECTS,
    MAX_REASON_WORDS,
    MAX_SUGGESTIONS,
    PROMPT_BUDGET,
    SUGGEST_3D_RULE,
    SceneFacts,
    Suggestion3d,
    apply_suggestion,
    build_request,
    filter_answer,
    kind_of,
    refusal,
    remove_suggestion,
    suggest_3d,
)
from vian_studio.rendering.threejs.graph import OVERLAYS_3D, TRANSITIONS_3D

FIRE = {"fire_center": [0.5, 0.5], "fire_span_ms": [100, 3000], "boxes": []}
BOWL = {"boxes": [{"label": "bowl", "box": [0.2, 0.4, 0.8, 0.9], "score": 0.9, "steam_ok": True}]}
POT_UNSURE = {
    "boxes": [{"label": "pot", "box": [0.2, 0.4, 0.8, 0.9], "score": 0.9, "steam_ok": False}]
}
START = 10_000  # where every scene starts in its source


def video(*durations: int, **per_clip: dict[str, Any]) -> list[dict[str, Any]]:
    """Stored clips back to back; `per_clip` is `c<index>={...}` fields to add to that clip."""
    clips: list[dict[str, Any]] = []
    at = 0
    for index, duration in enumerate(durations):
        clip = {
            "scene_id": f"scene-{index}",
            "source_in_ms": START,
            "source_out_ms": START + duration,
            "timeline_in_ms": at,
            "crop_mode": "smart_9_16",
            "transition_out": "cut",
            **per_clip.get(f"c{index}", {}),
        }
        clips.append(clip)
        at += duration
    return clips


def facts(**per_scene: SceneFacts) -> dict[str, SceneFacts]:
    return {f"scene-{key[1:]}": value for key, value in per_scene.items()}


def seen() -> SceneFacts:
    return SceneFacts(start_ms=START)


FIVE = (3000, 4000, 4000, 3000, 3000)


def test_the_effects_are_the_approved_allow_list_and_nothing_else() -> None:
    assert set(EFFECTS) == set(TRANSITIONS_3D) | set(OVERLAYS_3D)
    assert len(EFFECTS) == 9
    assert {kind_of(e) for e in TRANSITIONS_3D} == {"transition_3d"}
    assert {kind_of(e) for e in OVERLAYS_3D} == {"overlay_3d"}
    assert kind_of("ripple") is None
    assert kind_of("") is None


def test_every_effect_has_a_name_staff_may_read_and_the_cost_is_free() -> None:
    assert set(EFFECT_LABELS) == set(EFFECTS)
    for label in EFFECT_LABELS.values():
        assert label.strip() and is_display_safe(label)
    assert COST_LABEL == "Miễn phí, chạy tại máy"


# ---------------------------------------------------------------------------- the J2 rules


def test_sparks_need_fire_in_the_scene_and_on_screen_during_the_clip() -> None:
    clips = video(*FIVE)
    assert refusal("sparks2", 1, clips, {}) is not None  # nothing known of the scene
    assert refusal("sparks2", 1, clips, facts(c1=seen())) is not None  # no regions
    fire = facts(c1=SceneFacts(start_ms=START, regions=FIRE))
    assert refusal("sparks2", 1, clips, fire) is None
    late = {"fire_center": [0.5, 0.5], "fire_span_ms": [9_000, 9_500], "boxes": []}
    gone = facts(c1=SceneFacts(start_ms=START, regions=late))
    assert refusal("sparks2", 1, clips, gone) is not None  # the fire is on screen after the clip


def test_steam_needs_a_dish_or_an_opened_pot() -> None:
    clips = video(*FIVE)
    assert refusal("steam3", 2, clips, facts(c2=seen())) is not None
    bowl = facts(c2=SceneFacts(start_ms=START, regions=BOWL))
    assert refusal("steam3", 2, clips, bowl) is None
    pot = facts(c2=SceneFacts(start_ms=START, regions=POT_UNSURE, needs_lid_time=True))
    assert refusal("steam3", 2, clips, pot) is not None  # nobody said when the lid comes off


def test_steam_over_an_unsure_pot_waits_for_the_moment_a_person_gave() -> None:
    clips = video(*FIVE, c2={"steam_open_ms": 1500})
    pot = facts(c2=SceneFacts(start_ms=START, regions=POT_UNSURE, needs_lid_time=True))
    assert refusal("steam3", 2, clips, pot) is None
    clips[2]["steam_open_ms"] = 3800  # under a second of the clip is left
    assert refusal("steam3", 2, clips, pot) is not None


def test_swirl_is_not_drawn_where_a_scene_has_its_own_text() -> None:
    clips = video(*FIVE)
    clean = facts(c1=seen(), c2=seen())
    assert refusal("swirl", 1, clips, clean) is None
    texty_a = facts(c1=SceneFacts(start_ms=START, has_text=True), c2=seen())
    texty_b = facts(c1=seen(), c2=SceneFacts(start_ms=START, has_text=True))
    assert refusal("swirl", 1, clips, texty_a) is not None
    assert refusal("swirl", 1, clips, texty_b) is not None
    # the other transitions are not bothered by it
    assert refusal("shatter", 1, clips, texty_a) is None


def test_a_transition_goes_between_two_one_picture_clips_and_not_after_the_last() -> None:
    clips = video(*FIVE)
    assert refusal("curl", len(clips) - 1, clips, {}) is not None
    assert refusal("curl", 99, clips, {}) is not None
    assert refusal("curl", -1, clips, {}) is not None
    clips[2]["layout"] = "split2"
    assert refusal("curl", 1, clips, {}) is not None  # into a split
    assert refusal("curl", 2, clips, {}) is not None  # out of a split
    assert refusal("curl", 3, clips, {}) is None


def test_a_clip_that_already_has_the_effect_kind_is_left_alone() -> None:
    clips = video(*FIVE, c1={"transition_3d": "curl"}, c2={"overlay_3d": "logo3d"})
    assert refusal("shatter", 1, clips, {}) is not None
    assert refusal("logo3d", 2, clips, {}) is not None
    assert refusal("shatter", 2, clips, {}) is None
    assert refusal("logo3d", 1, clips, {}) is None


def test_a_video_keeps_at_most_two_strong_transitions_counting_the_3d_ones() -> None:
    clips = video(*FIVE, c0={"transition_out": "whip"}, c1={"transition_3d": "curl"})
    assert refusal("shatter", 2, clips, {}) is not None  # a third
    assert refusal("shatter", 0, clips, {}) is None  # takes the place of the whip
    soft = video(*FIVE, c0={"transition_out": "dissolve"})
    assert refusal("shatter", 1, soft, {}) is None  # a soft one is not strong


def test_the_fixed_length_overlays_need_room_in_the_clip() -> None:
    short = video(2000, 2500, 3300, 4000, 4000)
    assert refusal("logo3d", 0, short, {}) is not None  # 84 frames are 2.8 s
    assert refusal("logo3d", 2, short, {}) is None
    assert refusal("carousel", 2, short, {}) is None  # 97 frames are 3.2 s; three other clips
    assert refusal("carousel", 1, short, {}) is not None
    few = video(4000, 4000, 4000)
    assert refusal("carousel", 0, few, {}) is not None  # no three other clips to take cards from


def test_an_overlay_goes_on_a_one_picture_clip_only() -> None:
    clips = video(*FIVE, c2={"layout": "grid4"})
    assert refusal("logo3d", 2, clips, {}) is not None


# ---------------------------------------------------------------------------- applying one


def test_a_transition_is_written_to_transition_3d_and_an_overlay_to_overlay_3d() -> None:
    clips = video(*FIVE)
    before = copy.deepcopy(clips)
    changed = apply_suggestion(clips, Suggestion3d(1, "curl", "Lật trang sang món chính."))
    assert changed[1]["transition_3d"] == "curl" and "overlay_3d" not in changed[1]
    changed = apply_suggestion(changed, Suggestion3d(2, "logo3d", "Dấu nhà hàng ở cuối cảnh."))
    assert changed[2]["overlay_3d"] == "logo3d"
    assert clips == before  # the stored clips are not touched
    assert [c["transition_out"] for c in changed] == ["cut"] * 5  # transition_out is left


def test_taking_a_suggestion_off_removes_only_that_effect() -> None:
    clips = video(*FIVE, c1={"transition_3d": "curl", "overlay_3d": "logo3d"})
    off = remove_suggestion(clips, Suggestion3d(1, "curl", "Lật trang sang món chính."))
    assert "transition_3d" not in off[1] and off[1]["overlay_3d"] == "logo3d"
    same = remove_suggestion(clips, Suggestion3d(1, "shatter", "Vỡ kính sang món chính."))
    assert same[1]["transition_3d"] == "curl"  # another effect stays
    assert clips[1]["transition_3d"] == "curl"  # the input is not touched


# ---------------------------------------------------------------------------- the answer


def item(index: Any, effect: Any, reason: Any = "Cảnh này hợp để chuyển mượt.") -> dict[str, Any]:
    return {"clip_index": index, "effect": effect, "reason": reason}


def test_the_answer_is_cut_to_three_valid_proposals() -> None:
    clips = video(*FIVE, 3000, 3000)
    answer = {"suggestions": [item(i, "shatter") for i in range(5)]}
    # transitions at 0, 1 are fine; the third is a third strong one only when two already are
    found = filter_answer(answer, clips, {})
    assert [s.clip_index for s in found] == [0, 1]  # at most two strong transitions
    mixed = {
        "suggestions": [
            item(0, "shatter"),
            item(1, "logo3d"),
            item(2, "logo3d"),  # same kind on another clip: fine
            item(3, "curl"),
            item(2, "shatter"),
        ]
    }
    found = filter_answer(mixed, clips, {})
    assert len(found) == MAX_SUGGESTIONS == 3
    # a logo on clip 1 after the shatter into it is not offered (K2fix-2e): the 3D transition takes
    # 48 of the clip's 120 frames and the render draws the 84-frame logo in the 72 that are left
    # only if they fit, so the render's own window decides (here they do not)
    assert [(s.clip_index, s.effect) for s in found] == [
        (0, "shatter"),
        (2, "logo3d"),
        (3, "curl"),
    ]


def test_a_proposal_outside_the_allow_list_or_the_rules_is_dropped() -> None:
    clips = video(*FIVE)
    answer = {
        "suggestions": [
            item(1, "ripple"),  # not approved
            item(1, "sparks2"),  # no fire
            item(1, "transition_3d"),  # a kind, not an effect
            item("1", "curl"),  # not a number
            item(True, "curl"),
            item(None, "curl"),
            item(77, "curl"),
            "curl",
            {"effect": "curl"},
            item(3, "curl"),  # the one good one
            item(3, "curl"),  # again
        ]
    }
    found = filter_answer(answer, clips, {})
    assert [(s.clip_index, s.effect) for s in found] == [(3, "curl")]


@pytest.mark.parametrize(
    "answer", [None, [], "text", {}, {"suggestions": "x"}, {"suggestions": None}]
)
def test_an_answer_that_is_not_a_list_of_proposals_gives_none(answer: Any) -> None:
    assert filter_answer(answer, video(*FIVE), {}) == []


def test_the_reason_is_short_plain_vietnamese() -> None:
    clips = video(*FIVE)
    twenty = " ".join(["từ"] * MAX_REASON_WORDS)
    too_long = " ".join(["từ"] * (MAX_REASON_WORDS + 1))
    answer = {
        "suggestions": [
            item(0, "curl", too_long),
            item(0, "curl", ""),
            item(0, "curl", "   "),
            item(0, "curl", 5),
            item(0, "curl", "Dùng timeline này."),  # a word staff never read
            item(0, "curl", "Đổi sang job_kind khác."),  # a technical identifier
            item(0, "curl", f"  {twenty}  "),
        ]
    }
    found = filter_answer(answer, clips, {})
    assert [s.reason for s in found] == [twenty]


def test_the_proposals_keep_to_the_strong_limit_one_after_another() -> None:
    clips = video(*FIVE, c0={"transition_out": "whip"})
    found = filter_answer({"suggestions": [item(1, "curl"), item(2, "shatter")]}, clips, {})
    assert [s.clip_index for s in found] == [1]  # the whip and the curl are the two


# ---------------------------------------------------------------------------- the request


def test_the_request_has_its_own_rule_budget_and_schema() -> None:
    clips = video(*FIVE)
    request = build_request(clips, {})
    assert request is not None
    assert request.purpose == "suggest_3d" and request.prompt_version
    assert request.system != SYSTEM_PROMPT and SUGGEST_3D_RULE in request.system
    assert len(request.prompt) <= PROMPT_BUDGET
    assert request.images == ()
    enum = request.schema["properties"]["suggestions"]["items"]["properties"]["effect"]["enum"]
    assert sorted(enum) == sorted(EFFECTS)


def test_the_rule_names_the_limits_and_asks_for_nothing_invented() -> None:
    assert "CHỦ" in SUGGEST_3D_RULE  # the owner decides
    assert str(MAX_SUGGESTIONS) in SUGGEST_3D_RULE and str(MAX_REASON_WORDS) in SUGGEST_3D_RULE
    assert len(SUGGEST_3D_RULE) < 1800


def test_the_request_lists_per_clip_only_the_effects_that_can_be_drawn() -> None:
    clips = video(*FIVE)
    known = facts(c1=SceneFacts(start_ms=START, regions=FIRE, tags=("wok", "lửa")))
    request = build_request(clips, known)
    assert request is not None
    listed = block(request, "clips")
    by_index = {c["index"]: c for c in listed["clips"]}
    assert "sparks2" in by_index[1]["can"] and "sparks2" not in by_index[2]["can"]
    assert by_index[1]["fire"] is True and by_index[1]["tags"] == ["wok", "lửa"]
    assert by_index[4]["can"] == [e for e in by_index[4]["can"] if kind_of(e) == "overlay_3d"]
    assert listed["strong_left"] == 2


def test_without_a_place_that_fits_there_is_no_request() -> None:
    assert build_request(video(1000, 1000), {}) is None  # too short for any
    assert build_request([], {}) is None


def test_a_long_video_still_fits_the_budget() -> None:
    clips = video(*([3500] * 40))
    tags = {f"scene-{i}": SceneFacts(start_ms=START, tags=("tag-dài-" * 4,) * 5) for i in range(40)}
    request = build_request(clips, tags)
    assert request is not None
    assert len(request.prompt) <= PROMPT_BUDGET
    assert len(request.system) < 2200


def test_asking_the_ai_returns_the_checked_proposals_and_one_call_is_made() -> None:
    clips = video(*FIVE)
    fake = FakeClaudeClient(
        {"suggestions": [item(3, "curl", "Lật sang món tiếp theo."), item(1, "ripple")]}
    )
    found = suggest_3d(fake, clips, {})
    assert [(s.clip_index, s.effect, s.reason) for s in found] == [
        (3, "curl", "Lật sang món tiếp theo.")
    ]
    assert len(fake.requests) == 1 and fake.remaining == 0


def test_no_place_that_fits_means_the_ai_is_not_asked() -> None:
    fake = FakeClaudeClient()  # a call would fail the test
    assert suggest_3d(fake, video(1000, 1000), {}) == []
    assert fake.requests == []


def test_the_prompt_of_the_planner_is_not_touched() -> None:
    """The default planner prompt keeps its bytes: this module only adds its own text."""
    assert "suggest_3d" not in SYSTEM_PROMPT
    assert "ink-bleed" not in SYSTEM_PROMPT
    assert json.loads(json.dumps(EFFECT_LABELS))  # plain data


# ------------------------------------------------------------------ K2fix-2e: one rulebook
# The live case: a swirl was proposed into a clip with room for 633 ms of overlap (the render
# needs 700) and the render left it out ("threejs_skipped: no room (633 ms, it needs 700)").
ROOMY = (4000, 4000, 4000, 4000)
ROOM_EFFECTS = ("curl", "particles", "ink-bleed", "swirl")  # min overlap 700 ms


def test_no_transition_is_proposed_where_the_render_has_only_633_ms_of_overlap() -> None:
    clips = video(1267, 4000, 4000)  # the overlap is at most half of the shorter clip: 633 ms
    for effect in ROOM_EFFECTS:
        assert refusal(effect, 0, clips, {}) is not None, effect
    assert refusal("shatter", 0, clips, {}) is None  # it needs 360 ms
    clips = video(4000, 1267, 4000)  # the same from the other side (the next clip is short)
    for effect in ROOM_EFFECTS:
        assert refusal(effect, 0, clips, {}) is not None, effect


def test_a_transition_with_enough_room_is_proposed() -> None:
    for effect in (*ROOM_EFFECTS, "shatter"):
        assert refusal(effect, 0, video(*ROOMY), {}) is None, effect
    assert refusal("swirl", 0, video(1400, 1400, 4000), {}) is None  # 700 ms: just enough
    assert refusal("swirl", 0, video(1398, 4000, 4000), {}) is not None  # 699 ms: not


def test_the_transition_into_the_clip_takes_its_room_too() -> None:
    shatter = {"transition_3d": "shatter"}
    clips = video(4000, 1400, 4000, 4000, c0=shatter)
    # clip 1 has 42 frames, the shatter into it keeps 39 of them (18 of overlap, 21 of settle):
    # the 3 that are left cannot hold the lead-in (4 frames) of a transition out of it
    assert refusal("curl", 1, clips, {}) is not None
    assert refusal("curl", 1, video(4000, 2400, 4000, 4000, c0=shatter), {}) is None


def test_the_footage_left_in_the_source_limits_the_overlap() -> None:
    clips = video(4000, 4000, 4000)
    plenty = facts(c0=SceneFacts(start_ms=START, end_ms=START + 9000, source_ms=60_000))
    assert refusal("swirl", 0, clips, plenty) is None
    edge = facts(c0=SceneFacts(start_ms=START, end_ms=START + 4600, source_ms=60_000))
    # the scene ends 600 ms after the clip (less the edge guard): under the 700 ms a swirl needs
    assert refusal("swirl", 0, clips, edge) is not None
    assert refusal("shatter", 0, clips, edge) is None


def test_a_proposal_may_not_push_out_a_3d_effect_already_on_the_video() -> None:
    clips = video(4000, 3300, 4000, 4000, c1={"overlay_3d": "carousel"})
    # clip 1 has 99 frames, the carousel needs 97: a transition into it leaves 59
    assert refusal("swirl", 0, clips, {}) is not None
    assert refusal("swirl", 2, clips, {}) is None
    # the same from the clip's other end: a transition out of it ends the window 4 frames early
    # (its lead-in) and 95 are not enough
    assert refusal("shatter", 1, clips, {}) is not None


def test_an_overlay_window_is_the_one_the_transitions_around_it_leave() -> None:
    sparks = facts(c1=SceneFacts(start_ms=START, regions=FIRE))
    clips = video(4000, 2000, 4000, 4000)
    assert refusal("sparks2", 1, clips, sparks) is None  # 60 frames, 30 needed
    clips[0]["transition_3d"] = "swirl"  # 34 frames go to the swirl into the clip (30 + 4)
    assert refusal("sparks2", 1, clips, sparks) is not None
