"""Revise an idea that has no storyboard yet (phase B, S4b): the AI rewrites THE SAME idea from
staff's note. An idea the owner typed is completed again (`idea_complete`) and its shots are looked
for in the library again; an idea the AI proposed is only rewritten. No new idea is ever made."""

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import concept
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_idea_coverage_flow import (
    QUERIES,
    ShotSearch,
    covering,
    idea_row,
    library,
    no_dish,
    service_with,
)
from tests.integration.planning.test_planning_flow import World
from tests.unit.planning.test_auto_script import storyboard_for
from tests.unit.planning.test_user_idea import IDEA

from vian_studio.domain.enums import ConceptStatus, ContentPillar, JobKind, JobStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.schemas import JobError
from vian_studio.jobs.service import JobService
from vian_studio.models import AiRun, Concept, FeedbackEvent, Job
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.prompts import (
    IDEA_COMPLETE_PROMPT_VERSION,
    IDEA_COMPLETE_RULE,
    IDEA_REVISE_RULE,
    IdeaRequest,
    MenuEntry,
    render_idea_complete_prompt,
)
from vian_studio.planning.schemas import ConceptDraft, split_concept_data
from vian_studio.planning.service import (
    MenuNotApprovedError,
    PlanningError,
    PlanningService,
    make_concept_generate_handler,
)

NOTE = "Mở đầu bằng cảnh khách đang chờ món, bớt nhắc giá"
# Three 5 s shots make the shortest video; a scene of the test library is 6 s long.
NEW_QUERIES = ("khách ngồi chờ món ở bàn", "nồi canh bốc hơi nghi ngút", "bát cơm đầy trên bàn")
NEW_TITLE = "Khách chờ món"
NEW_HOOK = "Chờ một chút là có ngay món nóng"


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    world = World(settings, make_factory(settings), FakeEmbedder())
    world.scenes(20)
    return world


def revised(request: ClaudeRequest) -> dict[str, Any]:
    """A fake Claude that follows the revision prompt: the same pillar, a new title/hook and two
    new shots."""
    answer = no_dish(request, concept={"title": NEW_TITLE, "hook": NEW_HOOK})
    answer["shots"] = [
        {"shot_query": query, "needs_dish": None, "duration_ms": 15_000 // len(NEW_QUERIES)}
        for query in NEW_QUERIES
    ]
    return answer


def new_covering(world: World) -> dict[str, list[Any]]:
    hits = library(world)
    return {query: [hits[index + 5]] for index, query in enumerate(NEW_QUERIES)}


def make_gap_idea(world: World, client: FakeClaudeClient) -> PlanningService:
    """An owner's idea stopped by the library (its last shot has no scene): PROPOSED, with gaps."""
    wanted = covering(world)
    wanted[QUERIES[2]] = []
    service = service_with(world, client, wanted)
    service.create_idea(IDEA)
    assert idea_row(world).status is ConceptStatus.PROPOSED
    return service


def seed_ai_idea(world: World, **over: Any) -> uuid.UUID:
    """An idea the AI proposed (no `idea`, no `origin`, no coverage)."""
    draft = concept("food_craving", 1, format="story", **over)
    with world.factory() as session:
        row = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="concept-v8",
            summary=f"{draft['title']}\nHook: {draft['hook']}\n{draft['summary']}",
            data=draft,
            status=ConceptStatus.PROPOSED,
        )
        session.add(row)
        session.commit()
        return row.id


def rows(world: World) -> list[Concept]:
    with world.factory() as session:
        found = list(session.scalars(select(Concept)))
        session.expunge_all()
    return found


# ---- the prompt ---------------------------------------------------------------------------------


def idea_request(**over: Any) -> IdeaRequest:
    return IdeaRequest(
        pillar="food_craving",
        user_idea=IDEA,
        brand_brief="Quán cơm Việt",
        menu=(MenuEntry(id="m-1", name="Cá kho tộ", aliases=()),),
        format_options=("story",),
        **over,
    )


def test_a_request_without_a_revision_renders_the_old_prompt_byte_for_byte() -> None:
    prompt = render_idea_complete_prompt(idea_request())
    assert "idea_revision" not in prompt and IDEA_REVISE_RULE not in prompt
    assert prompt == render_idea_complete_prompt(idea_request(revision=None))


def test_a_revision_adds_its_rule_and_a_data_block_after_the_owners_idea() -> None:
    plain = render_idea_complete_prompt(idea_request())
    revision = {"previous": {"title": "Cũ"}, "note": NOTE}
    prompt = render_idea_complete_prompt(idea_request(revision=revision))
    assert IDEA_REVISE_RULE in prompt and prompt.startswith(IDEA_COMPLETE_RULE)
    assert NOTE in prompt
    assert len(prompt) > len(plain)


# ---- an idea the owner typed --------------------------------------------------------------------


def test_the_owners_idea_is_completed_again_with_the_note_and_keeps_its_identity(
    world: World,
) -> None:
    client = FakeClaudeClient(no_dish, revised, storyboard_for)
    service = make_gap_idea(world, client)
    before = idea_row(world)
    service.search = ShotSearch(new_covering(world), library(world))  # type: ignore[assignment]

    outcome = service.revise_idea(before.id, NOTE)

    assert [r.purpose for r in client.requests] == ["idea_complete", "idea_complete", "storyboard"]
    asked = block(client.requests[1], "idea_revision")
    assert asked["note"] == NOTE
    assert asked["previous"]["title"] == split_concept_data(before.data)[0]["title"]
    assert [s["shot_query"] for s in asked["previous"]["shots"]] == list(QUERIES)
    assert block(client.requests[1], "user_idea") == IDEA  # what the owner typed stays the base

    [row] = rows(world)  # the same idea: no second one
    assert row.id == before.id == outcome.concept_id
    payload, extras = split_concept_data(row.data)
    ConceptDraft.model_validate(payload)
    assert (payload["title"], payload["hook"]) == (NEW_TITLE, NEW_HOOK)
    assert row.summary.startswith(f"{NEW_TITLE}\nHook: {NEW_HOOK}")
    assert extras["origin"] == "user_idea"
    assert extras["idea"]["text"] == IDEA
    assert [s["shot_query"] for s in extras["idea"]["shots"]] == list(NEW_QUERIES)
    # the library is checked again for the new shots; the old gap is gone
    assert extras["coverage"]["ok"] is True
    assert [i["shot_index"] for i in extras["coverage"]["covered"]] == [0, 1, 2]
    assert (outcome.coverage_ok, outcome.missing_shots, outcome.storyboard_created) == (
        True,
        0,
        True,
    )
    assert row.status is ConceptStatus.SHORTLISTED and "storyboard" in extras


def test_a_revision_that_still_lacks_scenes_stops_with_the_new_gaps_and_no_storyboard_call(
    world: World,
) -> None:
    client = FakeClaudeClient(no_dish, revised, storyboard_for)
    service = make_gap_idea(world, client)
    row = idea_row(world)
    wanted = new_covering(world)
    wanted[NEW_QUERIES[1]] = []
    service.search = ShotSearch(wanted, library(world))  # type: ignore[assignment]

    outcome = service.revise_idea(row.id, NOTE)

    assert [r.purpose for r in client.requests] == ["idea_complete", "idea_complete"]
    fresh = idea_row(world)
    assert fresh.status is ConceptStatus.PROPOSED
    _, extras = split_concept_data(fresh.data)
    assert "storyboard" not in extras
    [gap] = extras["coverage"]["missing"]
    assert gap["shot_index"] == 1 and gap["description"] == NEW_QUERIES[1]
    assert (outcome.coverage_ok, outcome.missing_shots) == (False, 1)


def test_the_choice_made_for_the_old_gaps_does_not_outlive_the_old_shots(world: World) -> None:
    client = FakeClaudeClient(no_dish, revised)
    service = make_gap_idea(world, client)
    row = idea_row(world)
    with world.factory() as session:
        fresh = session.get(Concept, row.id)
        assert fresh is not None and fresh.data is not None
        data = dict(fresh.data)
        data["coverage"] = {**data["coverage"], "choice": {"action": "upload", "shots": [2]}}
        fresh.data = data
        session.commit()
    wanted = new_covering(world)
    wanted[NEW_QUERIES[1]] = []
    service.search = ShotSearch(wanted, library(world))  # type: ignore[assignment]
    service.revise_idea(row.id, NOTE)
    assert "choice" not in split_concept_data(idea_row(world).data)[1]["coverage"]


def test_the_remembered_clip_source_and_the_dishes_survive_the_rewrite(world: World) -> None:
    client = FakeClaudeClient(no_dish, revised)
    service = make_gap_idea(world, client)
    row = idea_row(world)
    with world.factory() as session:
        fresh = session.get(Concept, row.id)
        assert fresh is not None and fresh.data is not None
        fresh.data = {**fresh.data, "_scope": {"source_ids": None, "note": "Món mới tuần này"}}
        session.commit()
    wanted = new_covering(world)
    wanted[NEW_QUERIES[1]] = []
    service.search = ShotSearch(wanted, library(world))  # type: ignore[assignment]
    service.revise_idea(row.id, NOTE)
    _, extras = split_concept_data(idea_row(world).data)
    assert extras["_scope"]["note"] == "Món mới tuần này"
    assert "Món mới tuần này" in client.requests[1].prompt  # the campaign note rides along


def test_a_dish_the_menu_lacks_is_flagged_again_in_the_rewritten_idea(world: World) -> None:
    def with_unverified(request: ClaudeRequest) -> dict[str, Any]:
        answer = revised(request)
        answer["unverified_dishes"] = ["Chả cá lăng"]
        return answer

    client = FakeClaudeClient(no_dish, with_unverified)
    service = make_gap_idea(world, client)
    wanted = new_covering(world)
    wanted[NEW_QUERIES[1]] = []
    service.search = ShotSearch(wanted, library(world))  # type: ignore[assignment]
    outcome = service.revise_idea(idea_row(world).id, NOTE)
    _, extras = split_concept_data(idea_row(world).data)
    assert extras["idea"]["unverified_dishes"] == ["Chả cá lăng"]
    assert any(w.startswith("dish_unverified:") for w in extras["idea"]["warnings"])
    assert extras["coverage"]["unverified_dishes"] == ["Chả cá lăng"]
    assert outcome.idea.unverified_dishes == ["Chả cá lăng"]


# ---- an idea the AI proposed --------------------------------------------------------------------


def test_an_idea_the_ai_proposed_is_only_rewritten_without_shots_or_library_check(
    world: World,
) -> None:
    concept_id = seed_ai_idea(world)
    client = FakeClaudeClient(revised)
    outcome = world.service(client).revise_idea(concept_id, NOTE)

    [request] = client.requests
    assert request.purpose == "idea_complete"
    asked = block(request, "idea_revision")
    assert asked["note"] == NOTE
    assert asked["previous"]["title"] == "Ý tưởng 1" and "shots" not in asked["previous"]
    assert "Ý tưởng 1" in block(request, "user_idea")  # the idea as it is, for the model to rewrite
    assert [o["key"] for o in block(request, "format_options")] == ["story"]  # the format stays

    [fresh] = rows(world)
    assert fresh.id == concept_id and fresh.status is ConceptStatus.PROPOSED
    payload, extras = split_concept_data(fresh.data)
    ConceptDraft.model_validate(payload)
    assert (payload["title"], payload["hook"]) == (NEW_TITLE, NEW_HOOK)
    assert payload["format"] == "story"
    assert fresh.summary.startswith(f"{NEW_TITLE}\nHook: {NEW_HOOK}")
    # no shots, no origin, no coverage: it stays the kind of idea it was
    assert extras == {}
    assert (outcome.coverage_ok, outcome.storyboard_created, outcome.missing_shots) == (
        None,
        False,
        0,
    )


def test_the_revision_is_recorded_as_its_own_prompt_version(world: World) -> None:
    concept_id = seed_ai_idea(world)
    world.service(FakeClaudeClient(revised)).revise_idea(concept_id, NOTE)
    with world.factory() as session:
        [run] = list(session.scalars(select(AiRun)))
        assert run.purpose == "idea_complete"
        assert run.prompt_version == IDEA_COMPLETE_PROMPT_VERSION + "+revise"


# ---- where it refuses ---------------------------------------------------------------------------


def test_it_refuses_an_idea_that_has_a_storyboard_or_left_the_proposed_step(world: World) -> None:
    client = FakeClaudeClient()
    service = world.service(client)
    concept_id = seed_ai_idea(world)
    for status, extra in (
        (ConceptStatus.PROPOSED, {"storyboard": {"summary": "x", "shots": []}}),
        (ConceptStatus.SHORTLISTED, {}),
        (ConceptStatus.VALIDATED, {}),
        (ConceptStatus.REJECTED, {}),
    ):
        with world.factory() as session:
            fresh = session.get(Concept, concept_id)
            assert fresh is not None and fresh.data is not None
            fresh.status = status
            fresh.data = {**concept("food_craving", 1, format="story"), **extra}
            session.commit()
        with pytest.raises(PlanningError):
            service.revise_idea(concept_id, NOTE)
    with pytest.raises(PlanningError):
        service.revise_idea(uuid.uuid4(), NOTE)
    assert client.requests == []


def test_an_unapproved_menu_stops_before_the_call(world: World) -> None:
    concept_id = seed_ai_idea(world)
    client = FakeClaudeClient()
    service = world.service(client)
    service._menu_terms = lambda: {}  # type: ignore[method-assign]
    with pytest.raises(MenuNotApprovedError):
        service.revise_idea(concept_id, NOTE)
    assert client.requests == []


def test_an_answer_that_fails_twice_leaves_the_idea_exactly_as_it_was(world: World) -> None:
    def broken(request: ClaudeRequest) -> dict[str, Any]:
        return {"shots": []}  # not an idea, twice (the answer and its one repair)

    client = FakeClaudeClient(no_dish, broken, broken)
    service = make_gap_idea(world, client)
    before = idea_row(world)
    with pytest.raises(JobError):
        service.revise_idea(before.id, NOTE)
    after = idea_row(world)
    assert (after.data, after.summary, after.status) == (before.data, before.summary, before.status)


# ---- the job ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Who:
    user_id: uuid.UUID
    display_name: str


ACTOR = Who(uuid.uuid4(), "Nguoi dung A")


def send_note(world: World, concept_id: Any, batch_id: Any) -> None:
    with world.factory() as session:
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="storyboard",
                kind="storyboard_note",
                concept_id=concept_id,
                target_ref="idea",
                reason_text=NOTE,
                status="sent",
                batch_id=batch_id,
            ),
            ACTOR,
        )
        session.commit()


def run_revise_job(
    world: World, service: PlanningService, concept_id: Any, batch_id: Any, **spec: Any
) -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _c: service))
    payload = {
        "concept_id": str(concept_id),
        "auto_script": False,
        "revise_idea": {"note": NOTE, "batch_id": str(batch_id), **spec},
    }
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, payload, dedupe_key=f"revise_idea:{concept_id}"
    )
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None
        session.expunge(done)
        return done


def note_events(world: World) -> list[FeedbackEvent]:
    with world.factory() as session:
        found = list(session.scalars(select(FeedbackEvent)))
        session.expunge_all()
    return found


def test_the_job_rewrites_the_idea_closes_the_note_and_reports_the_idea(world: World) -> None:
    client = FakeClaudeClient(no_dish, revised, storyboard_for)
    service = make_gap_idea(world, client)
    row = idea_row(world)
    service.search = ShotSearch(new_covering(world), library(world))  # type: ignore[assignment]
    batch = uuid.uuid4()
    send_note(world, row.id, batch)

    done = run_revise_job(world, service, row.id, batch)

    assert done.status is JobStatus.SUCCEEDED, done.last_error
    assert done.result is not None
    assert done.result["concept_ids"] == [str(row.id)]
    assert done.result["idea_concept_id"] == str(row.id)
    assert done.result["idea_revised"] is True
    assert done.result["pillar"] == row.pillar.value
    assert (done.result["coverage_ok"], done.result["storyboard_created"]) == (True, True)
    assert "timeline_id" not in done.result  # the owner reviews the storyboard first
    [event] = note_events(world)
    assert event.status == "resolved"


def test_the_job_of_an_ai_idea_reports_no_coverage(world: World) -> None:
    concept_id = seed_ai_idea(world)
    client = FakeClaudeClient(revised)
    batch = uuid.uuid4()
    send_note(world, concept_id, batch)
    done = run_revise_job(world, world.service(client), concept_id, batch)
    assert done.status is JobStatus.SUCCEEDED, done.last_error
    assert done.result is not None
    assert done.result["idea_concept_id"] == str(concept_id) and done.result["idea_revised"] is True
    assert done.result["coverage_ok"] is None and done.result["storyboard_created"] is False
    assert [r.purpose for r in client.requests] == ["idea_complete"]


def test_a_job_that_cannot_rewrite_marks_the_note_failed_and_changes_nothing(
    world: World,
) -> None:
    def broken(request: ClaudeRequest) -> dict[str, Any]:
        return {"shots": []}

    client = FakeClaudeClient(no_dish, broken, broken)
    service = make_gap_idea(world, client)
    before = idea_row(world)
    batch = uuid.uuid4()
    send_note(world, before.id, batch)
    done = run_revise_job(world, service, before.id, batch)
    assert done.status is JobStatus.FAILED
    assert [e.status for e in note_events(world)] == ["failed"]
    assert idea_row(world).data == before.data


def test_a_job_without_a_note_fails_before_any_call(world: World) -> None:
    concept_id = seed_ai_idea(world)
    client = FakeClaudeClient()
    done = run_revise_job(world, world.service(client), concept_id, uuid.uuid4(), note="  ")
    assert done.status is JobStatus.FAILED
    assert client.requests == []


def test_a_payload_without_the_key_still_goes_the_old_ways(world: World) -> None:
    """`revise_idea` is the only thing that turns a `concept_id` job into a rewrite."""
    concept_id = seed_ai_idea(world)
    client = FakeClaudeClient(storyboard_for)
    service = world.service(client)
    runner = JobRunner(world.settings, world.factory)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _c: service))
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {"concept_id": str(concept_id), "auto_script": False},
        dedupe_key="late",
    )
    assert runner.run_once()
    assert [r.purpose for r in client.requests] == ["storyboard"]
