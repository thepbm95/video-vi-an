"""Steam over a pot needs a person to say when the lid comes off (phase B, task R1e).

A clip's `steam_open_ms` (code only, ms from the start of the clip) is the moment; a scene whose
regions have a pot or wok the lid detector could not vouch for (`steam_ok: false`) gets steam only
with it. The rule demotes (house rules), never rejects. A script without the field stores, prompts
and renders as before."""

from typing import Any

import pytest
from tests.unit.planning.test_house_rules import FIRST_MOVES, run, story, tune
from tests.unit.planning.test_steam import hot, steams

from vian_studio.intelligence.regions import needs_lid_time
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.effects import STEAM_MIN_AFTER_OPEN_MS, apply_house_rules
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import TimelineDraft, json_schema_for
from vian_studio.planning.timeline_edit import fix_message


def box(label: str, steam_ok: bool | None) -> dict[str, Any]:
    item: dict[str, Any] = {"label": label, "box": [0.1, 0.1, 0.5, 0.5], "score": 0.6}
    if steam_ok is not None:
        item["steam_ok"] = steam_ok
    return item


def regions(*boxes: dict[str, Any]) -> dict[str, Any]:
    return {"version": "owlv2-base-v3", "keyframe": "k.jpg", "boxes": list(boxes)}


# ---------------------------------------------------------------- the value
def test_a_clip_has_no_lid_moment_by_default_and_dumps_without_the_key() -> None:
    clip = story(tune(FIRST_MOVES)).timeline.tracks.video[1]
    assert clip.steam_open_ms is None
    assert "steam_open_ms" not in clip.model_dump(mode="json")


def test_the_lid_moment_round_trips_and_the_planner_is_never_asked_for_it() -> None:
    draft = story(tune((1, {"steam": True, "steam_open_ms": 1_200})))
    dumped = draft.timeline.tracks.video[1].model_dump(mode="json")
    assert dumped["steam_open_ms"] == 1_200
    assert story(tune(hot(1))).timeline.tracks.video[1].model_dump(mode="json")["steam"] is True
    assert "steam_open_ms" not in str(json_schema_for(TimelineDraft))


def test_a_negative_lid_moment_is_a_schema_error() -> None:
    with pytest.raises(Exception, match="steam_open_ms"):
        story(tune((1, {"steam": True, "steam_open_ms": -1})))


# ---------------------------------------------------------------- the regions rule
@pytest.mark.parametrize(
    ("value", "needed"),
    [
        (None, False),
        ({}, False),
        ("junk", False),
        ({"boxes": "junk"}, False),
        (regions(), False),
        (regions(box("pot", False)), True),
        (regions(box("wok", False)), True),
        (regions(box("pot", True)), False),
        (regions(box("pot", None)), False),  # made before the rule: as before
        (regions(box("bowl", True)), False),
        (regions(box("plate", True)), False),
        (regions(box("pot", False), box("bowl", True)), True),
        (regions(box("pot", False), box("wok", True)), False),  # one vessel is vouched for
    ],
)
def test_which_scenes_need_the_lid_moment(value: object, needed: bool) -> None:
    assert needs_lid_time(value) is needed


# ---------------------------------------------------------------- the house rule
def lid_scene(draft: TimelineDraft, index: int) -> frozenset[str]:
    return frozenset({draft.timeline.tracks.video[index].scene_id})


def test_steam_on_a_pot_scene_without_a_moment_is_removed_and_uses_no_slot() -> None:
    draft = story(tune(FIRST_MOVES, hot(1), hot(3), hot(5)))
    timeline, fixes = apply_house_rules(
        draft.timeline, FORMATS["story"], lid_scenes=lid_scene(draft, 1)
    )
    assert fixes == ["steam_needs_lid_time:clip_1"]
    assert steams(timeline) == [False, False, False, True, False, True, False]


def test_a_lid_moment_keeps_the_steam_on_a_pot_scene() -> None:
    draft = story(tune(FIRST_MOVES, (1, {"steam": True, "steam_open_ms": 1_000})))
    timeline, fixes = apply_house_rules(
        draft.timeline, FORMATS["story"], lid_scenes=lid_scene(draft, 1)
    )
    assert fixes == [] and timeline is draft.timeline


def test_a_scene_without_the_pot_rule_keeps_its_steam_as_before() -> None:
    draft = story(tune(FIRST_MOVES, hot(1)))
    timeline, fixes = run(draft, "story")
    assert fixes == [] and timeline is draft.timeline
    other, fixes = apply_house_rules(
        draft.timeline, FORMATS["story"], lid_scenes=frozenset({"some-other-scene"})
    )
    assert fixes == [] and other is draft.timeline


def test_a_lid_moment_too_close_to_the_end_removes_the_steam() -> None:
    clip = story(tune(FIRST_MOVES)).timeline.tracks.video[1]
    assert STEAM_MIN_AFTER_OPEN_MS == 800
    late = clip.duration_ms - STEAM_MIN_AFTER_OPEN_MS + 1
    draft = story(tune(FIRST_MOVES, (1, {"steam": True, "steam_open_ms": late})))
    timeline, fixes = run(draft, "story")
    assert fixes == ["steam_open_too_late:clip_1"]
    assert not steams(timeline)[1]
    ok = story(tune(FIRST_MOVES, (1, {"steam": True, "steam_open_ms": late - 1})))
    assert run(ok, "story")[1] == []


def test_the_rule_is_idempotent() -> None:
    draft = story(tune(FIRST_MOVES, hot(1)))
    once, first = apply_house_rules(
        draft.timeline, FORMATS["story"], lid_scenes=lid_scene(draft, 1)
    )
    twice, second = apply_house_rules(once, FORMATS["story"], lid_scenes=lid_scene(draft, 1))
    assert first and second == [] and twice is once


# ---------------------------------------------------------------- the words
@pytest.mark.parametrize("code", ["steam_needs_lid_time", "steam_open_too_late"])
def test_the_fix_is_told_in_plain_vietnamese(code: str) -> None:
    message = fix_message(f"{code}:clip_1")
    assert message.startswith("Hơi nóng ở cảnh 2 đã bỏ")
    assert is_display_safe(message), message
