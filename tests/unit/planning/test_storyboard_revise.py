"""Redoing a storyboard from the owner's review, and scripting an approved one (phase B, S4)."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for
from tests.unit.planning.test_auto_script import concepts, run_job, storyboard_for

from vian_studio.domain.enums import ConceptStatus, ContentPillar
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.models import Concept, FeedbackEvent, Timeline
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.schemas import StoryboardDraft, split_concept_data, storyboard_revision
from vian_studio.planning.service import PlanningError


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    return World(settings, make_factory(settings), FakeEmbedder())


def shortlisted(world: World) -> Concept:
    """An idea with a first storyboard, as an `auto_script=false` run leaves it."""
    world.scenes(20)
    run_job(
        world,
        FakeClaudeClient(concepts_for, storyboard_for),
        {"pillar": "brand_story", "auto_script": False},
    )
    row = concepts(world)[0]
    assert row.status is ConceptStatus.SHORTLISTED
    return row


def keep(world: World, concept_id: uuid.UUID, **keys: Any) -> None:
    """What the routes store next to the board."""
    with world.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None
        row.data = {**(row.data or {}), **keys}
        session.commit()


REVIEW = {
    "shots": [
        {"index": 0, "verdict": "hop"},
        {"index": 1, "verdict": "doi", "reason_codes": ["lech_mon"], "note": "Không đúng món"},
    ],
    "note": "Nhịp hơi chậm",
    "by": "Nguoi dung A",
    "at": "2026-12-10T10:00:00+00:00",
}


def sent_event(world: World, concept_id: uuid.UUID, status: str = "sent") -> None:
    with world.factory() as session:
        session.add(
            FeedbackEvent(
                **FeedbackEventIn(
                    source="storyboard", kind="shot_verdict", concept_id=concept_id, shot_index=1
                ).model_dump()
                | {"status": status, "actor_id": "u", "actor_name": "Nguoi dung A"}
            )
        )
        session.commit()


def events(world: World) -> list[FeedbackEvent]:
    with world.factory() as session:
        return list(session.scalars(select(FeedbackEvent)))


# ---- the pure part ----------------------------------------------------------------------------


def board_data() -> dict[str, Any]:
    shot = {"role": "food", "content": "Món ăn", "duration_ms": 2000}
    return {
        "summary": "Bảng",
        "shots": [{**shot, "scene_id": "scene-a"}, {**shot, "scene_id": "scene-b"}],
        "trimmed": ["look_unknown:shot_0:x"],
    }


def test_the_revision_names_the_scene_of_each_marked_shot() -> None:
    revision = storyboard_revision({"storyboard": board_data(), "storyboard_review": REVIEW})
    assert revision is not None
    assert revision["shots"] == [
        {"index": 0, "scene_id": "scene-a", "verdict": "hop"},
        {
            "index": 1,
            "scene_id": "scene-b",
            "verdict": "doi",
            "reasons": ["lech_mon"],
            "note": "Không đúng món",
        },
    ]
    assert revision["note"] == "Nhịp hơi chậm"
    assert "trimmed" not in revision["previous"] and len(revision["previous"]["shots"]) == 2


def test_nothing_to_change_is_no_revision() -> None:
    board = board_data()
    only_hop = {"shots": [{"index": 0, "verdict": "hop"}]}
    assert storyboard_revision({"storyboard": board, "storyboard_review": only_hop}) is None
    assert storyboard_revision({"storyboard": board}) is None
    assert storyboard_revision({"storyboard_review": REVIEW}) is None
    # a note alone is enough; a mark on a shot that is not there is ignored
    stray = {"shots": [{"index": 9, "verdict": "doi"}], "note": "Làm lại"}
    revision = storyboard_revision({"storyboard": board, "storyboard_review": stray})
    assert revision is not None and revision["shots"] == [] and revision["note"] == "Làm lại"


# ---- redo the storyboard -----------------------------------------------------------------------


def test_a_revision_job_sends_the_review_and_replaces_the_board(world: World) -> None:
    idea = shortlisted(world)
    old = StoryboardDraft.model_validate(split_concept_data(idea.data)[1]["storyboard"])
    keep(world, idea.id, storyboard_review=REVIEW, storyboard_approved={"by": "Nguoi dung A"})
    sent_event(world, idea.id)
    sent_event(world, idea.id, "applied")
    seen: list[ClaudeRequest] = []

    def redo(request: ClaudeRequest) -> dict[str, Any]:
        seen.append(request)
        data = storyboard_for(request)
        data["summary"] = "Bảng đã sửa"
        return data

    client = FakeClaudeClient(redo)
    done = run_job(
        world,
        client,
        {"concept_id": str(idea.id), "auto_script": False, "storyboard_only": True},
    )

    assert [r.purpose for r in client.requests] == ["storyboard"]
    revision = block(seen[0], "storyboard_revision")
    assert revision["note"] == "Nhịp hơi chậm"
    assert [(m["index"], m["verdict"], m["scene_id"]) for m in revision["shots"]] == [
        (0, "hop", old.shots[0].scene_id),
        (1, "doi", old.shots[1].scene_id),
    ]
    assert revision["previous"]["summary"] == old.summary
    assert "Sửa bảng phân cảnh theo góp ý của chủ" in seen[0].prompt

    assert done.result is not None
    assert done.result["storyboard_concept_id"] == str(idea.id)
    row = concepts(world)[0]
    assert row.status is ConceptStatus.SHORTLISTED
    _, extras = split_concept_data(row.data)
    assert extras["storyboard"]["summary"] == "Bảng đã sửa"
    assert set(extras) == {"storyboard"}  # the review and the approval belonged to the old board
    with world.factory() as session:
        assert session.scalars(select(Timeline)).first() is None
    assert sorted(e.status for e in events(world)) == ["applied", "resolved"]


def test_a_plain_storyboard_prompt_has_no_revision_block(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, storyboard_for)
    run_job(world, client, {"pillar": "brand_story", "auto_script": False})
    assert "storyboard_revision" not in client.requests[1].prompt


def test_a_revision_needs_a_waiting_board_and_something_to_change(world: World) -> None:
    idea = shortlisted(world)
    client = FakeClaudeClient()
    service = world.service(client)
    with pytest.raises(PlanningError, match="chưa có bảng phân cảnh và góp ý"):
        service.storyboard_concept(idea.id, revise=True)
    # an idea that is only proposed has no board to redo; a waiting one is not boarded afresh
    other = concepts(world)[1]
    with pytest.raises(PlanningError, match="chỉ sửa được bảng phân cảnh đang chờ duyệt"):
        service.storyboard_concept(other.id, revise=True)
    with pytest.raises(PlanningError, match="chỉ lập bảng phân cảnh được"):
        service.storyboard_concept(idea.id)
    assert client.requests == []  # none of them asked the AI


def test_a_failed_revision_leaves_the_board_and_the_review(world: World) -> None:
    idea = shortlisted(world)
    keep(world, idea.id, storyboard_review=REVIEW)
    service = world.service(FakeClaudeClient(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        service.storyboard_concept(idea.id, revise=True)
    row = concepts(world)[0]
    assert row.status is ConceptStatus.SHORTLISTED
    assert set(split_concept_data(row.data)[1]) == {"storyboard", "storyboard_review"}


# ---- script an approved board ------------------------------------------------------------------


def test_an_approved_board_is_scripted_from_the_shortlisted_state(world: World) -> None:
    idea = shortlisted(world)
    keep(world, idea.id, storyboard_approved={"by": "Nguoi dung A", "at": "2026-12-10T10:00:00+00:00"})
    timeline = world.service(FakeClaudeClient(timeline_for)).script_existing_concept(idea.id)
    assert timeline.data["pillar"] == ContentPillar.BRAND_STORY.value
    assert concepts(world)[0].status is ConceptStatus.VALIDATED


def test_a_board_nobody_approved_is_not_scripted(world: World) -> None:
    idea = shortlisted(world)
    client = FakeClaudeClient()
    with pytest.raises(PlanningError, match="chỉ lập kịch bản được"):
        world.service(client).script_existing_concept(idea.id)
    assert client.requests == []


def test_a_failed_script_of_an_approved_board_waits_for_staff_again(world: World) -> None:
    idea = shortlisted(world)
    keep(world, idea.id, storyboard_approved={"by": "Nguoi dung A"})
    with pytest.raises(RuntimeError):
        world.service(FakeClaudeClient(RuntimeError("boom"))).script_existing_concept(idea.id)
    row = concepts(world)[0]
    assert row.status is ConceptStatus.SHORTLISTED  # not "proposed": the board is still there
    assert "storyboard_approved" in (row.data or {})  # and still approved: staff can try again
