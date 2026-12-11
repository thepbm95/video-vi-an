"""T11g: `TextOverlay.origin` and `VideoClip.annotations` are code-only, leave a stored timeline's
dump byte-identical and are checked by the planning schema (a ring or arrow's window, its text)."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import build_draft, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.derive import timeline_answer_schema
from vian_studio.planning.schemas import (
    Annotation,
    PlanningContext,
    TextOverlay,
    TimelineDraft,
    VideoClip,
    json_schema_for,
    validate_output,
)

SCENES = make_bounds(24, length_ms=6000)
STORED = Path(__file__).parents[2] / "fixtures" / "planning" / "stored_timeline.json"
PLACE = {"x": 0.5, "y": 0.5}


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
    values: dict[str, Any] = {"text": "Phở bò", "start_ms": 0, "end_ms": 2000, "style": "body"}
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


def ring(**fields: Any) -> dict[str, Any]:
    return {"kind": "ring", "placement": PLACE, **fields}


def test_the_stored_timeline_round_trips_without_the_new_fields() -> None:
    stored = json.loads(STORED.read_text(encoding="utf-8"))
    again = validate_output(TimelineDraft, stored, ctx()).model_dump(mode="json")
    text = json.dumps(again, ensure_ascii=False)
    assert text == json.dumps(stored, ensure_ascii=False)
    assert '"origin"' not in text and '"annotations"' not in text


def test_origin_is_dropped_from_the_dump_unless_a_person_set_it() -> None:
    assert "origin" not in overlay().model_dump(mode="json")
    assert overlay(origin="ai").model_dump(mode="json")["origin"] == "ai"
    assert overlay(origin="user").model_dump(mode="json")["origin"] == "user"
    with pytest.raises(ValidationError):
        overlay(origin="robot")


def test_annotations_default_to_none_and_an_empty_list_is_none() -> None:
    assert clip().annotations is None
    assert "annotations" not in clip().model_dump(mode="json")
    assert clip(annotations=[]).annotations is None


def test_a_ring_dumps_only_what_differs_from_its_defaults() -> None:
    made = clip(annotations=[ring()])
    assert made.model_dump(mode="json")["annotations"] == [
        {"kind": "ring", "placement": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0}}
    ]
    full = Annotation.model_validate(ring(aspect=1.6, start_ms=200, end_ms=900, draw_on=False))
    dumped = full.model_dump(mode="json")
    assert dumped["aspect"] == 1.6 and dumped["draw_on"] is False and dumped["start_ms"] == 200


@pytest.mark.parametrize("aspect", [0.49, 2.01])
def test_the_aspect_stays_between_half_and_double(aspect: float) -> None:
    with pytest.raises(ValidationError):
        Annotation.model_validate(ring(aspect=aspect))


def test_two_annotations_per_clip_at_most() -> None:
    assert len(clip(annotations=[ring(), ring()]).annotations or []) == 2
    with pytest.raises(ValidationError):
        clip(annotations=[ring(), ring(), ring()])


def test_the_window_lies_inside_the_clip_and_is_ordered() -> None:
    with pytest.raises(ValidationError, match="outside the clip"):
        clip(annotations=[ring(end_ms=2500)])
    with pytest.raises(ValidationError, match="outside the clip"):
        clip(annotations=[ring(start_ms=2000, end_ms=2100)])
    with pytest.raises(ValidationError, match="greater than start_ms"):
        Annotation.model_validate(ring(start_ms=900, end_ms=900))


def test_a_ring_has_no_text_or_target_and_an_arrow_from_a_text_needs_a_target() -> None:
    with pytest.raises(ValidationError, match="only used with kind 'arrow'"):
        Annotation.model_validate(ring(target=PLACE))
    with pytest.raises(ValidationError, match="needs a target"):
        Annotation.model_validate({"kind": "arrow", "placement": PLACE, "text_ref": 0})
    arrow = Annotation.model_validate(
        {"kind": "arrow", "placement": PLACE, "text_ref": 0, "target": {"x": 0.3, "y": 0.6}}
    )
    assert arrow.target is not None and arrow.target.y == 0.6


def test_only_one_panel_clips_take_annotations() -> None:
    with pytest.raises(ValidationError, match="one-panel"):
        clip(
            layout="split2",
            panels=[{"scene_id": "scene-2", "source_in_ms": 10000, "source_out_ms": 12000}],
            annotations=[ring()],
        )


def test_the_text_of_an_arrow_must_exist() -> None:
    raw = build_draft("food_craving", SCENES, video_format="story")
    count = len(raw["timeline"]["tracks"]["text"])
    arrow = {
        "kind": "arrow",
        "placement": PLACE,
        "text_ref": count,
        "target": {"x": 0.4, "y": 0.6},
    }
    raw["timeline"]["tracks"]["video"][0]["annotations"] = [arrow]
    with pytest.raises(ValidationError, match="points at text"):
        validate_output(TimelineDraft, raw, ctx())
    arrow["text_ref"] = count - 1
    kept = validate_output(TimelineDraft, raw, ctx())
    assert kept.timeline.tracks.video[0].annotations is not None


def test_the_llm_never_sees_origin_or_annotations() -> None:
    for schema in (json_schema_for(TimelineDraft), timeline_answer_schema()):
        text = json.dumps(schema)
        assert '"origin"' not in text and '"annotations"' not in text
        assert "code_only" not in text
