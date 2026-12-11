"""Fields code derives are marked `derived`: the compact schema hides them, the normal schema and
every stored timeline stay exactly as they were."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import FORMAT_PLANS, build_draft, dish_claims, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.derive import DERIVED_FIELDS, timeline_answer_schema
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import (
    Beat,
    ConceptBatch,
    PlanningContext,
    Timeline,
    TimelineDraft,
    VideoClip,
    json_schema_for,
    validate_output,
)

SCENES = make_bounds(24, length_ms=6000)
STORED = Path(__file__).parents[2] / "fixtures" / "planning" / "stored_timeline.json"


def walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def properties_of(schema: dict[str, Any], *path: str) -> dict[str, Any]:
    node = schema
    for step in path:
        node = node["properties"][step] if step != "[]" else node["items"]
    result: dict[str, Any] = node["properties"]
    return result


def ctx(video_format: str | None, pillar: str) -> PlanningContext:
    return PlanningContext(
        pillar=pillar,
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format=video_format,
    )


# ---- the markers ----------------------------------------------------------------------------


def test_the_derived_markers_are_exactly_the_planned_nine() -> None:
    found = {
        f"{model.__name__}.{name}"
        for model in (Timeline, VideoClip, Beat)
        for name, info in model.model_fields.items()
        if isinstance(info.json_schema_extra, dict) and info.json_schema_extra.get("derived")
    }
    assert found == DERIVED_FIELDS
    assert len(DERIVED_FIELDS) == 9


# ---- the normal schema is unchanged ---------------------------------------------------------


def test_the_normal_schema_still_lists_every_derived_field_and_never_the_marker() -> None:
    schema = json_schema_for(TimelineDraft)
    assert "derived" not in json.dumps(schema)
    assert "code_only" not in json.dumps(schema)
    beat = properties_of(schema, "beats", "[]")
    assert list(beat) == ["role", "start_ms", "end_ms", "description", "scene_ids"]
    assert schema["properties"]["beats"]["items"]["required"] == list(beat)
    timeline = properties_of(schema, "timeline")
    for name in ("schema_version", "concept_id", "pillar", "target_duration_ms"):
        assert name in timeline and name in schema["properties"]["timeline"]["required"]
    clip = properties_of(schema, "timeline", "tracks", "video", "[]")
    assert "timeline_in_ms" in clip and "crop_mode" in clip
    assert "numeral" not in clip  # code_only, as before


def test_the_other_schemas_do_not_change() -> None:
    assert json_schema_for(ConceptBatch) == json_schema_for(ConceptBatch, hide_derived=True)


# ---- the compact schema ---------------------------------------------------------------------


def test_hiding_derived_drops_the_nine_names_from_properties_and_required() -> None:
    schema = json_schema_for(TimelineDraft, hide_derived=True)
    assert "derived" not in json.dumps(schema)
    timeline = schema["properties"]["timeline"]
    assert not {"schema_version", "concept_id", "pillar", "target_duration_ms"} & set(
        timeline["properties"]
    )
    assert not {"schema_version", "concept_id", "pillar", "target_duration_ms"} & set(
        timeline["required"]
    )
    clip = properties_of(schema, "timeline", "tracks", "video", "[]")
    clip_node = timeline["properties"]["tracks"]["properties"]["video"]["items"]
    assert not {"timeline_in_ms", "crop_mode", "numeral"} & set(clip)
    assert not {"timeline_in_ms", "crop_mode"} & set(clip_node["required"])
    assert {"scene_id", "source_in_ms", "source_out_ms", "transition_out"} <= set(
        clip_node["required"]
    )
    beat_node = schema["properties"]["beats"]["items"]
    assert set(properties_of(schema, "beats", "[]")) == {"role", "description"}
    assert set(beat_node["required"]) == {"role", "description"}


def test_start_and_end_stay_on_text_overlays_and_motion_stays_on_clips() -> None:
    schema = json_schema_for(TimelineDraft, hide_derived=True)
    text = properties_of(schema, "timeline", "tracks", "text", "[]")
    assert {"start_ms", "end_ms", "text", "style"} <= set(text)
    clip = properties_of(schema, "timeline", "tracks", "video", "[]")
    assert {"motion", "look", "layout", "panels", "sticker"} <= set(clip)


def test_every_required_name_is_a_property_in_both_schemas() -> None:
    for schema in (json_schema_for(TimelineDraft), timeline_answer_schema()):
        for node in walk(schema):
            if "properties" in node and "required" in node:
                assert set(node["required"]) <= set(node["properties"])


def test_the_answer_schema_asks_a_beat_for_role_clips_and_description() -> None:
    schema = timeline_answer_schema()
    beat = schema["properties"]["beats"]["items"]
    assert list(beat["properties"]) == ["role", "clips", "description"]
    assert beat["required"] == ["role", "clips", "description"]
    assert beat["additionalProperties"] is False
    clips = beat["properties"]["clips"]
    assert (clips["type"], clips["minimum"], clips["maximum"]) == ("integer", 1, 40)
    assert "consecutive clips of tracks.video" in clips["description"]
    timeline = properties_of(schema, "timeline")
    assert not {"schema_version", "concept_id", "pillar", "target_duration_ms"} & set(timeline)
    clip = properties_of(schema, "timeline", "tracks", "video", "[]")
    assert not {"timeline_in_ms", "crop_mode"} & set(clip)
    assert "derived" not in json.dumps(schema)


def test_the_answer_schema_is_smaller_than_the_normal_one() -> None:
    assert len(json.dumps(timeline_answer_schema())) < len(
        json.dumps(json_schema_for(TimelineDraft))
    )


# ---- stored timelines keep their shape ------------------------------------------------------


def dumped(data: dict[str, Any], video_format: str | None, pillar: str) -> dict[str, Any]:
    result: dict[str, Any] = validate_output(
        TimelineDraft, data, ctx(video_format, pillar)
    ).model_dump(mode="json")
    return result


@pytest.mark.parametrize("key", list(FORMAT_PLANS))
def test_a_valid_draft_of_every_format_dumps_all_the_stored_fields(key: str) -> None:
    pillar = FORMATS[key].pillars[0]
    raw = build_draft(pillar, SCENES, video_format=key)
    if key == "top3":
        items = [beat for beat in raw["beats"] if beat["role"] == "item"]
        raw["timeline"]["claims"] = dish_claims(
            [
                (b["scene_ids"][0], d)
                for b, d in zip(items, ("Cá kho tộ", "Thịt kho", "Canh"), strict=True)
            ]
        )
    first = dumped(raw, key, pillar)
    assert dumped(first, key, pillar) == first  # stored data validates and dumps identically
    assert [set(beat) for beat in first["beats"]] == [
        {"role", "start_ms", "end_ms", "description", "scene_ids"}
    ] * len(first["beats"])
    timeline = first["timeline"]
    assert {"schema_version", "concept_id", "pillar", "target_duration_ms"} <= set(timeline)
    for clip in timeline["tracks"]["video"]:
        assert {"timeline_in_ms", "crop_mode"} <= set(clip)


def test_a_stored_timeline_with_panels_round_trips_byte_for_byte() -> None:
    stored = json.loads(STORED.read_text(encoding="utf-8"))
    assert any(clip.get("panels") for clip in stored["timeline"]["tracks"]["video"])
    again = dumped(stored, "story", "food_craving")
    assert json.dumps(again, ensure_ascii=False) == json.dumps(stored, ensure_ascii=False)
