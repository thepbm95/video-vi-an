"""Steam ("Khói nóng"): hot vapour over a dish (`VideoClip.steam`, a boolean).

Steam was dropped: no format offers it, the prompt does not mention it, and a
draft that still carries it has it removed by the house rules (`steam_not_in_format`), never
rejected. The rules themselves are kept and tested on a copy of a format that offers steam."""

from dataclasses import replace
from typing import Any

import pytest
from tests.helpers.timelines import make_effect_draft
from tests.unit.planning.test_house_rules import (
    FIRST_MOVES,
    SCENES,
    panels,
    revalidated,
    story,
    tune,
)

from vian_studio.planning.effects import MAX_STEAMS, STEAM_MIN_CLIP_MS, apply_house_rules
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import EFFECT_RULES, STEAM_TEXT, effects_text
from vian_studio.planning.schemas import Timeline, TimelineDraft, json_schema_for

STEAM_FORMATS: set[str] = set()  # steam was dropped
# the rules are kept: tested on a format that (unlike every real one) offers steam
STEAM_STORY = replace(FORMATS["story"], steam=True)


def run(draft: TimelineDraft, video_format: str) -> tuple[Timeline, list[str]]:
    timeline, fixes = apply_house_rules(draft.timeline, STEAM_STORY)
    revalidated(draft, timeline, video_format)  # the fixed answer still passes the schema
    return timeline, fixes


def steams(timeline: Timeline) -> list[bool]:
    return [clip.steam for clip in timeline.tracks.video]


def hot(index: int) -> tuple[int, dict[str, Any]]:
    return (index, {"steam": True})


# ---------------------------------------------------------------- the value
def test_a_clip_has_no_steam_by_default_and_dumps_without_the_key() -> None:
    clip = story(tune(FIRST_MOVES)).timeline.tracks.video[1]
    assert clip.steam is False
    assert "steam" not in clip.model_dump(mode="json")


def test_steam_round_trips_and_an_old_timeline_dump_is_unchanged() -> None:
    draft = story(tune(hot(1)))
    assert draft.timeline.tracks.video[1].model_dump(mode="json")["steam"] is True
    assert revalidated(draft, draft.timeline, "story").timeline.tracks.video[1].steam is True
    plain = story(tune(FIRST_MOVES))
    assert all("steam" not in c.model_dump(mode="json") for c in plain.timeline.tracks.video)
    assert revalidated(plain, plain.timeline, "story").timeline == plain.timeline


def test_the_planner_no_longer_sees_the_steam_field() -> None:
    assert "steam" not in str(json_schema_for(TimelineDraft))


# ---------------------------------------------------------------- the allow-list
def test_no_format_offers_steam_any_more() -> None:
    assert {key for key, fmt in FORMATS.items() if fmt.steam} == STEAM_FORMATS == set()


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_a_draft_with_steam_loses_it_with_a_fix_in_every_format(key: str) -> None:
    """An old draft: steam is taken off by the house rules, told in the fix codes, no error."""
    draft = story(tune(FIRST_MOVES, hot(1), hot(3)))
    timeline, fixes = apply_house_rules(draft.timeline, FORMATS[key])
    assert fixes == ["steam_not_in_format:clip_1", "steam_not_in_format:clip_3"]
    assert not any(steams(timeline))


def test_steam_in_a_format_that_does_not_offer_it_is_not_a_schema_error() -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][1]["steam"] = True

    draft = make_effect_draft(
        SCENES, edit, video_format="space", pillar=FORMATS["space"].pillars[0]
    )
    assert draft.timeline.tracks.video[1].steam is True


# ---------------------------------------------------------------- the house rule
# Story clips start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms.
def test_two_steams_stay_and_nothing_changes() -> None:
    draft = story(tune(FIRST_MOVES, hot(1), hot(3)))
    timeline, fixes = run(draft, "story")
    assert fixes == [] and timeline is draft.timeline
    assert steams(timeline)[1] and steams(timeline)[3]


def test_the_third_steam_is_removed_by_the_cap() -> None:
    draft = story(tune(FIRST_MOVES, hot(1), hot(3), hot(5)))
    timeline, fixes = run(draft, "story")
    assert MAX_STEAMS == 2
    assert fixes == ["steam_removed:clip_5"]
    assert steams(timeline)[1] and steams(timeline)[3] and not steams(timeline)[5]


def test_steam_in_a_format_without_it_is_removed() -> None:
    draft = story(tune(FIRST_MOVES, hot(1)))
    timeline, fixes = apply_house_rules(draft.timeline, replace(FORMATS["story"], steam=False))
    assert fixes == ["steam_not_in_format:clip_1"]
    assert not any(steams(timeline))


def test_steam_on_a_collage_is_removed() -> None:
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"layout": "split2", "panels": panels("scene-20", length=4000), "steam": True}),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["steam_on_collage:clip_1"]
    assert not any(steams(timeline))


def test_the_minimum_is_1_5_s() -> None:
    assert STEAM_MIN_CLIP_MS == 1_500


def test_a_clip_under_the_minimum_loses_its_steam() -> None:
    draft = story(tune(FIRST_MOVES, hot(1)))
    clips = list(draft.timeline.tracks.video)
    clips[1] = clips[1].model_copy(update={"source_out_ms": clips[1].source_in_ms + 1_400})
    tracks = draft.timeline.tracks.model_copy(update={"video": clips})
    timeline, fixes = apply_house_rules(
        draft.timeline.model_copy(update={"tracks": tracks}), STEAM_STORY
    )
    assert "steam_too_short:clip_1" in fixes
    assert not steams(timeline)[1]


def test_a_stripped_steam_uses_no_slot() -> None:
    draft = story(
        tune(
            FIRST_MOVES,
            (1, {"layout": "split2", "panels": panels("scene-20", length=4000), "steam": True}),
            hot(3),
            hot(4),
            hot(5),
        )
    )
    timeline, fixes = run(draft, "story")
    assert fixes == ["steam_on_collage:clip_1", "steam_removed:clip_5"]
    assert steams(timeline)[3] and steams(timeline)[4]


def test_running_the_rules_twice_gives_the_same_timeline() -> None:
    draft = story(tune(FIRST_MOVES, hot(1), hot(3), hot(5)))
    once, first = run(draft, "story")
    twice, second = apply_house_rules(once, STEAM_STORY)
    assert first and second == [] and twice is once


# ---------------------------------------------------------------- the prompt
@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_prompt_offers_steam_exactly_where_the_format_does(key: str) -> None:
    text = effects_text(FORMATS[key])
    assert (STEAM_TEXT in text) is (key in STEAM_FORMATS)
    assert "steam" not in text.lower()
    assert STEAM_TEXT in effects_text(STEAM_STORY)  # the line is kept for a format that offers it


def test_the_rules_do_not_suggest_steam() -> None:
    assert "steam" not in EFFECT_RULES.lower()


def test_the_steam_line_is_short_and_has_no_forbidden_word() -> None:
    assert len(STEAM_TEXT.split()) <= 20  # timeline-v18: the whole line
    assert "tiếng" not in STEAM_TEXT.lower()
    assert STEAM_TEXT.startswith("steam ")
