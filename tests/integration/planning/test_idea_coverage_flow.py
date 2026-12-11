"""The owner's idea meets the library (phase B, I4): after the idea call every shot is looked for
in the library. Enough scenes -> the storyboard call picks among them; missing shots -> the plan
STOPS there, the gaps are stored and the AI is never asked to fill them."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for
from tests.unit.planning.test_auto_script import storyboard_for
from tests.unit.planning.test_coverage_flow import hit_of, scenes_of
from tests.unit.planning.test_user_idea import IDEA, idea_answer

from vian_studio.domain.enums import ConceptStatus, JobKind, JobStatus
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import Concept, Job, Timeline
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.schemas import StoryboardDraft, split_concept_data
from vian_studio.planning.service import (
    CoverageMissingError,
    PlanningService,
    make_concept_generate_handler,
)

QUERIES = ("nồi cá kho sôi trên bếp", "tay gắp miếng cá kho", "bát cơm nóng bốc hơi")


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    world = World(settings, make_factory(settings), FakeEmbedder())
    world.scenes(20)
    return world


class ShotSearch:
    """The shots' own queries find the given scenes; every other query (the planner's shortlist)
    finds all scenes. Records the queries it was asked."""

    def __init__(self, by_query: dict[str, list[SceneHit]], rest: list[SceneHit]) -> None:
        self.by_query, self.rest = by_query, rest
        self.calls: list[tuple[str, SceneFilters | None]] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.calls.append((query, filters))
        return (self.by_query[query] if query in self.by_query else self.rest)[:limit]


def library(world: World) -> list[SceneHit]:
    return [hit_of(scene) for scene in scenes_of(world)]


def service_with(
    world: World, client: FakeClaudeClient, by_query: dict[str, list[SceneHit]]
) -> PlanningService:
    service = world.service(client)
    service.search = ShotSearch(by_query, library(world))  # type: ignore[assignment]
    return service


def idea_row(world: World) -> Concept:
    with world.factory() as session:
        [row] = list(session.scalars(select(Concept)))
        session.expunge_all()
    return row


def covering(world: World) -> dict[str, list[SceneHit]]:
    """Each shot finds its own scene."""
    hits = library(world)
    return {query: [hits[index]] for index, query in enumerate(QUERIES)}


def no_dish(request: ClaudeRequest, **over: Any) -> dict[str, Any]:
    """The idea answer without a required dish (so the check needs no dish evidence)."""
    answer = idea_answer(request, **over)
    for shot in answer["shots"]:
        shot["needs_dish"] = None
    return answer


# ---- enough scenes: the storyboard follows -----------------------------------------------------


def test_a_covered_idea_goes_on_to_the_storyboard_among_the_scenes_that_cover_it(
    world: World,
) -> None:
    wanted = covering(world)
    client = FakeClaudeClient(no_dish, storyboard_for)
    service = service_with(world, client, wanted)
    outcome = service.create_idea(IDEA)

    assert [r.purpose for r in client.requests] == ["idea_complete", "storyboard"]
    row = idea_row(world)
    assert row.status is ConceptStatus.SHORTLISTED
    _, extras = split_concept_data(row.data)
    StoryboardDraft.model_validate(extras["storyboard"])
    coverage = extras["coverage"]
    assert coverage["ok"] is True and coverage["missing"] == []
    covered = [item["scene_id"] for item in coverage["covered"]]
    assert [item["shot_index"] for item in coverage["covered"]] == [0, 1, 2]
    assert covered == [str(wanted[query][0].scene_id) for query in QUERIES]
    # the scenes that cover the idea lead the candidates the storyboard may choose from
    shortlist = [item["scene_id"] for item in block(client.requests[1], "shortlist")]
    assert shortlist[:3] == covered
    assert (outcome.coverage_ok, outcome.missing_shots, outcome.storyboard_created) == (
        True,
        0,
        True,
    )
    assert outcome.storyboard_error is None


def test_the_job_result_says_the_storyboard_was_made(world: World) -> None:
    client = FakeClaudeClient(no_dish, storyboard_for)
    service = service_with(world, client, covering(world))
    runner = JobRunner(world.settings, world.factory)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _c: service))
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "brand_story", "user_idea": IDEA}, dedupe_key="i"
    )
    assert runner.run_once()
    with world.factory() as session:
        [job] = list(session.scalars(select(Job)))
        assert job.result is not None
        assert job.result["coverage_ok"] is True
        assert job.result["storyboard_created"] is True
        assert "storyboard_error" not in job.result


def run_handler(world: World, service: PlanningService, payload: dict[str, Any], key: str) -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _c: service))
    job = JobService(world.factory).enqueue(JobKind.CONCEPT_GENERATE, payload, dedupe_key=key)
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None
        assert done.status is JobStatus.SUCCEEDED, done.last_error
        return done


# ---- missing shots: stop, keep the gaps, never ask the AI to fill them -------------------------


def test_the_job_result_says_the_idea_stopped_for_missing_shots(world: World) -> None:
    wanted = covering(world)
    wanted[QUERIES[2]] = []
    client = FakeClaudeClient(no_dish, storyboard_for)
    service = service_with(world, client, wanted)
    done = run_handler(world, service, {"pillar": "brand_story", "user_idea": IDEA}, "i")
    assert done.result is not None
    assert (done.result["coverage_ok"], done.result["missing_shots"]) == (False, 1)
    assert done.result["storyboard_created"] is False


def test_the_late_storyboard_job_of_an_idea_with_gaps_ends_without_a_failure(
    world: World,
) -> None:
    wanted = covering(world)
    wanted[QUERIES[2]] = []
    client = FakeClaudeClient(no_dish, storyboard_for)
    service = service_with(world, client, wanted)
    service.create_idea(IDEA)
    row = idea_row(world)

    done = run_handler(world, service, {"concept_id": str(row.id), "auto_script": False}, "late")
    assert done.result is not None
    assert done.result["storyboard_concept_id"] == str(row.id)
    assert (done.result["coverage_ok"], done.result["missing_shots"]) == (False, 1)
    assert [r.purpose for r in client.requests] == ["idea_complete"]


def test_missing_shots_stop_the_plan_and_the_ai_is_not_asked_to_fill_them(world: World) -> None:
    wanted = covering(world)
    wanted[QUERIES[2]] = []  # nothing in the library looks like the last shot
    client = FakeClaudeClient(no_dish, storyboard_for)
    service = service_with(world, client, wanted)
    outcome = service.create_idea(IDEA)

    assert [r.purpose for r in client.requests] == ["idea_complete"]
    row = idea_row(world)
    assert row.status is ConceptStatus.PROPOSED
    _, extras = split_concept_data(row.data)
    assert "storyboard" not in extras
    coverage = extras["coverage"]
    assert coverage["ok"] is False
    assert [item["shot_index"] for item in coverage["covered"]] == [0, 1]
    [gap] = coverage["missing"]
    assert gap["shot_index"] == 2
    assert (
        gap["description"] == QUERIES[2] == gap["shot_query"]
    )  # staff read it as the idea wrote it
    assert gap["reason"] == "no_match" and gap["best_score"] is None
    assert set(gap) == {
        "shot_index",
        "description",
        "shot_query",
        "best_score",
        "best_scene_id",
        "best_keyframe_url",
        "reason",
    }
    assert (outcome.coverage_ok, outcome.missing_shots, outcome.storyboard_created) == (
        False,
        1,
        False,
    )
    with world.factory() as session:
        assert session.scalars(select(Timeline)).first() is None


def test_the_closest_scene_of_a_missing_shot_is_kept_for_staff_to_look_at(world: World) -> None:
    wanted = covering(world)
    weak = hit_of(scenes_of(world)[7], similarity=0.1)
    wanted[QUERIES[2]] = [weak]
    service = service_with(world, FakeClaudeClient(no_dish), wanted)
    service.create_idea(IDEA)
    [gap] = split_concept_data(idea_row(world).data)[1]["coverage"]["missing"]
    assert gap["reason"] == "low_relevance"
    assert gap["best_scene_id"] == str(weak.scene_id)


def test_asking_for_the_storyboard_of_an_idea_with_gaps_stops_with_the_gaps_and_no_call(
    world: World,
) -> None:
    wanted = covering(world)
    wanted[QUERIES[2]] = []
    client = FakeClaudeClient(no_dish, storyboard_for)
    service = service_with(world, client, wanted)
    service.create_idea(IDEA)
    row = idea_row(world)

    with pytest.raises(CoverageMissingError) as stop:
        service.storyboard_concept(row.id)
    assert stop.value.concept_id == row.id
    assert [item.shot_index for item in stop.value.result.missing] == [2]
    assert "Cảnh 3" in str(stop.value) and QUERIES[2] in str(stop.value)
    assert [r.purpose for r in client.requests] == ["idea_complete"]  # still no storyboard call

    # a clip was added meanwhile: the same request now goes through
    service.search = ShotSearch(covering(world), library(world))  # type: ignore[assignment]
    outcome = service.storyboard_concept(row.id)
    assert outcome.storyboard_concept_id == row.id
    assert [r.purpose for r in client.requests] == ["idea_complete", "storyboard"]
    _, extras = split_concept_data(idea_row(world).data)
    assert extras["coverage"]["ok"] is True


def test_the_dishes_the_owner_must_answer_ride_along_in_the_coverage(world: World) -> None:
    def answer(request: ClaudeRequest) -> dict[str, Any]:
        return no_dish(request, unverified_dishes=["Chả cá lăng"])

    client = FakeClaudeClient(answer, storyboard_for)
    service_with(world, client, covering(world)).create_idea(IDEA)
    coverage = split_concept_data(idea_row(world).data)[1]["coverage"]
    assert coverage["unverified_dishes"] == ["Chả cá lăng"]
    assert coverage["ok"] is True  # a dish is a question for the owner, not a missing shot


def test_a_storyboard_that_fails_leaves_the_idea_and_its_coverage_for_a_retry(
    world: World,
) -> None:
    def broken(request: ClaudeRequest) -> dict[str, Any]:
        assert request.purpose == "storyboard"
        return {"shots": []}  # not a storyboard, twice

    client = FakeClaudeClient(no_dish, broken, broken)
    outcome = service_with(world, client, covering(world)).create_idea(IDEA)
    row = idea_row(world)
    assert row.status is ConceptStatus.PROPOSED  # the late storyboard route can try again
    assert split_concept_data(row.data)[1]["coverage"]["ok"] is True
    assert outcome.storyboard_created is False and outcome.storyboard_error
    assert "Bấm Thử lại" in outcome.storyboard_error


def test_an_idea_the_ai_proposed_has_no_shots_and_so_no_coverage(world: World) -> None:
    client = FakeClaudeClient(concepts_for, storyboard_for)
    world.service(client).create_storyboard(None)
    with world.factory() as session:
        rows = list(session.scalars(select(Concept)))
    assert rows and all("coverage" not in (row.data or {}) for row in rows)
