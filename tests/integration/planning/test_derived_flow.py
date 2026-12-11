"""The planner's answer is expanded by `fill_derived` before it is validated: a compact answer
and the equivalent full answer store the same draft, the repair shows the model its own answer,
and what code adjusted is recorded."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import build_draft, concept, make_bounds
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.derive import fill_derived
from vian_studio.planning.prompts import ShortlistScene, TimelineRequest, read_data_block
from vian_studio.planning.schemas import ConceptBatch, ConceptDraft, TimelineDraft, json_schema_for
from vian_studio.planning.service import ClaudeInvalidOutputError, ClaudePlanner

BOUNDS = make_bounds(24, length_ms=6000)


def compact(full: dict[str, Any]) -> dict[str, Any]:
    """The answer without the bookkeeping: beats say how many clips they cover."""
    data = copy.deepcopy(full)
    timeline = data["timeline"]
    for key in ("schema_version", "concept_id", "pillar", "target_duration_ms"):
        del timeline[key]
    for clip in timeline["tracks"]["video"]:
        del clip["timeline_in_ms"], clip["crop_mode"]
    data["beats"] = [
        {"role": b["role"], "clips": len(b["scene_ids"]), "description": b["description"]}
        for b in full["beats"]
    ]
    return data


def request_for(video_format: str | None = None) -> TimelineRequest:
    return TimelineRequest(
        concept_id="concept-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=tuple(
            ShortlistScene(
                scene_id,
                bounds.source_video_id,
                bounds.start_ms,
                bounds.end_ms,
                0.5,
                transcript="múc canh nóng hổi",
            )
            for scene_id, bounds in BOUNDS.items()
        ),
        voiceover_allowed=False,
        dish_checker=verified_checker,
        menu_terms=dict(NEUTRAL_MENU_TERMS),
        video_format=video_format,
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


def planner(settings: Settings, *answers: Any) -> tuple[ClaudePlanner, FakeClaudeClient]:
    client = FakeClaudeClient(*answers)
    return ClaudePlanner(client, settings), client


def full_story() -> dict[str, Any]:
    return build_draft("food_craving", BOUNDS, video_format="story")


def dump(draft: TimelineDraft) -> dict[str, Any]:
    result: dict[str, Any] = draft.model_dump(mode="json")
    return result


def previous_answer_of(request: ClaudeRequest) -> Any:
    return json.loads(read_data_block(request.prompt, "previous_answer"))


# ---- compact equals full --------------------------------------------------------------------


def test_a_compact_answer_stores_the_same_draft_as_the_full_answer(settings: Settings) -> None:
    full_planner, _ = planner(settings, full_story())
    compact_planner, _ = planner(settings, compact(full_story()))
    from_full = full_planner.build_timeline(request_for("story"))
    from_compact = compact_planner.build_timeline(request_for("story"))
    assert dump(from_compact) == dump(from_full)
    assert json.dumps(dump(from_compact)) == json.dumps(dump(from_full))
    assert compact_planner.derived_notes == full_planner.derived_notes == []


def test_the_model_still_sees_the_normal_schema(settings: Settings) -> None:
    pl, client = planner(settings, full_story())
    pl.build_timeline(request_for("story"))
    assert client.requests[0].schema == json_schema_for(TimelineDraft)


# ---- repair ---------------------------------------------------------------------------------


def test_the_repair_shows_the_model_its_own_compact_answer(settings: Settings) -> None:
    bad = compact(full_story())
    bad["timeline"]["tracks"]["video"][1]["scene_id"] = "scene-invented"
    pl, client = planner(settings, bad, compact(full_story()))
    draft = pl.build_timeline(request_for("story"))
    assert len(client.requests) == 2
    assert dump(draft) == dump(
        planner(settings, full_story())[0].build_timeline(request_for("story"))
    )
    shown = previous_answer_of(client.requests[1])
    assert shown == bad  # exactly what the model wrote
    assert all("scene_ids" not in beat for beat in shown["beats"])
    assert all("timeline_in_ms" not in clip for clip in shown["timeline"]["tracks"]["video"])
    assert "unknown scene_id 'scene-invented'" in client.requests[1].prompt


def test_a_full_answer_is_shown_back_as_it_was_written(settings: Settings) -> None:
    bad = full_story()
    bad["timeline"]["tracks"]["video"][1]["scene_id"] = "scene-invented"
    bad["beats"][1]["scene_ids"] = ["scene-invented"]
    pl, client = planner(settings, bad, full_story())
    pl.build_timeline(request_for("story"))
    assert previous_answer_of(client.requests[1]) == bad


def test_an_invalid_json_answer_is_repaired_from_its_text(settings: Settings) -> None:
    pl, client = planner(settings, "{not json", compact(full_story()))
    pl.build_timeline(request_for("story"))
    assert "{not json" in client.requests[1].prompt


def test_the_range_error_names_the_clips_not_target_duration_ms(settings: Settings) -> None:
    plan = (("hook", 2000), ("preparation", 2000), ("food", 2000), ("experience", 2000),
            ("interaction", 2000))  # fmt: skip
    short = build_draft("food_craving", BOUNDS, plan=plan)
    pl, client = planner(settings, compact(short), compact(full_story()))
    pl.build_timeline(request_for(None))
    errors = read_data_block(client.requests[1].prompt, "errors")
    assert (
        "timeline.tracks.video: the clips last 10000 ms in total; a video lasts 15000-60000 ms; "
        "add or remove clips" in errors
    )
    assert not any("target_duration_ms" in error for error in errors)


def test_notes_join_the_repair_errors_when_a_rule_fails_after_an_adjustment(
    settings: Settings,
) -> None:
    plan = (("hook", 2000), *((("detail", 3000),) * 7), ("resolution", 3000))
    full = build_draft("food_craving", BOUNDS, plan=plan)
    answer = compact(full)
    answer["beats"][1]["clips"] = 6  # one clip short: code gives it to the largest beat
    pl, client = planner(settings, answer, answer)
    with pytest.raises(ClaudeInvalidOutputError):  # the repair makes the same mistake
        pl.build_timeline(request_for("slow_closeup"))
    errors = read_data_block(client.requests[1].prompt, "errors")
    assert any("needs 3-6 'detail' clips; got 7" in e for e in errors)
    assert any(
        e.startswith("note (auto-adjusted): beat clips added up to 8 but tracks.video has 9 clips")
        and "'detail' (1) adjusted by +1" in e
        for e in errors
    )


# ---- notes per attempt ----------------------------------------------------------------------


def miscounted() -> dict[str, Any]:
    answer = compact(full_story())
    answer["beats"][2]["clips"] = 2  # food has 3 clips
    return answer


def test_derived_notes_describe_the_kept_attempt(settings: Settings) -> None:
    pl, _ = planner(settings, miscounted())
    pl.build_timeline(request_for("story"))
    assert len(pl.derived_notes) == 1 and "'food' (2) adjusted by +1" in pl.derived_notes[0]
    clean, _ = planner(settings, compact(full_story()))
    clean.build_timeline(request_for("story"))
    assert clean.derived_notes == []


def test_notes_follow_the_attempt_that_is_kept(settings: Settings) -> None:
    ctx = planner(settings)[0].timeline_context(request_for("story"))
    softly = lambda draft: ["too similar to a recent draft"]  # noqa: E731

    def run(second: Any) -> ClaudePlanner:
        pl, _ = planner(settings, miscounted(), second)
        pl._structured(
            TimelineDraft,
            ctx,
            purpose="timeline_build",
            prompt_version="v",
            prompt="p",
            images=(),
            model=None,
            soft_check=softly,
            prepare=lambda data: fill_derived(data, ctx),
        )
        return pl

    repaired = run(compact(full_story()))  # the repair is kept, and it needed no adjustment
    assert repaired.derived_notes == []
    fallback = run(RuntimeError("the repair crashed"))  # the first valid answer is kept
    assert len(fallback.derived_notes) == 1 and "adjusted by +1" in fallback.derived_notes[0]


# ---- other calls ----------------------------------------------------------------------------


def test_the_concept_call_is_untouched(settings: Settings) -> None:
    batch = {"concepts": [concept("food_craving", i) for i in (1, 2, 3)]}
    pl, client = planner(settings, batch)
    from vian_studio.planning.prompts import ConceptRequest

    pl.generate_concepts(
        ConceptRequest(pillar="food_craving", pillar_mix={"food_craving": 1.0}, brand_brief="b")
    )
    assert client.requests[0].schema == json_schema_for(ConceptBatch)
    assert pl.derived_notes == []


# ---- through the service --------------------------------------------------------------------


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def test_the_report_lists_the_adjustments_only_when_there_were_some(world: World) -> None:
    world.scenes(20)

    def clean(request: ClaudeRequest) -> dict[str, Any]:
        return compact(timeline_for(request))

    def off_by_one(request: ClaudeRequest) -> dict[str, Any]:
        answer = clean(request)
        largest = max(answer["beats"], key=lambda beat: beat["clips"])
        largest["clips"] -= 1
        return answer

    client = FakeClaudeClient(concepts_for, clean, concepts_for, off_by_one)
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    second = service.create_draft(ContentPillar.FOOD_CRAVING)
    assert first.validation_report is not None and second.validation_report is not None
    assert "derived" not in first.validation_report
    notes = second.validation_report["derived"]
    assert len(notes) == 1 and "adjusted by +1" in notes[0]
    assert [b["role"] for b in first.validation_report["beats"]]
    assert all(
        set(beat) == {"role", "start_ms", "end_ms", "description", "scene_ids"}
        for beat in second.validation_report["beats"]
    )
