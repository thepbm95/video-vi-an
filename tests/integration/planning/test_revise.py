"""Yêu cầu sửa: a revision re-scripts the SAME idea with the reviewer's note (or editorial QC's
issues) and keeps the old video's scenes available; a note is an owner wish for later scripts,
not a rejection of the scenes it was written on."""

import copy
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, happy_client, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    JobKind,
    JobStatus,
    ReviewDecision,
)
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import Concept, Job, RenderJob, Review, Timeline
from vian_studio.planning.prompts import REVISION_RULE, REVISION_WISH_RULE
from vian_studio.planning.service import make_concept_generate_handler

NOTE = "khi quay sang bún hay mắm tôm và cả nước mắm thì có cả text nữa chứ"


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


def ask_for_revision(world: World, timeline_id: uuid.UUID, notes: str) -> uuid.UUID:
    """A reviewer's "Yêu cầu sửa" on a render of `timeline_id` (review row + queued job)."""
    with world.factory() as session:
        render = RenderJob(timeline_id=timeline_id)
        session.add(render)
        session.flush()
        session.add(
            Review(
                render_id=render.id,
                reviewer="staff",
                decision=ReviewDecision.REVISION_REQUESTED,
                notes=notes,
            )
        )
        session.commit()
        render_id = render.id
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "pillar": "food_craving",
            "revision_of_timeline_id": str(timeline_id),
            "revision_of_render_id": str(render_id),
            "revision_depth": 1,
        },
        dedupe_key=f"revision:{timeline_id}",
    )
    return render_id


def run(world: World, client: FakeClaudeClient) -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    assert runner.run_once()
    with world.factory() as session:
        job = (
            session.query(Job)
            .filter(Job.kind == JobKind.CONCEPT_GENERATE)
            .order_by(Job.created_at.desc())
            .first()
        )
        assert job is not None
        session.expunge(job)
        return job


def test_revise_rewrites_the_same_idea_with_the_note_and_keeps_the_old_scenes(
    world: World,
) -> None:
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    before = len(client.requests)
    client.queue(timeline_for)

    revised = service.revise_script(first.id, notes=NOTE)

    request = client.requests[-1]
    assert [r.purpose for r in client.requests[before:]] == ["timeline_build"]
    assert revised.id != first.id
    assert revised.data["concept_id"] == first.data["concept_id"]
    report = revised.validation_report or {}
    assert report["revision_of"] == str(first.id)
    assert report["format"] == (first.validation_report or {})["format"]
    revision = block(request, "revision_request")
    assert revision["notes"] == NOTE
    assert [c["scene_id"] for c in revision["previous"]["clips"]] == clip_ids(first)
    assert any(t["style"] == "hook_primary" for t in revision["previous"]["texts"])
    assert REVISION_RULE in request.prompt
    shortlist = {s["scene_id"]: s for s in block(request, "shortlist")}
    assert set(clip_ids(first)) <= set(shortlist)  # the old scenes stay available
    assert not any(shortlist[s].get("previously_rejected") for s in clip_ids(first))
    old = set(clip_ids(first))
    assert all(set(item["scene_ids"]) != old for item in block(request, "recent_timelines"))
    assert set(clip_ids(revised)) & old  # nothing forces a whole new set of scenes


def test_the_reviewers_revision_job_revises_with_the_typed_note(world: World) -> None:
    world.scenes(40)
    client = happy_client()
    first = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    ask_for_revision(world, first.id, NOTE)
    before = len(client.requests)
    client.queue(timeline_for)

    job = run(world, client)

    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert [r.purpose for r in client.requests[before:]] == ["timeline_build"]  # no new ideas
    assert block(client.requests[-1], "revision_request")["notes"] == NOTE
    assert job.result is not None
    assert job.result["revision_of"] == str(first.id)
    with world.factory() as session:
        revised = session.get(Timeline, uuid.UUID(job.result["timeline_id"]))
        assert revised is not None
        assert revised.data["concept_id"] == first.data["concept_id"]


def test_an_editorial_qc_revision_passes_its_issues(world: World) -> None:
    world.scenes(40)
    client = happy_client()
    first = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    issues = [{"code": "hook_mismatch", "severity": "error", "message": "Hook không khớp hình"}]
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "pillar": "food_craving",
            "revision_of_timeline_id": str(first.id),
            "revision_of_render_id": str(uuid.uuid4()),
            "revision_depth": 1,
            "qc_issues": issues,
        },
        dedupe_key=f"revision:{first.id}",
    )
    before = len(client.requests)
    client.queue(timeline_for)

    job = run(world, client)

    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert [r.purpose for r in client.requests[before:]] == ["timeline_build"]
    revision = block(client.requests[-1], "revision_request")
    assert revision["qc_issues"] == issues
    assert revision["notes"] == ""


def test_a_revision_note_is_a_wish_for_later_scripts_not_a_rejection(world: World) -> None:
    world.scenes(40)
    first = world.service(happy_client()).create_draft(ContentPillar.FOOD_CRAVING)
    ask_for_revision(world, first.id, NOTE)
    client = happy_client()  # a fresh fake: one concept call + one timeline call

    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    concept_request, timeline_request = client.requests
    wishes = [
        item
        for item in block(timeline_request, "negative_feedback")
        if item["kind"] == "revision_requested"
    ]
    assert [item["notes"] for item in wishes] == [NOTE]
    assert REVISION_WISH_RULE in concept_request.prompt
    assert REVISION_WISH_RULE in timeline_request.prompt
    flagged = [s for s in block(timeline_request, "shortlist") if s.get("previously_rejected")]
    assert flagged == []  # asking for a fix does not mark its scenes as rejected


def test_a_saved_draft_shows_its_formats_effects(world: World) -> None:
    """Owner 2026-11-07 "chưa thấy ốp hiệu ứng": the fake Claude sets no effect at all; the
    saved draft still animates every text and moves several clips."""
    world.scenes(40)
    draft = world.service(happy_client()).create_draft(ContentPillar.FOOD_CRAVING)
    tracks = draft.data["tracks"]
    assert all(text.get("animation") not in (None, "none") for text in tracks["text"])
    assert sum(1 for clip in tracks["video"] if clip.get("motion")) >= 3


EDITED_NOTICE = "Bạn đã tự sửa nên AI không ghi đè."


def test_an_automatic_revision_never_overwrites_an_edit_made_while_claude_wrote(
    world: World,
) -> None:
    """K4 autorev: the person edits the draft (PATCH overlays) while the QC revision waits for
    Claude. The rewrite was planned on the old version, so it is dropped, not saved over it."""
    world.scenes(40)
    client = happy_client()
    first = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    issues = [{"code": "hook_mismatch", "severity": "error", "message": "Hook không khớp hình"}]
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "pillar": "food_craving",
            "revision_of_timeline_id": str(first.id),
            "revision_of_render_id": str(uuid.uuid4()),
            "revision_depth": 1,
            "qc_issues": issues,
        },
        dedupe_key=f"revision:{first.id}",
    )
    with world.factory() as session:
        timelines_before = session.query(Timeline).count()

    def person_edits_then_claude_answers(request: Any) -> dict[str, Any]:
        with world.factory() as session:
            row = session.get(Timeline, first.id)
            assert row is not None
            data = copy.deepcopy(row.data)
            data["tracks"]["text"][0]["text"] = "Chữ người dùng vừa sửa"
            row.data = data
            session.commit()
        return timeline_for(request)

    client.queue(person_edits_then_claude_answers)

    job = run(world, client)

    assert job.status is JobStatus.FAILED
    assert job.last_error == EDITED_NOTICE
    with world.factory() as session:
        assert session.query(Timeline).count() == timelines_before  # no rewrite was saved
        kept = session.get(Timeline, first.id)
        assert kept is not None
        assert kept.data["tracks"]["text"][0]["text"] == "Chữ người dùng vừa sửa"
        concept = session.get(Concept, uuid.UUID(str(first.data["concept_id"])))
        assert concept is not None and concept.status is ConceptStatus.VALIDATED  # not stuck


def test_an_automatic_revision_without_an_edit_still_saves_its_rewrite(world: World) -> None:
    world.scenes(40)
    client = happy_client()
    first = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "pillar": "food_craving",
            "revision_of_timeline_id": str(first.id),
            "revision_of_render_id": str(uuid.uuid4()),
            "revision_depth": 1,
            "qc_issues": [],
        },
        dedupe_key=f"revision:{first.id}",
    )
    client.queue(timeline_for)

    job = run(world, client)

    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert job.result is not None and job.result["revision_of"] == str(first.id)
