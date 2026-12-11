"""Shared overlay-geometry schema fields (phase B, task X1): `Placement`, the text `look` and
`accent`, `VideoClip.placements`, `Timeline.font_pack` and `checklist_at`. They default to None,
leave a stored timeline's dump byte-identical and are never shown to the LLM (code_only)."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import build_draft, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.derive import timeline_answer_schema
from vian_studio.planning.formats import (
    ACCENT_IDS,
    EFFECT_SLOTS,
    FONT_PACK_IDS,
    LOOK_IDS,
)
from vian_studio.planning.schemas import (
    PLACEMENT_MAX_ROTATION,
    Placement,
    PlanningContext,
    TextOverlay,
    TimelineDraft,
    VideoClip,
    json_schema_for,
    validate_output,
)

SCENES = make_bounds(24, length_ms=6000)
STORED = Path(__file__).parents[2] / "fixtures" / "planning" / "stored_timeline.json"
NEW_NAMES = ("placement", "placements", "accent", "font_pack", "checklist_at")


def ctx() -> PlanningContext:
    return PlanningContext(
        pillar="food_craving",
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format="story",
    )


def overlay(**fields: Any) -> TextOverlay:
    values: dict[str, Any] = {
        "text": "Phở bò Hà Nội",
        "start_ms": 0,
        "end_ms": 2000,
        "style": "body",
    }
    values.update(fields)
    return TextOverlay.model_validate(values)


def clip(**fields: Any) -> VideoClip:
    values: dict[str, Any] = {
        "scene_id": "scene-1",
        "source_in_ms": 10000,
        "source_out_ms": 12000,
        "timeline_in_ms": 0,
        "crop_mode": "smart_9_16",
        "transition_out": "cut",
    }
    values.update(fields)
    return validate_output(VideoClip, values, ctx())


def draft_with(**timeline_fields: Any) -> dict[str, Any]:
    raw = build_draft("food_craving", SCENES, video_format="story")
    raw["timeline"].update(timeline_fields)
    dumped: dict[str, Any] = validate_output(TimelineDraft, raw, ctx()).model_dump(mode="json")
    return dumped


# ---- Placement ------------------------------------------------------------------------------


def test_a_placement_has_a_centre_a_scale_of_one_and_no_rotation_by_default() -> None:
    placement = Placement(x=0.5, y=0.25)
    assert (placement.scale, placement.rotation) == (1.0, 0.0)


@pytest.mark.parametrize(
    "fields",
    [
        {"x": 0.0, "y": 0.0},
        {"x": 1.0, "y": 1.0},
        {"x": 0.5, "y": 0.5, "scale": 0.5},
        {"x": 0.5, "y": 0.5, "scale": 2.0},
        {"x": 0.5, "y": 0.5, "rotation": -30},
        {"x": 0.5, "y": 0.5, "rotation": 30},
    ],
)
def test_the_edges_of_every_range_are_accepted(fields: dict[str, float]) -> None:
    Placement.model_validate(fields)


@pytest.mark.parametrize(
    "fields",
    [
        {"x": -0.01, "y": 0.5},
        {"x": 1.01, "y": 0.5},
        {"x": 0.5, "y": -0.01},
        {"x": 0.5, "y": 1.01},
        {"x": 0.5, "y": 0.5, "scale": 0.49},
        {"x": 0.5, "y": 0.5, "scale": 2.01},
        {"x": 0.5, "y": 0.5, "rotation": -30.5},
        {"x": 0.5, "y": 0.5, "rotation": 31},
        {"y": 0.5},
        {"x": 0.5},
        {"x": 0.5, "y": 0.5, "size": 3},
    ],
)
def test_a_value_outside_a_range_or_an_unknown_key_is_rejected(fields: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        Placement.model_validate(fields)


def test_the_rotation_limit_is_one_constant_of_thirty_degrees() -> None:
    assert PLACEMENT_MAX_ROTATION == 30


# ---- TextOverlay ----------------------------------------------------------------------------


def test_an_overlay_without_the_new_fields_dumps_as_before() -> None:
    parsed = overlay()
    assert (parsed.placement, parsed.look, parsed.accent) == (None, None, None)
    assert parsed.model_dump(mode="json") == {
        "text": "Phở bò Hà Nội",
        "start_ms": 0,
        "end_ms": 2000,
        "style": "body",
        "position": None,
    }


def test_an_overlay_keeps_its_placement_look_and_accent() -> None:
    parsed = overlay(
        placement={"x": 0.4, "y": 0.7, "scale": 1.5, "rotation": -12}, look="16b", accent="beige"
    )
    dumped = parsed.model_dump(mode="json")
    assert dumped["placement"] == {"x": 0.4, "y": 0.7, "scale": 1.5, "rotation": -12.0}
    assert (dumped["look"], dumped["accent"]) == ("16b", "beige")
    assert overlay(**dumped) == parsed


def test_an_overlay_placement_outside_the_ranges_is_rejected() -> None:
    with pytest.raises(ValidationError):
        overlay(placement={"x": 0.5, "y": 0.5, "rotation": 45})


def test_the_text_looks_are_one_to_thirty_one_without_sixteen_plus_16b_and_16c() -> None:
    expected = {str(n) for n in range(1, 32)} - {"16"} | {"16b", "16c"}
    assert set(LOOK_IDS) == expected
    assert len(LOOK_IDS) == 32


@pytest.mark.parametrize("look", sorted({str(n) for n in range(1, 32)} - {"16"} | {"16b", "16c"}))
def test_every_allowed_look_is_accepted(look: str) -> None:
    assert overlay(look=look).look == look


@pytest.mark.parametrize("look", ["16", "0", "32", "16a", "16d", "neon", "", 5, "05"])
def test_a_look_outside_the_allow_list_is_rejected(look: Any) -> None:
    with pytest.raises(ValidationError):
        overlay(look=look)


def test_there_are_four_accents_and_an_unknown_one_is_rejected() -> None:
    assert len(ACCENT_IDS) == 4
    for accent in ACCENT_IDS:
        assert overlay(accent=accent).accent == accent
    with pytest.raises(ValidationError):
        overlay(accent="#ff0000")


# ---- VideoClip.placements -------------------------------------------------------------------


def test_a_clip_has_no_placements_by_default_and_the_dump_omits_them() -> None:
    parsed = clip()
    assert parsed.placements is None
    assert "placements" not in parsed.model_dump(mode="json")


def test_empty_placements_are_the_same_as_none() -> None:
    parsed = clip(placements={})
    assert parsed.placements is None
    assert "placements" not in parsed.model_dump(mode="json")


def test_the_effect_slots_are_sticker_glass_tag_steam_and_numeral() -> None:
    assert set(EFFECT_SLOTS) == {"sticker", "glass_tag", "steam", "numeral"}


def test_a_clip_keeps_a_placement_per_effect_slot() -> None:
    placements = {
        "sticker": {"x": 0.8, "y": 0.2, "scale": 1.0, "rotation": 10.0},
        "glass_tag": {"x": 0.5, "y": 0.8, "scale": 1.2, "rotation": 0.0},
    }
    parsed = clip(placements=placements)
    assert isinstance(parsed.placements, dict)
    assert set(parsed.placements) == {"sticker", "glass_tag"}
    assert parsed.model_dump(mode="json")["placements"] == placements


def test_a_placement_for_an_unknown_slot_or_out_of_range_is_rejected() -> None:
    with pytest.raises(ValidationError):
        clip(placements={"hook": {"x": 0.5, "y": 0.5}})
    with pytest.raises(ValidationError):
        clip(placements={"steam": {"x": 1.5, "y": 0.5}})


# ---- Timeline -------------------------------------------------------------------------------


def test_a_timeline_has_no_font_pack_or_checklist_position_by_default() -> None:
    timeline = draft_with()["timeline"]
    assert "font_pack" not in timeline and "checklist_at" not in timeline


def test_the_font_packs_are_the_house_font_and_nine_packs() -> None:
    assert FONT_PACK_IDS == ("vi_an", *(f"p{n}" for n in range(1, 10)))


@pytest.mark.parametrize("pack", FONT_PACK_IDS)
def test_a_timeline_keeps_its_font_pack_and_checklist_position(pack: str) -> None:
    where = {"x": 0.2, "y": 0.35, "scale": 0.8, "rotation": 0.0}
    timeline = draft_with(font_pack=pack, checklist_at=where)["timeline"]
    assert timeline["font_pack"] == pack
    assert timeline["checklist_at"] == where


def test_an_unknown_font_pack_is_rejected() -> None:
    with pytest.raises(ValidationError):
        draft_with(font_pack="p10")
    with pytest.raises(ValidationError):
        draft_with(font_pack="Arial")


def test_a_bad_checklist_position_is_rejected() -> None:
    with pytest.raises(ValidationError):
        draft_with(checklist_at={"x": 2, "y": 0.5})


# ---- stored data and the LLM schema ---------------------------------------------------------


def test_the_stored_timeline_still_round_trips_byte_for_byte() -> None:
    stored = json.loads(STORED.read_text(encoding="utf-8"))
    again = validate_output(TimelineDraft, stored, ctx()).model_dump(mode="json")
    assert json.dumps(again, ensure_ascii=False) == json.dumps(stored, ensure_ascii=False)
    assert not any(name in json.dumps(again) for name in NEW_NAMES)


def test_the_llm_never_sees_the_new_fields() -> None:
    for schema in (json_schema_for(TimelineDraft), timeline_answer_schema()):
        text = json.dumps(schema)
        for name in NEW_NAMES:
            assert f'"{name}"' not in text, name
        assert '"look"' in text  # the clip look stays; only the overlay's look is hidden
        assert "code_only" not in text


def test_the_overlay_look_is_hidden_but_the_clip_look_is_not() -> None:
    schema = json_schema_for(TimelineDraft)
    tracks = schema["properties"]["timeline"]["properties"]["tracks"]["properties"]
    assert "look" not in tracks["text"]["items"]["properties"]
    assert "look" in tracks["video"]["items"]["properties"]
