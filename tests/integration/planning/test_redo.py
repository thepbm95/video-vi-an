"""Làm lại kịch bản: the same idea, the clips it remembers and its format, one timeline call,
the reported scenes left out of this shortlist; the reported script is kept."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, happy_client, timeline_for

from vian_studio.api.routes.feedback import _delete_script
from vian_studio.config import Settings
from vian_studio.domain.enums import (
    BrandSnapshotStatus,
    ConceptStatus,
    ContentPillar,
    JobKind,
    JobStatus,
    TimelineValidationStatus,
)
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import BrandSnapshot, Concept, Job, Script, Timeline
from vian_studio.planning.service import (
    MenuNotApprovedError,
    NotEnoughScenesError,
    PlanningError,
    make_concept_generate_handler,
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def clip_ids(timeline: Any) -> list[str]:
    return [clip["scene_id"] for clip in timeline.data["tracks"]["video"]]


def test_redo_rewrites_the_same_idea_with_one_call_without_the_reported_scenes(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    reported = frozenset(uuid.UUID(s) for s in clip_ids(first)[:2])
    before = len(client.requests)
    client.queue(timeline_for)

    redone = service.redo_script(first.id, reported)

    assert [r.purpose for r in client.requests[before:]] == ["timeline_build"]
    assert redone.id != first.id
    assert redone.data["concept_id"] == first.data["concept_id"]
    assert redone.validation_report is not None and first.validation_report is not None
    assert redone.validation_report["format"] == first.validation_report["format"]
    assert redone.validation_report["redo_of"] == str(first.id)
    assert sorted(redone.validation_report["redo_excluded_scenes"]) == sorted(
        str(s) for s in reported
    )
    shortlist = {s["scene_id"] for s in block(client.requests[-1], "shortlist")}
    assert not shortlist & {str(s) for s in reported}
    with factory() as session:
        assert session.get(Timeline, first.id) is not None  # the reported script is kept
        concept_id = uuid.UUID(first.data["concept_id"])
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.VALIDATED
        scripts = select(func.count()).select_from(Script).where(Script.concept_id == concept_id)
        assert session.scalar(scripts) == 2


def test_redo_stays_inside_the_clips_the_idea_remembers(world: World) -> None:
    world.scenes(40)
    service = world.service(happy_client())
    picked = world.sources[:2]
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    client = FakeClaudeClient(timeline_for)
    world.service(client).redo_script(first.id)
    sources = {s["source_video_id"] for s in block(client.requests[0], "shortlist")}
    assert sources and sources <= {str(s) for s in picked}


def test_a_failed_redo_leaves_the_idea_scripted(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    client.queue(RuntimeError("Claude is down"))
    with pytest.raises(RuntimeError):
        service.redo_script(first.id)
    with factory() as session:
        concept = session.get(Concept, uuid.UUID(first.data["concept_id"]))
        assert concept is not None and concept.status is ConceptStatus.VALIDATED


def test_a_failed_redo_never_leaves_the_idea_stuck_in_scripting(
    world: World, factory: sessionmaker[Session]
) -> None:
    """Task 6 review: the idea has a stored script, so a failed redo restores VALIDATED even when
    the status it read was SCRIPTING (an overlapping or crashed earlier run)."""
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    concept_id = uuid.UUID(first.data["concept_id"])
    with factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        concept.status = ConceptStatus.SCRIPTING
        session.commit()
    client.queue(RuntimeError("Claude is down"))
    with pytest.raises(RuntimeError):
        service.redo_script(first.id)
    with factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.VALIDATED


def test_a_queued_redo_survives_deleting_the_reported_script(
    world: World, factory: sessionmaker[Session]
) -> None:
    """Manager decision (Task 8 fix 1): the job carries the idea, so "Gửi và xoá kịch bản" after
    "Gửi và làm lại" still gets the rewrite, inside the clips the idea remembers."""
    world.scenes(40)
    service = world.service(happy_client())
    picked = world.sources[:2]
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    concept_id = uuid.UUID(first.data["concept_id"])
    reported = sorted(clip_ids(first)[:2])
    job = JobService(factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "redo_of_timeline_id": str(first.id),
            "exclude_scene_ids": reported,
            "concept_id": str(concept_id),
        },
        dedupe_key=f"redo:{concept_id}",
    )
    with factory() as session:  # "Gửi và xoá kịch bản" while the rewrite waits
        timeline = session.get(Timeline, first.id)
        assert timeline is not None
        _delete_script(session, timeline)
        session.commit()
        assert session.get(Timeline, first.id) is None

    client = FakeClaudeClient(timeline_for)
    runner = JobRunner(world.settings, factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    assert runner.run_once()

    with factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED, done and done.last_error
        assert done.result is not None
        redone = session.get(Timeline, uuid.UUID(done.result["timeline_id"]))
        assert redone is not None and redone.data["concept_id"] == str(concept_id)
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.VALIDATED
    assert [r.purpose for r in client.requests] == ["timeline_build"]
    shortlist = block(client.requests[0], "shortlist")
    assert not {s["scene_id"] for s in shortlist} & set(reported)
    sources = {s["source_video_id"] for s in shortlist}
    assert sources and sources <= {str(s) for s in picked}


def test_redo_of_a_script_that_is_gone_fails_in_plain_words(world: World) -> None:
    world.scenes(10)
    with pytest.raises(PlanningError, match="không còn"):
        world.service(FakeClaudeClient()).redo_script(uuid.uuid4())


def test_the_redo_job_runs_redo_script(world: World) -> None:
    calls: list[tuple[uuid.UUID, frozenset[uuid.UUID], uuid.UUID | None]] = []

    class FakeTimeline:
        id = uuid.UUID(int=3)
        data = {"pillar": "food_craving", "concept_id": str(uuid.UUID(int=4))}
        validation_status = TimelineValidationStatus.VALID

    class FakePlanning:
        def redo_script(
            self,
            timeline_id: uuid.UUID,
            exclude_scene_ids: frozenset[uuid.UUID] = frozenset(),
            *,
            concept_id: uuid.UUID | None = None,
        ) -> FakeTimeline:
            calls.append((timeline_id, exclude_scene_ids, concept_id))
            return FakeTimeline()

    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: FakePlanning())
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "redo_of_timeline_id": str(uuid.UUID(int=1)),
            "exclude_scene_ids": [str(uuid.UUID(int=7))],
            "concept_id": str(uuid.UUID(int=4)),
        },
        dedupe_key="redo:1",
    )
    assert runner.run_once()
    assert calls == [(uuid.UUID(int=1), frozenset({uuid.UUID(int=7)}), uuid.UUID(int=4))]
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED, done and done.last_error
        assert done.result is not None
        assert done.result["redo_of"] == str(uuid.UUID(int=1))
        assert done.result["timeline_id"] == str(uuid.UUID(int=3))


def test_redo_without_enough_scenes_left_is_refused_before_any_claude_call(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    before = len(client.requests)
    with pytest.raises(NotEnoughScenesError):
        service.redo_script(first.id, frozenset(world.scene_ids))
    assert len(client.requests) == before
    with factory() as session:
        concept = session.get(Concept, uuid.UUID(first.data["concept_id"]))
        assert concept is not None and concept.status is ConceptStatus.VALIDATED


def test_redo_needs_an_approved_menu(world: World, factory: sessionmaker[Session]) -> None:
    world.scenes(40)
    service = world.service(happy_client())
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    with factory() as session:
        for snapshot in session.scalars(select(BrandSnapshot)):
            snapshot.status = BrandSnapshotStatus.SUPERSEDED
        session.commit()
    client = FakeClaudeClient(timeline_for)
    with pytest.raises(MenuNotApprovedError):
        world.service(client).redo_script(first.id)
    assert client.requests == []


def test_a_failed_redo_of_an_idea_left_without_scripts_keeps_it_archived(
    world: World, factory: sessionmaker[Session]
) -> None:
    """Final review: the reported script was deleted while its rewrite waited ("Gửi và xoá kịch
    bản" archived the idea); a failed rewrite must not bring the idea back as scripted."""
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    concept_id = uuid.UUID(first.data["concept_id"])
    with factory() as session:
        timeline = session.get(Timeline, first.id)
        assert timeline is not None
        _delete_script(session, timeline)
        session.commit()
    client.queue(RuntimeError("Claude is down"))
    with pytest.raises(RuntimeError):
        service.redo_script(first.id, concept_id=concept_id)
    with factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.ARCHIVED


def test_a_redo_short_of_scenes_because_of_the_reported_ones_says_so(world: World) -> None:
    """Final review: the idea was scripted from this library before; leaving out the reported
    scenes is what made it short, so "import more clips" is not the advice."""
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    with pytest.raises(NotEnoughScenesError) as refused:
        service.redo_script(first.id, frozenset(world.scene_ids))
    message = str(refused.value)
    assert "vì đã bỏ các cảnh bị báo sai" in message
    assert "Nhập hoặc phân tích thêm clip" not in message
