"""The switch (settings.planning_compact_answer) through the planner and the service: off, the
request is exactly today's; on, the model gets the compact schema and prompt, the run says so,
and a draft is stored in the same shape either way."""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import build_draft
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_derived_flow import (
    BOUNDS,
    compact,
    full_story,
    request_for,
)
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.models import AiRun
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.derive import timeline_answer_schema
from vian_studio.planning.prompts import TIMELINE_PROMPT_VERSION, read_data_block
from vian_studio.planning.schemas import TimelineDraft, json_schema_for
from vian_studio.planning.service import ClaudeInvalidOutputError, ClaudePlanner

FORBIDDEN = ("timeline_in_ms", "crop_mode", "target_duration_ms", "schema_version")


def settings_with(tmp_path: Path, on: bool) -> Settings:
    return make_settings(
        tmp_path, planning_seed=7, claude_max_images=12, planning_compact_answer=on
    )


def planner(tmp_path: Path, on: bool, *answers: Any) -> tuple[ClaudePlanner, FakeClaudeClient]:
    client = FakeClaudeClient(*answers)
    return ClaudePlanner(client, settings_with(tmp_path, on)), client


def dump(draft: TimelineDraft) -> str:
    return json.dumps(draft.model_dump(mode="json"), ensure_ascii=False)


def test_off_the_model_gets_the_normal_schema_prompt_and_version(tmp_path: Path) -> None:
    pl, client = planner(tmp_path, False, full_story())
    pl.build_timeline(request_for("story"))
    request = client.requests[0]
    assert request.schema == json_schema_for(TimelineDraft)
    assert request.prompt_version == TIMELINE_PROMPT_VERSION
    assert "timeline_in_ms" in request.prompt and "scene_ids" in request.prompt
    assert pl.take_runs()[0].prompt_version == TIMELINE_PROMPT_VERSION


def test_on_the_model_gets_the_compact_schema_prompt_and_version(tmp_path: Path) -> None:
    pl, client = planner(tmp_path, True, compact(full_story()))
    pl.build_timeline(request_for("story"))
    request = client.requests[0]
    assert request.schema == timeline_answer_schema()
    assert request.prompt_version == f"{TIMELINE_PROMPT_VERSION}+compact"
    for word in FORBIDDEN:
        assert word not in request.prompt, word
        assert word not in json.dumps(request.schema), word
    assert "start_ms" not in json.dumps(request.schema["properties"]["beats"])
    assert pl.take_runs()[0].prompt_version == f"{TIMELINE_PROMPT_VERSION}+compact"


def test_the_two_states_store_the_same_draft(tmp_path: Path) -> None:
    (tmp_path / "off").mkdir()
    (tmp_path / "on").mkdir()
    off, _ = planner(tmp_path / "off", False, full_story())
    on, _ = planner(tmp_path / "on", True, compact(full_story()))
    assert dump(on.build_timeline(request_for("story"))) == dump(
        off.build_timeline(request_for("story"))
    )


def test_the_input_hash_tells_the_states_apart(tmp_path: Path) -> None:
    (tmp_path / "off").mkdir()
    (tmp_path / "on").mkdir()
    off, _ = planner(tmp_path / "off", False, full_story())
    on, _ = planner(tmp_path / "on", True, compact(full_story()))
    off.build_timeline(request_for("story"))
    on.build_timeline(request_for("story"))
    assert off.take_runs()[0].input_hash != on.take_runs()[0].input_hash


def test_on_a_full_answer_is_still_accepted(tmp_path: Path) -> None:
    (tmp_path / "off").mkdir()
    (tmp_path / "on").mkdir()
    on, _ = planner(tmp_path / "on", True, full_story())
    off, _ = planner(tmp_path / "off", False, full_story())
    assert dump(on.build_timeline(request_for("story"))) == dump(
        off.build_timeline(request_for("story"))
    )


def test_on_the_repair_keeps_the_compact_wording(tmp_path: Path) -> None:
    bad = compact(full_story())
    bad["timeline"]["tracks"]["video"][0]["scene_id"] = "scene-invented"
    pl, client = planner(tmp_path, True, bad, compact(full_story()))
    pl.build_timeline(request_for("story"))
    repair = client.requests[1]
    assert repair.schema == timeline_answer_schema()
    assert repair.prompt_version == f"{TIMELINE_PROMPT_VERSION}+compact"
    assert json.loads(read_data_block(repair.prompt, "previous_answer")) == bad
    assert "scene_ids" not in read_data_block(repair.prompt, "previous_answer")


def test_on_a_top3_repair_advises_replacing_the_clip(tmp_path: Path) -> None:
    # top3 needs three named dishes: an answer with none is repaired once, then refused
    answer = compact(build_draft("food_craving", BOUNDS, video_format="top3"))
    pl, client = planner(tmp_path, True, answer, answer)
    with pytest.raises(ClaudeInvalidOutputError, match="names no dish"):
        pl.build_timeline(request_for("top3"))
    assert "thay clip của beat đó bằng một cảnh có verified_dishes." in client.requests[1].prompt


# ---- through the service --------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return settings_with(tmp_path, True)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def test_on_the_service_stores_a_normal_draft_and_records_the_version(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    world = World(settings, factory, FakeEmbedder())
    world.scenes(20)

    def answer(request: ClaudeRequest) -> dict[str, Any]:
        assert request.schema == timeline_answer_schema()
        return compact(timeline_for(request))

    client = FakeClaudeClient(concepts_for, answer)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    report = timeline.validation_report
    assert report is not None
    assert report["prompt_version"] == f"{TIMELINE_PROMPT_VERSION}+compact"
    assert "derived" not in report
    assert all(
        set(beat) == {"role", "start_ms", "end_ms", "description", "scene_ids"}
        for beat in report["beats"]
    )
    assert {"schema_version", "concept_id", "target_duration_ms"} <= set(timeline.data)
    assert all(
        {"timeline_in_ms", "crop_mode"} <= set(clip) for clip in timeline.data["tracks"]["video"]
    )
    with factory() as session:
        versions = {run.purpose: run.prompt_version for run in session.scalars(select(AiRun)).all()}
    assert versions["timeline_build"] == f"{TIMELINE_PROMPT_VERSION}+compact"
    assert "+compact" not in versions["concept_generate"]


# ---- the switch per provider (P6-fix): on for agy and codex, off for Claude ---------------------


@pytest.mark.parametrize(
    ("provider", "on"),
    [
        ("claude_cli", False),
        ("claude", False),
        ("codex_cli", True),
        ("agy_cli", True),
        ("fake", False),
    ],
)
def test_the_compact_answer_follows_the_provider(tmp_path: Path, provider: str, on: bool) -> None:
    answer = compact(full_story()) if on else full_story()
    pl, client = planner(tmp_path, False, answer)  # planning_compact_answer itself stays off
    client.provider = provider
    pl.build_timeline(request_for("story"))
    request = client.requests[0]
    assert request.prompt_version.endswith("+compact") is on
    assert (request.schema == timeline_answer_schema()) is on
    assert pl.take_runs()[0].prompt_version.endswith("+compact") is on


def test_a_provider_entry_beats_the_global_switch_and_other_providers_follow_it(
    tmp_path: Path,
) -> None:
    settings = make_settings(
        tmp_path, planning_compact_answer=True, planning_compact_by_provider={"codex": False}
    )
    for provider, on in (("codex_cli", False), ("agy_cli", True), ("claude_cli", True)):
        client = FakeClaudeClient(compact(full_story()) if on else full_story())
        client.provider = provider
        ClaudePlanner(client, settings).build_timeline(request_for("story"))
        assert client.requests[0].prompt_version.endswith("+compact") is on, provider
