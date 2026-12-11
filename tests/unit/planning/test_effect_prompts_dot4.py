"""The planner prompt of the effects wave 4 (planning/prompts.py, timeline-v18).

Each new effect has a short line (at most 20 words: what it looks like, when to use it, often when
not), the mood rules name it, the planner schema offers the two boolean overlays it chooses
(steam, glass_tag) and never the ones code places (tick, numeral), and the finish grade is not in
the prompt at all.
"""

import re
from typing import Any

import pytest

from vian_studio.planning.derive import timeline_answer_schema
from vian_studio.planning.effects import MAX_GLASS_TAGS, MAX_STEAMS
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    EFFECT_RULES,
    GLASS_TAG_TEXT,
    LOOK_TEXT,
    MOTION_TEXT,
    STEAM_TEXT,
    TRANSITION_TEXT,
    effects_text,
)
from vian_studio.planning.schemas import TimelineDraft, json_schema_for

NEW_TRANSITIONS = (
    "whip",
    "zoom_through",
    "flash_hit",
    "spin",
    "cube_flip",
    "light_leak",
    "lens_warp",
    "split_curtain",
)
NEW_MOTIONS = ("speed_ramp", "boomerang", "rack_focus", "letterbox", "shutter")
NEW_LOOKS = ("warm_bloom",)
MAX_WORDS = 20


def _lines() -> dict[str, str]:
    lines = {name: TRANSITION_TEXT[name] for name in NEW_TRANSITIONS}
    lines |= {name: MOTION_TEXT[name] for name in NEW_MOTIONS}
    lines |= {name: LOOK_TEXT[name] for name in NEW_LOOKS}
    lines["steam"] = STEAM_TEXT
    lines["glass_tag"] = GLASS_TAG_TEXT
    return lines


@pytest.mark.parametrize("name", sorted(_lines()))
def test_each_new_effect_has_a_line_of_at_most_twenty_words(name: str) -> None:
    text = _lines()[name]
    assert text.startswith(f"{name} (") and text.endswith(")"), text
    assert len(text.split()) <= MAX_WORDS, (len(text.split()), text)
    assert "tiếng" not in text.lower()
    assert "dùng" in text  # says when to use it
    assert "," not in text  # the lines of one kind are joined with ", "


def test_the_lines_do_not_name_a_dish() -> None:
    # No dish name is invented: the lines speak of "món" in general only.
    for text in _lines().values():
        assert not re.search(r"\b(?:bún|phở|cá|thịt|canh)\b", text.lower()), text


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_finish_grade_and_the_checklist_are_not_in_the_prompt(key: str) -> None:
    text = effects_text(FORMATS[key]) + EFFECT_RULES
    for word in ("sharpen_gloss", "checklist", "grade", "tick"):
        assert not re.search(rf"\b{word}\b", text), word


MOODS = {
    "Êm, chậm, gợi thèm": ("light_leak", "warm_bloom", "rack_focus", "steam"),
    "Nhanh, vui, dồn dập": (
        "whip",
        "flash_hit",
        "spin",
        "zoom_through",
        "speed_ramp",
        "boomerang",
        "shutter",
    ),
    "Khoe món hoàn chỉnh": ("shutter", "warm_bloom", "glass_tag", "letterbox"),
    "Chuyển phân đoạn": ("split_curtain", "cube_flip", "lens_warp"),
}


@pytest.mark.parametrize("mood", sorted(MOODS))
def test_each_mood_names_the_new_effects_that_suit_it(mood: str) -> None:
    (line,) = [ln for ln in EFFECT_RULES.split("\n") if ln.startswith(f"- {mood}")]
    for name in MOODS[mood]:
        assert name in line, (mood, name)


def test_every_new_effect_is_named_in_the_rules() -> None:
    for name in (*NEW_TRANSITIONS, *NEW_MOTIONS, *NEW_LOOKS, "steam", "glass_tag"):
        assert name in EFFECT_RULES, name


def test_the_rules_say_the_new_transitions_are_strong_and_the_big_motions_are_big() -> None:
    assert "đều là chuyển cảnh mạnh" in EFFECT_RULES
    assert "speed_ramp, boomerang, shutter" in EFFECT_RULES


def test_glass_tag_is_offered_for_a_verified_dish_only_and_steam_with_a_limit() -> None:
    text = effects_text(FORMATS["story"])
    glass = next(ln for ln in text.split("\n") if GLASS_TAG_TEXT in ln)
    steam = next(ln for ln in text.split("\n") if STEAM_TEXT in ln)
    assert "dish_name" in glass and "scene_text" in glass
    assert f"tối đa {MAX_GLASS_TAGS} clip" in glass
    assert f"tối đa {MAX_STEAMS} clip" in steam


def _clip_properties(schema: dict[str, Any]) -> dict[str, Any]:
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict) and "sticker" in props and "transition_out" in props:
                found.append(props)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize(
    "schema",
    [
        json_schema_for(TimelineDraft),
        json_schema_for(TimelineDraft, hide_derived=True),
        timeline_answer_schema(),
    ],
    ids=["full", "hide_derived", "compact"],
)
def test_the_planner_schema_offers_steam_and_glass_tag_and_hides_the_code_only_fields(
    schema: dict[str, Any],
) -> None:
    props = _clip_properties(schema)
    assert props["steam"]["type"] == "boolean" and props["glass_tag"]["type"] == "boolean"
    assert "sticker" in props
    assert "tick" not in props and "numeral" not in props
