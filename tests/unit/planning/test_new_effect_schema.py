"""Schema plumbing for the five new effects (plan 2026-11-11-vian-hieu-ung-dot-3, P1): the new
values are accepted, `marker` is lenient about its phrase, `numeral` is a code-only field that the
LLM never sees, and a stored timeline without it dumps exactly as before."""

import json
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS

from vian_studio.planning.effects import MOTIONS, TEXT_ANIMATIONS
from vian_studio.planning.schemas import (
    FOCUS_MOTIONS,
    PlanningContext,
    TextOverlay,
    TimelineDraft,
    VideoClip,
    json_schema_for,
    validate_output,
)

SCENES = make_bounds(1, start_ms=0, length_ms=10000)


def video_clip(data: dict[str, Any]) -> VideoClip:
    context = PlanningContext(
        pillar="food_craving",
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(),
        menu_terms=NEUTRAL_MENU_TERMS,
    )
    return validate_output(VideoClip, data, context)


def overlay(**fields: Any) -> TextOverlay:
    values: dict[str, Any] = {
        "text": "Phở bò Hà Nội",
        "start_ms": 0,
        "end_ms": 2000,
        "style": "body",
    }
    values.update(fields)
    return TextOverlay.model_validate(values)


def clip(**fields: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "scene_id": "scene-1",
        "source_in_ms": 0,
        "source_out_ms": 2000,
        "timeline_in_ms": 0,
        "crop_mode": "smart_9_16",
        "transition_out": "cut",
    }
    values.update(fields)
    return values


def test_the_new_values_are_appended_after_the_old_ones() -> None:
    assert TEXT_ANIMATIONS[-3:] == ("slam", "marker", "punch")
    assert MOTIONS[-6:] == (
        "freeze_push",
        "speed_ramp",
        "boomerang",
        "rack_focus",
        "letterbox",
        "shutter",
    )


def test_freeze_push_is_a_focus_motion() -> None:
    assert "freeze_push" in FOCUS_MOTIONS


def test_freeze_push_with_a_focus_validates() -> None:
    parsed = video_clip(clip(motion="freeze_push", focus={"x": 0.4, "y": 0.6}))
    assert parsed.motion == "freeze_push"
    assert parsed.focus is not None


def test_marker_without_a_phrase_validates() -> None:
    parsed = overlay(animation="marker")
    assert parsed.animation == "marker"
    assert parsed.highlight_text is None


def test_marker_with_a_phrase_in_the_text_validates() -> None:
    parsed = overlay(animation="marker", highlight_text="Phở bò")
    assert parsed.highlight_text == "Phở bò"


def test_marker_with_a_phrase_not_in_the_text_still_validates() -> None:
    # Lenient on purpose: the renderer falls back to plain words, no schema error.
    parsed = overlay(animation="marker", highlight_text="bún chả")
    assert parsed.highlight_text == "bún chả"


def test_highlight_without_a_phrase_still_fails() -> None:
    with pytest.raises(ValidationError, match="needs highlight_text"):
        overlay(animation="highlight")


def test_highlight_with_a_phrase_not_in_the_text_still_fails() -> None:
    with pytest.raises(ValidationError, match="is not part of the text"):
        overlay(animation="highlight", highlight_text="bún chả")


def test_pop_with_a_phrase_still_fails() -> None:
    with pytest.raises(ValidationError, match="only used with animation 'highlight'"):
        overlay(animation="pop", highlight_text="Phở bò")


@pytest.mark.parametrize("animation", ["slam", "punch"])
def test_slam_and_punch_need_no_phrase(animation: str) -> None:
    assert overlay(animation=animation).animation == animation


def test_numeral_round_trips_when_set() -> None:
    parsed = video_clip(clip(numeral=2))
    assert parsed.numeral == 2
    assert parsed.model_dump(mode="json")["numeral"] == 2


def test_numeral_is_absent_from_the_dump_when_unset() -> None:
    parsed = video_clip(clip())
    assert parsed.numeral is None
    assert "numeral" not in parsed.model_dump(mode="json")


def test_numeral_is_hidden_from_the_llm_schema_but_motion_stays() -> None:
    text = json.dumps(json_schema_for(TimelineDraft))
    assert '"numeral"' not in text
    assert '"motion"' in text


def test_an_old_clip_dump_is_unchanged() -> None:
    old = clip(motion="shake", look="warm")
    assert video_clip(old).model_dump(mode="json") == old


def test_numeral_is_not_a_new_reason_to_reject_a_clip() -> None:
    # The renderer and the house rules handle an odd value; the schema does not refuse it.
    assert video_clip(clip(numeral=7)).numeral == 7
