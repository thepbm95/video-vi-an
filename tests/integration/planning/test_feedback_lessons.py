"""Lessons (Báo sai) reach both planner prompts inside the fenced negative_feedback block, and
the shortlist tells Claude each scene's corrections; no extra Claude call."""

from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.feedback import add_feedback
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, happy_client

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar, FeedbackEffect, FeedbackKind
from vian_studio.models import SceneTag
from vian_studio.planning.prompts import OWNER_FEEDBACK_RULE, OWNER_NOTES_RULE

RELABEL, DEMOTE = FeedbackEffect.RELABEL, FeedbackEffect.DEMOTE


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def test_active_lessons_reach_both_prompts_fenced_and_retired_ones_do_not(world: World) -> None:
    world.scenes(40)
    scene = world.scene_ids[0]
    add_feedback(
        world.factory,
        [(scene, "Cá kho tộ", "Thịt kho tàu", RELABEL)],
        reason="Cảnh này là thịt kho, không phải cá",
    )
    add_feedback(world.factory, [], kind=FeedbackKind.BAD_IDEA, reason="Ý tưởng cũ", active=False)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert [r.purpose for r in client.requests] == ["concept_generate", "timeline_build"]
    for request in client.requests:
        lessons = [i for i in block(request, "negative_feedback") if i["kind"] == "owner_feedback"]
        assert lessons == [
            {
                "kind": "owner_feedback",
                "feedback_kind": "wrong_dish",
                "reason": "Cảnh này là thịt kho, không phải cá",
                "scenes": [
                    {
                        "scene_id": str(scene),
                        "wrong_dish": "Cá kho tộ",
                        "right_dish": "Thịt kho tàu",
                    }
                ],
            }
        ]
        assert OWNER_FEEDBACK_RULE in request.prompt
    assert OWNER_NOTES_RULE in client.requests[1].prompt
    shortlisted = {s["scene_id"]: s for s in block(client.requests[1], "shortlist")}
    # a lesson is not a rejection (an absent previously_rejected is false)
    assert shortlisted[str(scene)].get("previously_rejected", False) is False


def test_the_shortlist_tells_the_corrections_and_drops_the_wrong_tag(world: World) -> None:
    world.scenes(40)
    target = world.scene_ids[0]
    with world.factory() as session:
        session.add(
            SceneTag(
                scene_id=target,
                tag="Cá kho tộ",
                confidence=0.95,
                source_model="catalog",
                analysis_version="catalog-v1",
            )
        )
        session.commit()
    add_feedback(world.factory, [(target, "Cá kho tộ", "Thịt kho tàu", RELABEL)])
    add_feedback(world.factory, [(target, None, None, DEMOTE)], kind=FeedbackKind.BAD_CUT)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    scene = next(s for s in block(client.requests[1], "shortlist") if s["scene_id"] == str(target))
    assert "Cá kho tộ" not in scene["tags"]
    assert scene["owner_notes"] == [
        "không phải món Cá kho tộ",
        "là món Thịt kho tàu",
        "bị hạ ưu tiên vì nhân viên báo sai: chỉ dùng khi không còn cảnh khác",
    ]
    assert "not_dishes" not in scene
