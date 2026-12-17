"""The pace of a scene reaches the timeline prompt from `scenes.cut_profile` (cut-and-join T3b)."""

from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.models import Scene

PROFILE = {
    "version": "cut-profile-v2",
    "segments": [[0, 800, "still"], [800, 2100, "action"], [2100, 3000, "camera"]],
    "peaks_ms": [1500],
    "good_out_ms": [2250],
    "good_in_ms": [600],
    "shot_size": "can",
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def test_scenes_with_a_profile_carry_their_pace_and_the_others_nothing(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)
    with_profile = set(world.scene_ids[::2])
    with factory() as session:
        session.execute(update(Scene).where(Scene.id.in_(with_profile)).values(cut_profile=PROFILE))
        session.commit()
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    request = client.requests[1]
    shortlist = block(request, "shortlist")
    paced = {s["scene_id"] for s in shortlist if "nhip" in s}
    assert paced and paced == {s["scene_id"] for s in shortlist} & {str(i) for i in with_profile}
    for scene in shortlist:
        if scene["scene_id"] in paced:
            assert scene["nhip"] == {"dong": ["800-2100"], "co": "can"}
        else:
            assert "nhip" not in scene
    assert not any(key in request.prompt for key in ("good_out", "good_in", "peaks"))


def test_no_profile_anywhere_changes_nothing_in_the_shortlist(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert all("nhip" not in s for s in block(client.requests[1], "shortlist"))
