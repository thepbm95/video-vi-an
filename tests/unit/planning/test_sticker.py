"""Stickers ("Sticker bật"): a small emoji picture that pops up in a corner of a clip. The planner
may ask for one (`VideoClip.sticker`); a sticker that may not stay is removed by the house rules,
never rejected. A timeline without one stores and renders exactly as before."""

from dataclasses import replace
from typing import Any, get_args

import pytest
from tests.helpers.timelines import make_effect_draft
from tests.unit.planning.test_house_rules import (
    FIRST_MOVES,
    SCENES,
    fast,
    panels,
    revalidated,
    run,
    story,
    tune,
)

from vian_studio.planning.effects import (
    MAX_STICKERS,
    STICKER_GAP_MS,
    STICKERS,
    Sticker,
    apply_house_rules,
)
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    STICKER_TEXT,
    TIMELINE_PROMPT_VERSION,
    effects_text,
)
from vian_studio.planning.schemas import Timeline

NAMES = ("yum", "drool", "fire", "heart", "sparkle", "wow", "ok", "star_eyes")


def stickers(timeline: Timeline) -> list[str]:
    return [clip.sticker for clip in timeline.tracks.video]


def yum(index: int, name: str = "yum") -> tuple[int, dict[str, Any]]:
    return (index, {"sticker": name})


# ---------------------------------------------------------------- the value


def test_the_values_are_none_and_the_eight_emoji() -> None:
    assert STICKERS == ("none", *NAMES) == get_args(Sticker)


def test_a_clip_has_no_sticker_by_default_and_dumps_without_the_key() -> None:
    clip = story(tune(FIRST_MOVES)).timeline.tracks.video[1]
    assert clip.sticker == "none"
    assert "sticker" not in clip.model_dump(mode="json")


def test_a_sticker_round_trips_and_an_old_timeline_dump_is_unchanged() -> None:
    draft = story(tune(yum(1, "fire")))
    dumped = draft.timeline.tracks.video[1].model_dump(mode="json")
    assert dumped["sticker"] == "fire"
    assert revalidated(draft, draft.timeline, "story").timeline.tracks.video[1].sticker == "fire"
    plain = story(tune(FIRST_MOVES))
    assert all("sticker" not in c.model_dump(mode="json") for c in plain.timeline.tracks.video)
    assert revalidated(plain, plain.timeline, "story").timeline == plain.timeline


def test_the_planner_sees_the_sticker_field_but_never_a_numeral() -> None:
    from vian_studio.planning.schemas import TimelineDraft, json_schema_for

    text = str(json_schema_for(TimelineDraft))
    assert "sticker" in text and "numeral" not in text
    for name in NAMES:
        assert name in text


# ---------------------------------------------------------------- the allow-list


def test_stickers_are_allowed_in_five_formats_and_not_in_the_calm_two() -> None:
    assert {key for key, fmt in FORMATS.items() if fmt.stickers} == {
        "top3",
        "fast_montage",
        "guest_pov",
        "kitchen",
        "story",
    }
    assert not FORMATS["slow_closeup"].stickers and not FORMATS["space"].stickers


def test_a_sticker_in_a_format_that_does_not_allow_it_is_not_a_schema_error() -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][1]["sticker"] = "yum"

    draft = make_effect_draft(
        SCENES, edit, video_format="space", pillar=FORMATS["space"].pillars[0]
    )
    assert draft.timeline.tracks.video[1].sticker == "yum"


# ---------------------------------------------------------------- the house rule
# Story clips start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms.


def test_nothing_to_change_returns_the_same_object_and_no_fixes() -> None:
    draft = story(tune(FIRST_MOVES, yum(1), yum(4)))  # 2000 and 16000 ms: 14 s apart
    timeline, fixes = run(draft, "story")
    assert fixes == [] and timeline is draft.timeline
    assert stickers(timeline)[1] == "yum" and stickers(timeline)[4] == "yum"


def test_a_sticker_in_a_format_without_stickers_is_removed() -> None:
    draft = story(tune(FIRST_MOVES, yum(1)))
    off = replace(FORMATS["story"], stickers=False)
    timeline, fixes = apply_house_rules(draft.timeline, off)
    assert fixes == ["sticker_not_in_format:clip_1"]
    assert set(stickers(timeline)) == {"none"}


def test_a_sticker_on_a_collage_is_removed() -> None:
    draft = story(
        tune(
            FIRST_MOVES,
            (2, {"layout": "split2", "panels": panels("scene-20", length=5000), "sticker": "wow"}),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["sticker_on_collage:clip_2"]
    assert timeline.tracks.video[2].sticker == "none"
    assert timeline.tracks.video[2].layout == "split2"  # only the sticker goes


def test_a_sticker_less_than_8_seconds_after_the_last_kept_one_is_removed() -> None:
    assert STICKER_GAP_MS == 8000
    draft = story(tune(FIRST_MOVES, yum(1), yum(3, "fire")))  # 2000 and 11000: 9 s, fine
    assert run(draft, "story")[1] == []
    draft = story(tune(FIRST_MOVES, yum(1), yum(2, "fire")))  # 2000 and 6000: 4 s
    timeline, fixes = run(draft, "story")
    assert fixes == ["sticker_too_close:clip_2"]
    assert stickers(timeline)[1] == "yum" and stickers(timeline)[2] == "none"


def test_a_stripped_sticker_uses_no_slot_and_does_not_move_the_window() -> None:
    # 2000 kept; 6000 too close (stripped); 11000 is 9 s after the KEPT one, so it stays.
    draft = story(tune(FIRST_MOVES, yum(1), yum(2, "fire"), yum(3, "heart")))
    timeline, fixes = run(draft, "story")
    assert fixes == ["sticker_too_close:clip_2"]
    assert stickers(timeline)[1:4] == ["yum", "none", "heart"]


def test_a_third_sticker_is_removed_by_the_cap() -> None:
    assert MAX_STICKERS == 2
    draft = story(tune(FIRST_MOVES, yum(1), yum(3, "fire"), yum(5, "heart")))  # 2, 11, 20 s
    timeline, fixes = run(draft, "story")
    assert fixes == ["sticker_removed:clip_5"]
    assert stickers(timeline)[1] == "yum" and stickers(timeline)[3] == "fire"
    assert stickers(timeline)[5] == "none"


def test_the_clips_are_walked_in_time_order() -> None:
    draft = story(tune(FIRST_MOVES, yum(5, "heart"), yum(1), yum(3, "fire")))
    timeline, fixes = run(draft, "story")
    assert fixes == ["sticker_removed:clip_5"]  # the latest one goes, whatever the raw order
    assert stickers(timeline)[1] == "yum"


def test_a_collage_turned_single_by_the_big_effect_rule_may_keep_its_sticker() -> None:
    # bw reveal at 2000 ms; the polaroid at 6000 ms is too close and becomes one scene: the
    # sticker rule then sees a single clip.
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"look": "bw_reveal"}),
            (2, {"layout": "polaroid", "panels": panels("scene-20", "scene-21", length=5000)}),
            (2, {"sticker": "ok"}),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["big_effect_too_close:clip_2"]
    assert timeline.tracks.video[2].sticker == "ok"


def test_a_sticker_is_not_a_big_effect() -> None:
    draft = story(tune(FIRST_MOVES, yum(1), (2, {"look": "bw_reveal"})))  # 4 s apart
    timeline, fixes = run(draft, "story")
    assert fixes == []
    assert timeline.tracks.video[2].look == "bw_reveal"


def test_the_rule_is_idempotent() -> None:
    draft = story(tune(FIRST_MOVES, yum(1), yum(2, "fire"), yum(3, "heart"), yum(5, "ok")))
    once, fixes = run(draft, "story")
    assert fixes
    again, more = apply_house_rules(once, FORMATS["story"])
    assert more == [] and again is once


def test_a_fast_montage_clip_keeps_a_sticker_too() -> None:
    from tests.unit.planning.test_house_rules import FAST_FIRST_MOVES

    draft = fast(tune(FAST_FIRST_MOVES, yum(2)))
    timeline, fixes = run(draft, "fast_montage")
    assert fixes == [] and timeline.tracks.video[2].sticker == "yum"


# ---------------------------------------------------------------- the prompt


def test_the_sticker_line_is_listed_only_for_formats_that_allow_stickers() -> None:
    assert STICKER_TEXT.startswith("sticker (hình nhỏ bật lên ở góc cảnh rồi biến mất")
    for key, fmt in FORMATS.items():
        assert (STICKER_TEXT in effects_text(fmt)) == fmt.stickers, key


@pytest.mark.parametrize("name", NAMES)
def test_every_sticker_is_named_in_the_prompt_line(name: str) -> None:
    assert f"{name} " in STICKER_TEXT


def test_the_prompt_version_is_bumped() -> None:
    assert TIMELINE_PROMPT_VERSION == "timeline-v19"
