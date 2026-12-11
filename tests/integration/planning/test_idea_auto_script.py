"""'Viết luôn' with the owner's own idea (phase B, S5 on top of I4): when the library holds every
shot the storyboard is approved by code and the script is planned from it in the same job; when it
does not (missing shots, a dish nobody verified, a board that is not ready) the plan STOPS at the
storyboard review, exactly as `auto_script=false` does. A script that fails leaves the approved
storyboard for the "Duyệt" click to try again; the job itself still succeeds (the idea is saved).
"""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_idea_coverage_flow import (
    QUERIES,
    covering,
    idea_row,
    no_dish,
    run_handler,
    service_with,
)
from tests.integration.planning.test_planning_flow import World, timeline_for
from tests.unit.planning.test_auto_script import storyboard_for
from tests.unit.planning.test_user_idea import IDEA

from vian_studio.domain.enums import ConceptStatus
from vian_studio.models import Timeline
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.display_text import find_banned_words
from vian_studio.planning.schemas import split_concept_data

PAYLOAD = {"pillar": "brand_story", "user_idea": IDEA}


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    world = World(settings, make_factory(settings), FakeEmbedder())
    world.scenes(20)
    return world


def purposes(client: FakeClaudeClient) -> list[str]:
    return [request.purpose for request in client.requests]


def test_enough_scenes_the_job_plans_the_script_without_approving_the_storyboard(
    world: World,
) -> None:
    client = FakeClaudeClient(no_dish, storyboard_for, timeline_for)
    service = service_with(world, client, covering(world))
    done = run_handler(world, service, PAYLOAD, "auto")

    assert purposes(client) == ["idea_complete", "storyboard", "timeline_build"]
    row = idea_row(world)
    assert row.status is ConceptStatus.VALIDATED
    _, extras = split_concept_data(row.data)
    # "Viết luôn" is not the owner's "OK, chuyển sang biên tập": nothing records an approval
    assert "storyboard_approved" not in extras
    # the script was asked for with the board waiting for review, its scenes leading the shortlist
    request = client.requests[2]
    board = [shot["scene_id"] for shot in block(request, "storyboard")]
    assert board == [shot["scene_id"] for shot in extras["storyboard"]["shots"]]
    assert [s["scene_id"] for s in block(request, "shortlist")][: len(board)] == board
    with world.factory() as session:
        [timeline] = list(session.scalars(select(Timeline)))
    assert done.result is not None
    assert done.result["timeline_id"] == str(timeline.id)
    assert done.result["timeline_ids"] == [str(timeline.id)]
    assert done.result["script_created"] is True
    assert done.result["storyboard_created"] is True
    assert timeline.validation_report is not None
    assert "plan_deviations" in timeline.validation_report


def test_missing_shots_stop_at_the_review_and_no_script_is_asked_for(world: World) -> None:
    wanted = covering(world)
    wanted[QUERIES[2]] = []
    client = FakeClaudeClient(no_dish, storyboard_for, timeline_for)
    done = run_handler(world, service_with(world, client, wanted), PAYLOAD, "gap")

    assert purposes(client) == ["idea_complete"]
    assert idea_row(world).status is ConceptStatus.PROPOSED
    assert done.result is not None
    assert "timeline_id" not in done.result and "script_created" not in done.result
    assert done.result["coverage_ok"] is False


def test_auto_script_false_still_stops_at_the_storyboard(world: World) -> None:
    client = FakeClaudeClient(no_dish, storyboard_for, timeline_for)
    service = service_with(world, client, covering(world))
    done = run_handler(world, service, {**PAYLOAD, "auto_script": False}, "manual")

    assert purposes(client) == ["idea_complete", "storyboard"]
    row = idea_row(world)
    assert row.status is ConceptStatus.SHORTLISTED
    assert "storyboard_approved" not in split_concept_data(row.data)[1]
    assert done.result is not None and "script_created" not in done.result


def test_a_dish_nobody_verified_stops_at_the_review(world: World) -> None:
    def unverified(request: ClaudeRequest) -> dict[str, Any]:
        return no_dish(request, unverified_dishes=["Chả cá lăng"])

    client = FakeClaudeClient(unverified, storyboard_for, timeline_for)
    done = run_handler(world, service_with(world, client, covering(world)), PAYLOAD, "dish")

    assert purposes(client) == ["idea_complete", "storyboard"]
    row = idea_row(world)
    assert row.status is ConceptStatus.SHORTLISTED
    assert "storyboard_approved" not in split_concept_data(row.data)[1]
    assert done.result is not None and "script_created" not in done.result
    reason = done.result["script_stopped"]
    assert "Chả cá lăng" in reason and not find_banned_words(reason)


def test_a_script_that_fails_leaves_the_board_waiting_and_the_job_still_succeeds(
    world: World,
) -> None:
    def broken(request: ClaudeRequest) -> dict[str, Any]:
        assert request.purpose == "timeline_build"
        return {"beats": []}  # not a timeline, twice

    client = FakeClaudeClient(no_dish, storyboard_for, broken, broken)
    done = run_handler(world, service_with(world, client, covering(world)), PAYLOAD, "fail")

    row = idea_row(world)
    assert row.status is ConceptStatus.SHORTLISTED  # "Duyệt" can try the script again
    assert "storyboard_approved" not in split_concept_data(row.data)[1]
    assert done.result is not None
    assert done.result["storyboard_created"] is True and "script_created" not in done.result
    assert "OK, chuyển sang biên tập" in done.result["script_error"]
    assert not find_banned_words(done.result["script_error"])
    with world.factory() as session:
        assert session.scalars(select(Timeline)).first() is None
